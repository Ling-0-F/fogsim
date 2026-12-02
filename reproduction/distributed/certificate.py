"""Offline lower bounds. No function in this module participates in dispatch."""

from math import ceil, floor, ulp

import numpy as np


def relaxed_bound(stream, run, *, seconds=0.4, max_jobs=2, ticks=10):
    """Drop other DAGs and round durations down. Every B04 schedule maps into this model."""
    from ortools.sat.python import cp_model

    measured = stream.jobs[stream.warmup :]
    baseline = stream.bound
    # Include both an optimistic critical DAG and DAGs that determined the achieved tail.
    by_bound = max(measured, key=lambda j: j.release + j.critical_path)
    ordered = sorted(measured, key=lambda j: run.completions[j.wid], reverse=True)
    jobs = [by_bound] + [j for j in ordered if j is not by_bound][: max_jobs - 1]
    end = max(run.completions[stream.warmup :])
    # One tick is much larger than the sum of arithmetic rounding errors on these inputs.
    error = (4 * sum(len(j.ids) for j in stream.jobs) + 4) * ulp(max(end, 1.0))
    if max_jobs < 1 or ticks < 1 or seconds <= 0 or error * ticks >= 0.25:
        raise ValueError("Unsupported certificate settings or time scale")
    origin = min(j.release for j in jobs)
    horizon = ceil((end - origin + error) * ticks)
    model = cp_model.CpModel()
    last = model.new_int_var(0, horizon, "last")
    intervals = [[] for _ in stream.nodes]
    for job in jobs:
        release = max(0, floor((job.release - origin - error) * ticks))
        # Rounding each component down permits all schedules. The domain filter uses
        # lower bounds from these same relaxed integer durations.
        up = np.maximum(0, np.floor((job.upload - error) * ticks)).astype(np.int64)
        work = np.where(
            np.isfinite(job.compute),
            np.maximum(0, np.floor((job.compute + job.download - error) * ticks)),
            horizon + 1,
        ).astype(np.int64)
        best = (up + work).min(axis=1)
        head = np.full(len(job.ids), release, dtype=np.int64)
        tail = np.zeros(len(job.ids), dtype=np.int64)
        for t in job.order:
            for c in job.children[t]:
                head[c] = max(head[c], head[t] + best[t])
        for t in reversed(job.order):
            tail[t] = max((best[c] + tail[c] for c in job.children[t]), default=0)
        ends = [
            model.new_int_var(int(head[t] + best[t]), int(horizon - tail[t]), "")
            for t in job.order
        ]
        ends = dict(zip(job.order, ends))
        ready = [
            model.new_int_var(int(head[t]), int(horizon - tail[t] - best[t]), "")
            for t in range(len(job.ids))
        ]
        for t in job.order:
            for c in job.children[t]:
                model.add(ready[c] >= ends[t])
            choices = []
            for s in np.flatnonzero(head[t] + up[t] + work[t] + tail[t] <= horizon):
                use = model.new_bool_var("")
                duration = int(work[t, s])
                model.add(
                    ends[t] >= ready[t] + int(up[t, s]) + duration
                ).only_enforce_if(use)
                interval = model.new_optional_fixed_size_interval_var(
                    ends[t] - duration, duration, use, ""
                )
                intervals[job.nodes[s]].append(interval)
                choices.append(use)
            model.add_exactly_one(choices)
            if not job.children[t]:
                model.add(last >= ends[t])
    for machine in intervals:
        if machine:
            model.add_no_overlap(machine)
    model.minimize(last)
    solver = cp_model.CpSolver()
    solver.parameters.max_deterministic_time = seconds
    solver.parameters.num_workers = 1
    status = solver.solve(model)
    if status in (cp_model.INFEASIBLE, cp_model.MODEL_INVALID):
        raise RuntimeError(
            f"An achieved schedule must map into the relaxation: {solver.status_name(status)}"
        )
    lb = origin - stream.origin + solver.best_objective_bound / ticks - error
    value = max(baseline - error, lb)
    if value > run.makespan + error:
        raise RuntimeError("Invalid makespan certificate")
    return value, solver.status_name(status)


def joint_ready(job, tasks, head):
    """Necessary capacitated Hall matching for tasks with a common finish deadline."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import maximum_bipartite_matching

    ids = np.asarray(tasks)
    release = head[ids, None] + job.upload[ids]
    service = job.compute[ids] + job.download[ids]
    alone = release + service
    lo = float(np.max(alone.min(axis=1)))
    if len(ids) == 1:
        return lo
    n = len(ids)

    def possible(deadline):
        # Outward epsilon enlarges the relaxation for binary64 boundary comparisons.
        margin = 32 * n * ulp(max(deadline, 1.0))
        feasible = alone <= deadline + margin
        if not np.all(np.any(feasible, axis=1)):
            return False
        if len(set(np.argmin(alone, axis=1))) == n:
            return True
        candidates = np.flatnonzero(feasible.any(axis=0))
        eligible = feasible[:, candidates]
        capacity = (deadline + margin) - np.min(
            np.where(eligible, release[:, candidates], np.inf), axis=0
        )
        fastest = np.sort(np.where(eligible, service[:, candidates], np.inf), axis=0)
        slots = (np.cumsum(fastest, axis=0) <= capacity + margin).sum(axis=0)
        if slots.sum() < n:
            return False
        edges = np.repeat(eligible, slots, axis=1)
        pairing = maximum_bipartite_matching(csr_matrix(edges), perm_type="column")
        return bool(np.all(pairing >= 0))

    if possible(lo):
        return lo
    hi = lo + float(job.duration[ids].sum())
    # lo is a proved infeasible deadline; every bisection preserves that property.
    for _ in range(14):
        mid = (lo + hi) / 2
        if possible(mid):
            hi = mid
        else:
            lo = mid
    return lo


def fork_bound(job):
    parents = [[] for _ in job.ids]
    for t, children in enumerate(job.children):
        for c in children:
            parents[c].append(t)
    head = np.full(len(job.ids), job.release, dtype=float)
    for t in job.order:
        if parents[t]:
            head[t] = joint_ready(job, parents[t], head)
    leaves = [t for t, ch in enumerate(job.children) if not ch]
    return joint_ready(job, leaves, head)


def certified_bound(stream, run):
    """Per-stream lower bound for a clairvoyant schedule with all eligible resources."""
    end = max(run.completions[stream.warmup :])
    error = (8 * sum(len(j.ids) for j in stream.jobs) + 32) * ulp(max(end, 1.0))
    bound = stream.bound + stream.origin
    # Even in a conflict-free system this workflow cannot finish earlier than its own
    # lower bound. An achieved completion is a valid pruning upper bound per workflow.
    for job in stream.jobs[stream.warmup :]:
        if run.completions[job.wid] > bound:
            bound = max(bound, fork_bound(job))
    value = max(0.0, bound - stream.origin - error)
    if value > run.makespan:
        raise RuntimeError("Analytical lower bound exceeds the feasible schedule")
    return value
