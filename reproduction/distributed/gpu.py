"""Batched device execution of the published zero-RTT SlackRouting policy."""

import ctypes as ct
from functools import lru_cache
from time import perf_counter

import numpy as np
from fogsim.simulation.event_queue import JavaPriorityQueue
from gpu.fitness import DOUBLE_PTR, INT_PTR, Shape, selected_library

from .simulator import Run


def pack(stream):
    jobs = stream.jobs
    nw, nr = len(jobs), len(stream.nodes)
    first = np.cumsum([0, *(len(job.ids) for job in jobs)], dtype=np.int32)
    nt = int(first[-1])
    # Original slot order resolves equal prices, even on peer-mobile or sparse inputs.
    nodes = np.full((nw, nr), -1, dtype=np.int32)
    values = np.zeros((nw, nr))
    times = np.zeros((3, nt, nr))
    edges, offsets = [], [0]
    for w, job in enumerate(jobs):
        nodes[w, : len(job.nodes)] = job.nodes
        values[w, job.nodes] = job.competitiveness
        begin, end = first[w : w + 2]
        for matrix, source in zip(times, (job.upload, job.compute, job.download)):
            block = matrix[begin:end]
            block[:, job.nodes] = np.where(np.isfinite(source), source, 0.0)
        for successors in job.children:
            edges.extend(begin + child for child in sorted(successors))
            offsets.append(len(edges))
    release = [job.release for job in jobs]
    order = sorted(range(nw), key=lambda w: jobs[w].external_id)
    ids = np.empty(nw, dtype=np.int32)
    ids[order] = np.arange(nw)
    initial = JavaPriorityQueue(
        lambda a, b: -1 if (release[a], ids[a]) <= (release[b], ids[b]) else 1
    )
    for w in sorted(range(nw), key=lambda w: (jobs[w].owner, release[w], ids[w])):
        initial.offer(w)
    ints = np.concatenate(
        (
            np.repeat(np.arange(nw), np.diff(first)),
            [j.owner for j in jobs],
            first,
            np.concatenate([j.degree for j in jobs]),
            offsets,
            edges,
            np.arange(nr),
            [0],
            [w << 2 for w in initial.snapshot()],
            ids,
            nodes.ravel(),
        )
    ).astype(np.int32)
    floats = np.concatenate(
        (
            release,
            times.ravel(),
            np.concatenate([j.tail for j in jobs]),
            np.concatenate([j.duration for j in jobs]),
            [j.critical_path for j in jobs],
            values.ravel(),
        )
    )
    return (
        Shape(nt, nr, nw, stream.mobiles, len(edges), stream.warmup, 0, 0),
        ints,
        floats,
        first,
    )


@lru_cache(maxsize=2)
def native(path):
    library = ct.CDLL(path)
    try:
        fn = library.slack_routing_many
    except AttributeError as exc:
        raise RuntimeError(
            f"Rebuild {path} with the SlackRouting device kernel"
        ) from exc
    fn.argtypes = [
        ct.c_int,
        ct.POINTER(Shape),
        INT_PTR,
        DOUBLE_PTR,
        INT_PTR,
        DOUBLE_PTR,
        INT_PTR,
        DOUBLE_PTR,
        ct.c_int,
        ct.POINTER(ct.c_float),
    ]
    fn.restype = ct.c_char_p
    return fn


def simulate_many(streams, engine, *, lanes=32, trace=False):
    """Return CPU-compatible Runs and timings. The call includes packing and transfer."""
    if not streams or not 1 <= lanes <= 128:
        raise ValueError(
            "A nonempty batch and a block width from 1 to 128 are required"
        )
    started = perf_counter()
    fn = native(selected_library(engine))
    packed = [pack(stream) for stream in streams]
    n = len(streams)
    shapes = (Shape * n)(*(item[0] for item in packed))
    ints = np.concatenate([item[1] for item in packed])
    values = np.concatenate([item[2] for item in packed])
    nt = sum(d.tasks for d in shapes)
    stats = np.empty((n, 4), dtype=np.int32)
    scores = np.empty(n)
    routes = np.empty(nt, dtype=np.int32)
    times = np.empty(3 * nt)
    kernel = ct.c_float()
    error = fn(
        n,
        shapes,
        ints.ctypes.data_as(INT_PTR),
        values.ctypes.data_as(DOUBLE_PTR),
        stats.ctypes.data_as(INT_PTR),
        scores.ctypes.data_as(DOUBLE_PTR),
        routes.ctypes.data_as(INT_PTR),
        times.ctypes.data_as(DOUBLE_PTR),
        lanes,
        ct.byref(kernel),
    )
    if error:
        raise RuntimeError(error.decode())
    results = []
    offset = 0
    for stream, d, score, counters, item in zip(streams, shapes, scores, stats, packed):
        events, probes, notices, remote = map(int, counters)
        if events == -1:
            raise ValueError("Unrepresentable execution end on device")
        if events != 3 * d.tasks + d.workflows:
            raise RuntimeError(f"Incomplete SlackRouting device simulation ({events})")
        first = item[3]
        end = offset + d.tasks
        dispatch, start, finish = times[3 * offset : 3 * end].reshape(3, d.tasks)
        completions = np.maximum.reduceat(finish, first[:-1]).tolist()
        decisions = {}
        if trace:
            for w in range(d.workflows):
                for local, t in enumerate(range(first[w], first[w + 1])):
                    decisions[w, local] = (
                        int(routes[offset + t]),
                        float(dispatch[t]),
                        float(start[t]),
                        float(finish[t]),
                    )
        results.append(
            Run(
                float(score),
                completions,
                decisions,
                events,
                d.tasks,
                probes,
                notices,
                remote,
            )
        )
        offset = end
    return results, {
        "kernel_s": kernel.value / 1000,
        "wall_s": perf_counter() - started,
    }


def batches(cases, engine, size, lanes, dax=None, *, trace=False):
    """Yield a batch at a time, keeping peak device memory independent of seed count."""
    from itertools import islice

    from .workload import DAX, draw

    if size < 1:
        raise ValueError("Batch size must be positive")
    cases = iter(cases)
    while batch := list(islice(cases, size)):
        streams = [draw(*case, dax=DAX if dax is None else dax) for case in batch]
        runs, timing = simulate_many(streams, engine, lanes=lanes, trace=trace)
        yield batch, streams, runs, timing
