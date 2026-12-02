"""Run a distributed policy on fixed or generated B04 streams and reproduce the paired experiment."""

import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from itertools import product
from pathlib import Path
from time import perf_counter

from .certificate import certified_bound
from .policy import Config
from .simulator import simulate
from .workload import draw, from_spec

CONFIGS = {
    "slack": Config(),
    "earliest": Config(mode="earliest"),
    "lsq": Config(mode="lsq"),
    "sender": Config(mode="sender"),
    "local-horizon": Config(share_horizon=False),
    "no-scarcity": Config(scarcity=0.0),
    "no-residual": Config(feedback=False),
    "no-notice": Config(announce=False),
    "rtt-50ms": Config(rtt=0.05),
    "rtt-1s": Config(rtt=1.0),
}


def measure(stream, methods):
    lower = None
    for method in methods:
        begin = perf_counter()
        result = simulate(stream, CONFIGS[method])
        wall = perf_counter() - begin
        if lower is None:
            lower = certified_bound(stream, result)
        yield metrics(stream, method, result, lower, wall)


def metrics(stream, method, result, lower, wall):
    if result.makespan + 1e-7 < lower:
        raise RuntimeError("An achieved makespan is below its certificate")
    release_span = max(j.release for j in stream.jobs[stream.warmup :]) - stream.origin
    return {
        "method": method,
        "makespan": result.makespan,
        "lower": lower,
        "path_lower": stream.bound,
        "release_span": release_span,
        "workflows": len(stream.jobs),
        "measured": len(stream.jobs) - stream.warmup,
        "tasks": result.tasks,
        "events": result.events,
        "probes": result.probes,
        "notices": result.notices,
        "remote_tasks": result.remote_tasks,
        "wall_seconds": wall,
    }


def cell(args):
    scale, devices, seed, methods = args
    stream = draw(scale, devices, seed)
    return [
        dict(scale=scale, devices=devices, seed=seed, **row)
        for row in measure(stream, methods)
    ]


def gpu_rows(cases, engine, batch_size, lanes):
    from .gpu import batches

    for batch, streams, runs, timing in batches(cases, engine, batch_size, lanes):
        for (scale, devices, seed), stream, run in zip(batch, streams, runs):
            row = metrics(
                stream,
                "slack",
                run,
                certified_bound(stream, run),
                timing["wall_s"] / len(batch),
            )
            yield [dict(scale=scale, devices=devices, seed=seed, **row)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    fixed = sub.add_parser("fixed")
    fixed.add_argument("instance", type=Path)
    fixed.add_argument("--warmup", type=int, default=0)
    fixed.add_argument("--method", choices=CONFIGS, default="slack")
    run = sub.add_parser("run")
    run.add_argument(
        "--scales",
        nargs="+",
        choices=["small", "medium", "large"],
        default=["small", "medium", "large"],
    )
    run.add_argument("--devices", nargs="+", type=int, default=[1, 2, 3])
    run.add_argument("--first-seed", type=int, default=90000)
    run.add_argument("--count", type=int, default=30)
    run.add_argument("--methods", nargs="+", choices=CONFIGS, default=None)
    run.add_argument("--workers", type=int, default=3)
    run.add_argument("--out", type=Path, required=True)
    for command in (run, fixed):
        command.add_argument("--engine", choices=("cpu", "musa", "cuda"), default="cpu")
        command.add_argument("--lanes", type=int, default=32)
    run.add_argument("--batch-size", type=int, default=24)
    args = parser.parse_args()
    if not 1 <= args.lanes <= 128:
        parser.error("GPU block width must be between 1 and 128")
    if args.command == "fixed":
        from fogsim.instances.fixed import parse_instance

        spec = parse_instance(json.loads(args.instance.read_text()))
        stream = from_spec(spec, args.warmup)
        if args.engine == "cpu":
            row = next(measure(stream, [args.method]))
        else:
            from .gpu import simulate_many

            if args.method != "slack":
                parser.error(
                    "The GPU backend implements the default zero-RTT slack policy"
                )
            results, timing = simulate_many([stream], args.engine, lanes=args.lanes)
            result = results[0]
            row = metrics(
                stream,
                "slack",
                result,
                certified_bound(stream, result),
                timing["wall_s"],
            )
        print(json.dumps(row, indent=2))
        return
    if min(args.count, args.workers, args.batch_size, *args.devices) < 1:
        parser.error("Count, workers, batch size and devices must be positive")
    if args.methods is None:
        args.methods = list(CONFIGS) if args.engine == "cpu" else ["slack"]
    if args.engine != "cpu" and args.methods != ["slack"]:
        parser.error("The GPU backend implements the default zero-RTT slack policy")
    cases = [
        (*values, args.methods)
        for values in product(
            args.scales,
            args.devices,
            range(args.first_seed, args.first_seed + args.count),
        )
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temp = args.out.with_suffix(args.out.suffix + ".part")
    with temp.open("w", newline="") as file, ExitStack() as stack:
        writer = None
        if args.engine == "cpu":
            pool = stack.enter_context(ProcessPoolExecutor(args.workers))
            groups = pool.map(cell, cases)
        else:
            groups = gpu_rows(
                (c[:3] for c in cases), args.engine, args.batch_size, args.lanes
            )
        for rows in groups:
            if writer is None:
                writer = csv.DictWriter(file, fieldnames=rows[0])
                writer.writeheader()
            writer.writerows(rows)
            file.flush()
    temp.replace(args.out)


if __name__ == "__main__":
    main()
