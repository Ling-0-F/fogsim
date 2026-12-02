"""Run Table VII baselines on shared test instances in all Table V scenarios."""
import argparse
import csv
import multiprocessing
from contextlib import ExitStack
from pathlib import Path

from paper import BASELINES, SCALES, benchmark


def gpu_benchmark(cases, args):
    from distributed.gpu import batches

    for batch, streams, runs, _ in batches(cases, args.engine, args.batch_size, args.lanes, args.dax):
        rows = []
        for (scale, devices, seed), stream, result in zip(batch, streams, runs):
            rows.append(dict(scale=scale, devices=devices, seed=seed, method="SlackRouting",
                             makespan=result.makespan, workflows=len(stream.jobs),
                             measured=len(stream.jobs) - stream.warmup, tasks=result.tasks, events=result.events))
        yield rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dax", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--instances", type=int, default=30)
    p.add_argument("--first-seed", type=int, default=90000)
    p.add_argument("--methods", nargs="+", choices=(*BASELINES, "SlackRouting"), default=None)
    p.add_argument("--engine", choices=("cpu", "musa", "cuda"), default="cpu")
    p.add_argument("--batch-size", type=int, default=24)
    p.add_argument("--lanes", type=int, default=32)
    args = p.parse_args()
    if args.methods is None:
        args.methods = BASELINES if args.engine == "cpu" else ["SlackRouting"]
    if args.engine != "cpu" and args.methods != ["SlackRouting"]:
        p.error("Select SlackRouting for the GPU backend")
    if args.batch_size < 1 or not 1 <= args.lanes <= 128:
        p.error("Choose a positive batch size and 1–128 lanes")
    if args.instances < 1 or args.workers < 1:
        p.error("instances and workers must be positive")
    cases = [(scale, devices, args.first_seed + i)
             for scale in SCALES for devices in (1, 2, 3) for i in range(args.instances)]
    with args.out.open("x", newline="") as f, ExitStack() as stack:
        if args.engine == "cpu":
            pool = stack.enter_context(multiprocessing.Pool(args.workers))
            jobs = [(str(args.dax.resolve()), *case, args.methods, None) for case in cases]
            batches = pool.imap(benchmark, jobs)
        else:
            batches = gpu_benchmark(cases, args)
        table = csv.DictWriter(f, fieldnames="scale devices seed method makespan workflows measured tasks events".split())
        table.writeheader()
        for rows in batches:
            table.writerows(rows)
            f.flush()


if __name__ == "__main__":
    main()
