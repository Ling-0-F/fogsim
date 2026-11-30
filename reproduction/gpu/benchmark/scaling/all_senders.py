"""Measure the frozen binaries on two controlled workloads with 1,024 distinct active senders."""
import argparse
import csv
import json
import random
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from bench import Variant, encode, programs
from paper import Sample, bandwidth
from fogsim.instances.spec import InstanceSpec, OptionSpec, ResourceSpec, TaskSpec, WorkflowSpec


def workload(seed):
    rng = random.Random(seed)
    resources = [ResourceSpec(f"M{i}", "MOBILE") for i in range(1024)]
    rates = {r.id: rng.uniform(125, 250) for r in resources}
    links = {}
    for kind, low, high in [("EDGE", 250, 500), ("CLOUD", 500, 1000)]:
        for i in range(60):
            rid = f"{kind[0]}{i}"
            resources.append(ResourceSpec(rid, kind))
            rates[rid] = rng.uniform(low, high)
            links[rid] = (1024, 1024) if kind == "EDGE" else (bandwidth(rng.random()), bandwidth(rng.random()))
    releases = sorted((rng.expovariate(.01), r.id) for r in resources[:1024])
    edges = (("t0", "t1"), ("t0", "t2"), ("t1", "t3"), ("t2", "t3"))
    flows, work = [], {}
    for wid, (release, owner) in enumerate(releases):
        tasks = []
        for i in range(4):
            key = f"t{i}"
            amount = rng.uniform(5000, 15000)
            tx, rx = rng.randint(5220, 20680), rng.randint(5220, 20680)
            work[wid, key] = amount
            opts = [OptionSpec(owner, 0., amount / rates[owner], 0.)]
            opts.extend(OptionSpec(rid, tx / up, amount / rates[rid], rx / down) for rid, (up, down) in links.items())
            tasks.append(TaskSpec(key, tuple(opts)))
        flows.append(WorkflowSpec(wid, owner, release, tuple(tasks), edges))
    assert len({f.owner_device_id for f in flows}) == 1024 and len(work) == 4096
    return Sample(InstanceSpec(tuple(resources), tuple(flows)), 25, len(work), rates, links, work)


def measure(root, out, seed, base_lanes=64, optimized_lanes=128):
    case = workload(seed)
    pairs = programs(1000)
    assert len(set(pairs)) == 1000
    static = [i for i, (_, route) in enumerate(pairs)
              if {op for op in encode(route) if op < 11} <= {0, 1, 2}]
    assert len(static) == 49
    traced = sorted(set([i * 999 // 7 for i in range(8)] + static))
    indices = set(traced)
    trace_batch = [pairs[i] for i in traced] + [pair for i, pair in enumerate(pairs) if i not in indices]
    engines = [Variant(root, tag) for tag in (f"original:base:base:{base_lanes}", f"optimized:opt:release:{optimized_lanes}")]
    if seed % 2:
        engines.reverse()
    packed, pack_times = {}, {}
    for eng in engines:
        begin = perf_counter()
        packed[eng.name] = eng.pack(case, pairs)
        pack_times[eng.name] = perf_counter() - begin
    rows, score_ref, trace_ref = [], None, None
    out.mkdir(exist_ok=False)
    (out / "trace-indices.json").write_text(json.dumps(dict(static=static, traced=traced))+"\n")
    with (out / "measurements.csv").open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=("variant", "repeat", "kernel_s", "call_s", "score_sha256", "trace_hashes"),
                                lineterminator="\n")
        writer.writeheader()
        for rep in range(4):
            for eng in (engines if rep % 2 == 0 else reversed(engines)):
                evidence = out / "reference" if rep == 0 and eng.name == "optimized" else None
                kernel, wall, scores, _ = eng.run(packed[eng.name], 0, 1024, 1024, evidence)
                if score_ref is None:
                    score_ref = scores
                assert score_ref == scores
                traces = ""
                if rep == 0:
                    # Keep the full population so the frozen static-route prepass also executes.
                    _, _, _, traces = eng.run(eng.pack(case, trace_batch), len(traced), 1024, 1024, evidence)
                    if trace_ref is None:
                        trace_ref = traces
                    assert trace_ref == traces
                row = dict(variant=eng.name, repeat=rep, kernel_s=kernel / 1000, call_s=wall,
                           score_sha256=scores, trace_hashes=traces)
                writer.writerow(row)
                f.flush()
                rows.append(row)
    summary = []
    for eng in engines:
        measured = [r for r in rows if r["variant"] == eng.name and r["repeat"]]
        summary.append(dict(seed=seed, variant=eng.name, senders=1024, tasks=4096, legal=121, rules=1000,
                            events_per_rule=3*4096+1024, packing_s=pack_times[eng.name],
                            call_s=statistics.median(r["call_s"] for r in measured),
                            kernel_s=statistics.median(r["kernel_s"] for r in measured)))
    (out / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--seed", type=int, choices=(52002640, 52002641))
    args.add_argument("--base-lanes", type=int,default=64)
    args.add_argument("--optimized-lanes", type=int,default=128)
    opts=args.parse_args()
    seed=opts.seed
    root = Path.cwd()
    out = root / "full-active-results"
    if seed is not None:
        measure(root, out / str(seed), seed, opts.base_lanes, opts.optimized_lanes)
        return
    out.mkdir(exist_ok=False)
    for seed in (52002640, 52002641):
        subprocess.run([sys.executable, "-B", __file__, "--seed", str(seed), "--base-lanes",str(opts.base_lanes),
                        "--optimized-lanes",str(opts.optimized_lanes)], check=True, timeout=600)
    (out / "verified").write_text("Two workloads with all 1,024 senders matched.\n")


if __name__ == "__main__":
    main()
