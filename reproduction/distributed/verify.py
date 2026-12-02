"""Independently verify event trajectories, offline certificates and exact tiny optima."""

import argparse
import csv
import hashlib
from itertools import product
from pathlib import Path
from struct import pack
from time import perf_counter

from paper import generate
from .certificate import certified_bound, relaxed_bound
from .oracle import exact_span, tiny
from .policy import Config
from .reference import run_reference
from .simulator import simulate
from .workload import DAX, draw


def digest(log):
    h = hashlib.sha256()
    for (w, t), (r, ready, start, end) in sorted(log.items()):
        h.update(pack("<iiiddd", w, t, r, ready, start, end))
    return h.hexdigest()


def parity(seeds):
    for scale, n, seed in product(("small", "medium", "large"), (1, 2, 3), seeds):
        stream = draw(scale, n, seed)
        sample = generate(DAX, scale, n, seed)
        start = perf_counter()
        run = simulate(stream, trace=True)
        matrix = perf_counter() - start
        start = perf_counter()
        expected = run_reference(sample, stream, Config())
        original = perf_counter() - start
        if (run.decisions, run.completions, run.events, run.probes) != expected:
            raise RuntimeError(f"Different event trajectories for {scale}/{n}/{seed}")
        yield dict(
            scale=scale,
            devices=n,
            seed=seed,
            tasks=run.tasks,
            events=run.events,
            makespan=run.makespan,
            trajectory_sha256=digest(run.decisions),
            matrix_seconds=matrix,
            b04_seconds=original,
        )


def exact(first, count):
    for seed in range(first, first + count):
        stream = tiny(seed)
        run = simulate(stream)
        opt, leaves = exact_span(stream)
        bound = certified_bound(stream, run)
        cp, status = relaxed_bound(stream, run, seconds=0.1, max_jobs=2, ticks=100)
        if max(bound, cp) > opt + 1e-8 or opt > run.makespan + 1e-8:
            raise RuntimeError(f"Invalid optimum bracket for tiny/{seed}")
        yield dict(
            seed=seed,
            tasks=run.tasks,
            makespan=run.makespan,
            optimal=opt,
            analytical_lower=bound,
            relaxed_lower=cp,
            cp_status=status,
            exhaustive_improvements=leaves,
        )


def frozen(manifest):
    """Replay the shipped policy against the prereview zero-latency trajectory hashes."""
    with manifest.open(newline="") as file:
        for row in csv.DictReader(file):
            scale, n, seed = row["scale"], int(row["devices"]), int(row["seed"])
            run = simulate(draw(scale, n, seed), trace=True)
            actual = digest(run.decisions)
            if (
                actual != row["frozen_trajectory_sha256"]
                or run.tasks != int(row["tasks"])
                or run.makespan != float(row["makespan"])
            ):
                raise RuntimeError(
                    f"Frozen-policy trajectory differs for {scale}/{n}/{seed}"
                )
            yield dict(row, trajectory_sha256=actual)


def save(path, rows):
    with path.open("w", newline="") as file:
        writer = None
        for row in rows:
            if writer is None:
                writer = csv.DictWriter(file, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            file.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("parity", "exact", "frozen"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", default=[90000, 190000])
    parser.add_argument("--first", type=int, default=45000)
    parser.add_argument("--count", type=int, default=128)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).parent / "results/frozen-parity.csv",
    )
    args = parser.parse_args()
    if args.kind == "frozen" and args.out.resolve() == args.manifest.resolve():
        parser.error(
            "The comparison output must be separate from its reference manifest"
        )
    rows = {
        "parity": lambda: parity(args.seeds),
        "exact": lambda: exact(args.first, args.count),
        "frozen": lambda: frozen(args.manifest),
    }
    save(args.out, rows[args.kind]())


if __name__ == "__main__":
    main()
