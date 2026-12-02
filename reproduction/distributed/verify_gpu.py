"""Check device trajectories against the frozen CPU study and time paired simulation batches."""

import argparse
import csv
import json
from itertools import islice
from pathlib import Path
from statistics import median
from time import perf_counter

from .gpu import simulate_many
from .simulator import simulate
from .verify import digest
from .workload import draw


def fixed_boundaries(engine):
    from fogsim.instances.spec import (
        InstanceSpec,
        OptionSpec,
        ResourceSpec,
        TaskSpec,
        WorkflowSpec,
    )
    from gpu.verify_boundaries import fixtures

    from .indistinguishable import fork
    from .workload import from_spec

    streams = [from_spec(sample.spec, sample.warmup) for _, sample, _, _ in fixtures()]
    streams.extend(from_spec(fork(k).spec) for k in (2, 4, 8, 16))
    # Check both the on-chip path and the path for more than 128 eligible resources.
    for width in (13, 137):
        nodes = tuple(ResourceSpec(str(i), "EDGE") for i in range(width))
        options = tuple(OptionSpec(r.id, 1.0, 3.0, 1.0) for r in nodes)
        tasks = (TaskSpec("wide", options[:-1]), TaskSpec("narrow", options[-1:]))
        resources = (ResourceSpec("local", "MOBILE"), *nodes)
        streams.append(
            from_spec(
                InstanceSpec(resources, (WorkflowSpec(91, "local", 0.0, tasks, ()),))
            )
        )
    expected = [simulate(s, trace=True) for s in streams]
    for width in (1, 17, 32, 64, 128):
        actual, _ = simulate_many(streams, engine, lanes=width, trace=True)
        if actual != expected:
            raise RuntimeError(f"Fixed-input trajectory differs at width {width}")
    job = WorkflowSpec(
        0,
        "local",
        float(2**56),
        (TaskSpec("tiny", (OptionSpec("local", 0.0, 1.0, 0.0),)),),
        (),
    )
    extreme = from_spec(InstanceSpec(resources, (job,)))
    try:
        simulate_many([extreme], engine)
    except ValueError as error:
        if "Unrepresentable execution end" not in str(error):
            raise
    else:
        raise AssertionError("A positive duration lost to the clock was accepted")
    return len(streams)


def verify(engine, size, lanes, results, out):
    def key(row):
        return row["scale"], int(row["devices"]), int(row["seed"])

    metrics = {}
    for name in ("public", "fresh"):
        with (results / f"{name}.csv").open(newline="") as file:
            metrics.update(
                (key(row), row)
                for row in csv.DictReader(file)
                if row["method"] == "slack"
            )
    with (results / "frozen-parity.csv").open(newline="") as file:
        manifest = list(csv.DictReader(file))
    if len(manifest) != 540 or len(metrics) != 540:
        raise ValueError("Expected the full nine-scenario reference study")
    fixed = fixed_boundaries(engine)
    groups = iter(manifest)
    counts = {"streams": 0, "tasks": 0, "events": 0}
    while batch := list(islice(groups, size)):
        streams = [draw(*key(row)) for row in batch]
        runs, _ = simulate_many(streams, engine, lanes=lanes, trace=True)
        for row, run in zip(batch, runs):
            actual = digest(run.decisions)
            baseline = metrics[key(row)]
            if actual != row["trajectory_sha256"] or run.makespan != float(
                row["makespan"]
            ):
                raise RuntimeError(f"Trajectory mismatch at {key(row)}: {actual}")
            for name in ("events", "tasks", "probes", "notices", "remote_tasks"):
                if getattr(run, name) != int(baseline[name]):
                    raise RuntimeError(f"{name} differs at {key(row)}")
            counts["streams"] += 1
            counts["tasks"] += run.tasks
            counts["events"] += run.events
        print("Verified", counts, flush=True)
    out.write_text(
        json.dumps(
            dict(
                engine=engine, lanes=lanes, batch_size=size, fixed_cases=fixed, **counts
            ),
            indent=2,
        )
        + "\n"
    )


def cpu_batch(streams):
    begin = perf_counter()
    runs = [simulate(s) for s in streams]
    return runs, {"wall_s": perf_counter() - begin}


def benchmark(engine, size, lanes, repeats, out):
    rows = []
    for scale, devices in (("small", 1), ("medium", 2), ("large", 3)):
        streams = [draw(scale, devices, 90000 + i) for i in range(size)]
        # Preload immutable workflow attributes for both methods and warm the device.
        for stream in streams:
            for job in stream.jobs:
                _ = job.competitiveness
        simulate_many(streams[:1], engine, lanes=lanes)
        cpu, gpu, kernels = [], [], []
        for repeat in range(repeats):
            if repeat % 2:
                actual, device_time = simulate_many(streams, engine, lanes=lanes)
                expected, host_time = cpu_batch(streams)
            else:
                expected, host_time = cpu_batch(streams)
                actual, device_time = simulate_many(streams, engine, lanes=lanes)
            cpu.append(host_time["wall_s"])
            gpu.append(device_time["wall_s"])
            kernels.append(device_time["kernel_s"])
            if actual != expected:
                raise RuntimeError(f"Timing inputs differ for {scale}/{devices}")
        row = {
            "scale": scale,
            "devices": devices,
            "seeds": size,
            "lanes": lanes,
            "cpu_s": cpu,
            "gpu_s": gpu,
            "kernel_s": kernels,
            "speedup": median(cpu) / median(gpu),
        }
        rows.append(row)
        print(json.dumps(row), flush=True)
    out.write_text(json.dumps({"engine": engine, "timings": rows}, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "benchmark"))
    parser.add_argument("--engine", required=True, choices=("musa", "cuda"))
    parser.add_argument("--lanes", type=int, default=32)
    parser.add_argument("--batch-size", type=int, default=24)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--results", type=Path, default=Path(__file__).with_name("results")
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.lanes <= 128 or min(args.batch_size, args.repeats) < 1:
        parser.error("Invalid block width, batch size or repetition count")
    if args.action == "verify":
        verify(args.engine, args.batch_size, args.lanes, args.results, args.out)
    else:
        benchmark(args.engine, args.batch_size, args.lanes, args.repeats, args.out)
