"""Independently replay destination IDs and downstream priority tags in the original Java event engine."""

import argparse
import csv
import os
from itertools import product
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fogsim import RunConfig
from paper import generate
from .simulator import simulate
from .verify import digest
from .workload import DAX, draw


def build(folder):
    from java_support import ADAPTER, ORIGINAL, prepare_and_compile

    java, classpath, _ = prepare_and_compile(folder / "b04-build")
    text = (ADAPTER / "src/fogsim/adapter/FixedInstanceMain.java").read_text()
    begin = text.index("        @Override public TaskOption nextTaskOption(")
    stop = text.index("        void recordDecision(", begin)
    decisions = """
        List<Object> ticket(Task t) {
            Map<String,Object> workflow = obj(obj(request.get("tickets")).get(String.valueOf(t.getJob().getId())));
            return list(workflow.get(taskNames.get(t)));
        }
        @Override public TaskOption nextTaskOption(RoutingDecisionSituation s) {
            String target = str(ticket(s.getQueue().get(0).getTask()).get(0));
            for (TaskOption o : s.getQueue())
                if (resourceNames.get(resource(o)).equals(target)) return o;
            throw new IllegalStateException("Destination outside the task's eligible set");
        }
        @Override public TaskOption priorTask(SequencingDecisionSituation s) {
            TaskOption best = null;
            double bestTail = -1.0;
            for (TaskOption o : s.getQueue()) {
                double tail = ((Number)ticket(o.getTask()).get(1)).doubleValue();
                if (tail > bestTail) { best = o; bestTail = tail; }
            }
            return best;
        }
"""
    text = text[:begin] + decisions + text[stop:]
    # Avoid duplicating the large input and loaded-model dumps in the verification output.
    text = text.replace(
        "Map<String,Object> loaded = adapter.loadedModel();",
        "Map<String,Object> loaded = null;",
    )
    text = text.replace(
        "Json.write(trace)", 'Json.write(map("result", adapter.result()))'
    )
    src = folder / "FixedInstanceMain.java"
    src.write_text(text)
    classes = folder / "classes"
    classes.mkdir()
    subprocess.run(
        [
            java.with_name("javac"),
            "-encoding",
            "UTF-8",
            "-d",
            classes,
            "-cp",
            classpath,
            "-sourcepath",
            ORIGINAL / "src",
            src,
        ],
        check=True,
    )
    return java, str(classes) + os.pathsep + classpath


def main():
    from run_fixed_parity import run_java_request

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seeds", nargs="+", type=int, default=[90000])
    p.add_argument("--scales", nargs="+", default=["small", "medium", "large"])
    p.add_argument("--devices", nargs="+", type=int, default=[1, 2, 3])
    args = p.parse_args()
    with TemporaryDirectory() as work, args.out.open("w", newline="") as file:
        folder = Path(work)
        java, cp = build(folder)
        writer = None
        for scale, n, seed in product(args.scales, args.devices, args.seeds):
            stream = draw(scale, n, seed)
            run = simulate(stream, trace=True)
            sample = generate(DAX, scale, n, seed)
            plan = {
                str(j.external_id): {
                    key: [stream.nodes[run.decisions[j.wid, t][0]], float(j.tail[t])]
                    for t, key in enumerate(j.ids)
                }
                for j in stream.jobs
            }
            req = dict(
                schema_version=1,
                record_trace=False,
                tickets=plan,
                input=sample.spec.to_dict(),
                config=RunConfig(trace_enabled=False, check_invariants=False).to_dict(),
            )
            with TemporaryDirectory(dir=work) as case:
                res = run_java_request(java, cp, req, Path(case))["result"]
            index = {
                (j.external_id, name): (j.wid, t)
                for j in stream.jobs
                for t, name in enumerate(j.ids)
            }
            actual = {
                index[r["workflow_id"], r["task_id"]]: (
                    stream.nodes.index(r["resource_id"]),
                    r["dispatch_time"],
                    r["start_time"],
                    r["finish_time"],
                )
                for r in res["task_records"]
            }
            finished = {
                r["workflow_id"]: r["completion_time"] for r in res["workflow_records"]
            }
            if (
                res["status"] != "SUCCEEDED"
                or actual != run.decisions
                or res["processed_event_count"] != run.events
                or [finished[j.external_id] for j in stream.jobs] != run.completions
            ):
                raise RuntimeError(f"Java schedule mismatch on {scale}/{n}/{seed}")
            row = dict(
                scale=scale,
                devices=n,
                seed=seed,
                tasks=run.tasks,
                events=run.events,
                makespan=run.makespan,
                trajectory_sha256=digest(actual),
            )
            if writer is None:
                writer = csv.DictWriter(file, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            file.flush()


if __name__ == "__main__":
    main()
