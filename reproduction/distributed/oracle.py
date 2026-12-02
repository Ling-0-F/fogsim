"""Exhaustive continuous-time offline optimum for small heterogeneous DAG streams."""

import numpy as np


def exact_span(stream, upper_bound=float("inf")):
    tasks = [(j, t) for j in stream.jobs for t in range(len(j.ids))]
    if len(tasks) > 9:
        raise ValueError("Exhaustive oracle supports up to nine tasks")
    index = {(j.wid, t): i for i, (j, t) in enumerate(tasks)}
    parents = [[] for _ in tasks]
    for i, (j, t) in enumerate(tasks):
        for c in j.children[t]:
            parents[index[j.wid, c]].append(i)
    options = [
        [
            (
                int(j.nodes[s]),
                float(j.upload[t, s]),
                float(j.compute[t, s]),
                float(j.download[t, s]),
            )
            for s in np.flatnonzero(np.isfinite(j.compute[t]))
        ]
        for j, t in tasks
    ]
    free = [0.0] * len(stream.nodes)
    finish = [None] * len(tasks)
    best = upper_bound + stream.origin
    leaves = 0

    def visit(count, current):
        nonlocal best, leaves
        if count == len(tasks):
            leaves += 1
            best = min(best, current)
            return
        for i, (job, _) in enumerate(tasks):
            if finish[i] is not None or any(finish[p] is None for p in parents[i]):
                continue
            release = max((finish[p] for p in parents[i]), default=job.release)
            for r, u, p, d in options[i]:
                old = free[r]
                end = (max(old, release + u) + p) + d
                cost = max(current, end) if job.wid >= stream.warmup else current
                if cost >= best:
                    continue
                finish[i], free[r] = end, end
                visit(count + 1, cost)
                finish[i], free[r] = None, old

    visit(0, 0.0)
    return best - stream.origin, leaves


def tiny(seed):
    from fogsim.instances.spec import (
        InstanceSpec,
        OptionSpec,
        ResourceSpec,
        TaskSpec,
        WorkflowSpec,
    )
    from random import Random
    from .workload import from_spec

    rng = Random(seed)
    resources = (
        ResourceSpec("A", "MOBILE"),
        ResourceSpec("B", "MOBILE"),
        ResourceSpec("E", "EDGE"),
    )
    workflows = []
    for w, owner in enumerate(("A", "B")):
        tasks = []
        for t in range(3):
            # One private mobile and a shared edge. Integer inputs permit exact comparison.
            options = (
                OptionSpec(owner, 0.0, float(rng.randrange(2, 12)), 0.0),
                OptionSpec(
                    "E",
                    float(rng.randrange(4)),
                    float(rng.randrange(1, 7)),
                    float(rng.randrange(4)),
                ),
            )
            tasks.append(TaskSpec(str(t), options))
        edges = (
            (("0", "1"), ("0", "2")) if rng.randrange(2) else (("0", "2"), ("1", "2"))
        )
        workflows.append(
            WorkflowSpec(w, owner, float(w * rng.randrange(5)), tuple(tasks), edges)
        )
    return from_spec(InstanceSpec(resources, tuple(workflows)))
