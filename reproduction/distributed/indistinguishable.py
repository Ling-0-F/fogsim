"""A fork/join family where all ten B04 GP terminals hide concurrent branch dispatches."""

import argparse
import csv
import json
from pathlib import Path
from unittest.mock import patch

from fogsim.instances.spec import (
    InstanceSpec,
    OptionSpec,
    ResourceSpec,
    TaskSpec,
    WorkflowSpec,
)
import paper

from .simulator import simulate
from .workload import from_spec


def fork(width):
    if width < 2:
        raise ValueError("A fork needs at least two branches")
    local = ResourceSpec("M", "MOBILE")
    servers = tuple(ResourceSpec(f"E{i}", "EDGE") for i in range(width))
    options = (
        OptionSpec(local.id, 0.0, 100.0, 0.0),
        *(OptionSpec(r.id, 1.0, 9.0, 1.0) for r in servers),
    )
    branches = tuple(TaskSpec(f"branch-{i}", options) for i in range(width))
    ends = (OptionSpec(local.id, 0.0, 0.25, 0.0),)
    tasks = (TaskSpec("root", ends), *branches, TaskSpec("join", ends))
    edges = tuple(edge for b in branches for edge in (("root", b.id), (b.id, "join")))
    workflow = WorkflowSpec(0, local.id, 0.0, tasks, edges)
    return paper.Sample(
        InstanceSpec((local, *servers), (workflow,)), 0, len(tasks), {}, {}, {}
    )


def check_observations(sample):
    readers = [
        paper.score_function(name)
        for name in ("PT", "UT", "DT", "NIQ", "WIQ", "TTIQ", "MRT", "TIS", "TWT", "NTR")
    ]
    routing, sequencing = paper.rules("MTGP", sample, ("PT", "PT"))
    observed = {}

    def observe(option, context):
        if option.task.id.startswith("branch-"):
            observed.setdefault(option.task.id, []).append(
                (
                    option.resource.id,
                    tuple(reader(option, context) for reader in readers),
                )
            )
        return routing(option, context)

    with patch.object(paper, "rules", return_value=(observe, sequencing)):
        paper.run_kernel(sample, "MTGP", ("PT", "PT"))
    first = next(iter(observed.values()))
    if len(observed) != sample.tasks - 2 or any(v != first for v in observed.values()):
        raise AssertionError("The actual routing terminals distinguish some branches")


def measure(width, rules):
    sample = fork(width)
    check_observations(sample)
    stream = from_spec(sample.spec)
    policy = simulate(stream, trace=True)
    lower = stream.bound
    if policy.makespan != lower or lower != 11.5:
        raise AssertionError(
            "The distributed route did not attain the path lower bound"
        )
    for rule in rules:
        score = paper.simulate_sample(
            sample, "MTGP", (rule["sequencing"], rule["routing"])
        )["makespan"]
        # Either every branch picks the same edge server, or all pick the slow mobile.
        if score not in (1.5 + 10 * width, 0.5 + 100 * width):
            raise AssertionError(f"Unexpected GP routing on symmetric fork: {score}")
        yield dict(
            branches=width,
            scale=rule["scale"],
            devices=rule["devices"],
            trial=rule["trial"],
            mtgp=score,
            policy=policy.makespan,
            optimal=lower,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    rules = json.loads(args.rules.read_text())
    with args.out.open("w", newline="") as file:
        writer = csv.DictWriter(
            file, fieldnames="branches scale devices trial mtgp policy optimal".split()
        )
        writer.writeheader()
        for width in (2, 4, 8, 16):
            writer.writerows(measure(width, rules))
