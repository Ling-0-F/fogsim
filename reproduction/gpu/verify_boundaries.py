"""Replay the three general-input GPU regressions against canonical B04 task records."""

import ctypes as ct
import itertools
from argparse import ArgumentParser

from fogsim.instances.identity import resource_identities
from fogsim.instances.spec import (
    InstanceSpec,
    OptionSpec,
    ResourceSpec,
    TaskSpec,
    WorkflowSpec,
)
from paper import Sample, run_kernel

from . import fitness as gpu


def fixtures():
    from .benchmark.scaling.edge_cases import scenario

    yield (
        "original-peer-fixture",
        scenario(True),
        ("PT", "(/ UT UT)"),
        ([0], [1, 1, 14]),
    )

    resources = tuple(
        ResourceSpec(r, kind)
        for r, kind in (("M0", "MOBILE"), ("M1", "MOBILE"), ("E0", "EDGE"))
    )

    def job(w, owner, release, options):
        tasks = tuple(
            TaskSpec(str(i), tuple(OptionSpec(r, 0.0, cost, 0.0) for r, cost in row))
            for i, row in enumerate(options)
        )
        return WorkflowSpec(
            w,
            owner,
            release,
            tasks,
            tuple((a.id, b.id) for a, b in itertools.pairwise(tasks)),
        )

    def stream(jobs, warmup=0):
        return Sample(
            InstanceSpec(resources, tuple(jobs)),
            warmup,
            sum(len(j.tasks) for j in jobs),
            {},
            {},
            {},
        )

    ties = job(
        0,
        "M1",
        0.0,
        [[("E0", 1), ("M0", 1)], [("M0", 1), ("E0", 1)], [("E0", 1), ("M1", 1)]],
    )
    yield "candidate-order", stream([ties]), ("PT", "(/ UT UT)"), ([0], [1, 1, 14])
    yield "resource-independent", stream([ties]), ("PT", "NTR"), ([0], [9])
    a = job(0, "M0", 0.0, [[("M1", 1)], [("E0", 1)], [("M0", 3)]])
    b = job(1, "M1", 0.0, [[("M0", 1)], [("E0", 1)]])
    yield "peer-finish", stream([a, b]), ("PT", "PT"), ([0], [0])
    yield (
        "warmup-origin",
        stream([job(i, "M0", r, [[("M0", 1)]]) for i, r in enumerate((0, 10, 2))], 1),
        ("PT", "PT"),
        ([0], [0]),
    )


def verify(engine):
    for name, sample, pair, bytecode in fixtures():
        expected = run_kernel(sample, "MTGP", pair)
        records = {(v["workflow_id"], v["task_id"]): v for v in expected.task_records}
        ids = [r.id for r in resource_identities(sample.spec.resources)]
        rows = [records[w.id, t.id] for w in sample.spec.workflows for t in w.tasks]
        reference = expected.workflow_records[sample.warmup :]
        score = max(v["completion_time"] for v in reference) - min(
            v["release_time"] for v in reference
        )
        for compact in (False, True):
            packed = gpu.attach_programs(
                gpu.pack_instance(sample, compact=compact), [bytecode], lambda x: x
            )
            d, ints, doubles = packed
            columns = gpu.option_columns(d, doubles)
            ranks = gpu.option_ranks(d, ints, columns)
            library = gpu.selected_library(engine)
            fn = gpu.ranked_function(library)
            for width in (1, 17, 32, 128):
                status, fit, ms = ct.c_int(), ct.c_double(), ct.c_float()
                dest, clocks = (ct.c_int * d.tasks)(), (ct.c_double * (5 * d.tasks))()
                err = fn(
                    d,
                    ct.cast(ints.buffer_info()[0], gpu.INT_PTR),
                    ct.cast(doubles.buffer_info()[0], gpu.DOUBLE_PTR),
                    ct.byref(status),
                    ct.byref(fit),
                    1,
                    dest,
                    clocks,
                    width,
                    ct.byref(ms),
                    columns,
                    ranks,
                )
                if err:
                    raise RuntimeError(err.decode())
                assert (
                    status.value == expected.processed_event_count
                    and fit.value == score
                ), (name, width)
                for i, row in enumerate(rows):
                    assert ids[dest[i]] == row["resource_id"], (name, i, row)
                    for j, field in enumerate(
                        (
                            "dispatch_time",
                            "arrival_time",
                            "start_time",
                            "compute_finish_time",
                            "finish_time",
                        )
                    ):
                        assert clocks[j * d.tasks + i] == row[field], (name, i, field)
            values, _, _ = gpu.device_test_scores([packed, packed], 32, engine)
            assert values == [score, score]
        print(
            f"{name}: {len(rows)} task records matched, makespan {score:g}", flush=True
        )


def static_routes(engine):
    """Exercise the large-generation precomputed-route kernel with alternating equal choices."""
    resources = (
        ResourceSpec("M0", "MOBILE"),
        *(ResourceSpec(f"E{i}", "EDGE") for i in range(95)),
    )
    options = (OptionSpec("E0", 0.0, 1.0, 0.0), OptionSpec("E1", 0.0, 1.0, 0.0))
    tasks = tuple(
        TaskSpec(str(i), options if i % 2 == 0 else options[::-1]) for i in range(2048)
    )
    job = WorkflowSpec(
        0, "M0", 0.0, tasks, tuple((a.id, b.id) for a, b in itertools.pairwise(tasks))
    )
    sample = Sample(InstanceSpec(resources, (job,)), 0, len(tasks), {}, {}, {})
    pairs = [([0], [0])] * 128
    d, ints, doubles = gpu.attach_programs(
        gpu.pack_instance(sample), pairs, lambda x: x
    )
    columns = gpu.option_columns(d, doubles)
    fn = gpu.ranked_function(gpu.selected_library(engine))
    status, scores, ms = (
        (ct.c_int * d.policies)(),
        (ct.c_double * d.policies)(),
        ct.c_float(),
    )
    routes, times = (ct.c_int * d.tasks)(), (ct.c_double * (5 * d.tasks))()
    error = fn(
        d,
        ct.cast(ints.buffer_info()[0], gpu.INT_PTR),
        ct.cast(doubles.buffer_info()[0], gpu.DOUBLE_PTR),
        status,
        scores,
        1,
        routes,
        times,
        64,
        ct.byref(ms),
        columns,
        gpu.option_ranks(d, ints, columns),
    )
    if error:
        raise RuntimeError(error.decode())
    assert (
        list(scores) == [d.tasks] * d.policies
        and list(status) == [3 * d.tasks + 1] * d.policies
    )
    assert list(routes) == [1 + t % 2 for t in range(d.tasks)]
    print(
        f"Static-route precomputation matched {d.tasks} original option-list tie breaks",
        flush=True,
    )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("musa", "cuda"), required=True)
    engine = parser.parse_args().engine
    verify(engine)
    static_routes(engine)
