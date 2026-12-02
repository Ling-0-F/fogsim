"""Isolate the routing gain under the identical, validation-selected MTGP sequencing rule."""

import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from paper import generate, simulate_sample
from .policy import Config
from .reference import run_reference
from .workload import DAX, draw


def measure(args):
    rule, seed, positive = args
    scale, n = rule["scale"], rule["devices"]
    stream = draw(scale, n, seed)
    sample = generate(DAX, scale, n, seed)
    _, completions, _, _ = run_reference(
        sample, stream, Config(), sequencing=rule["sequencing"]
    )
    score = max(completions[stream.warmup :]) - stream.origin
    gp = ""
    if positive:
        gp = simulate_sample(sample, "MTGP", (rule["sequencing"], rule["routing"]))[
            "makespan"
        ]
    return dict(
        scale=scale,
        devices=n,
        seed=seed,
        trial=rule["trial"],
        hybrid_s=score,
        canonical_gp_s=gp,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    rules = json.loads(args.rules.read_text())
    groups = sorted({(r["scale"], r["devices"]) for r in rules})
    jobs = []
    for scale, devices in groups:
        group = [r for r in rules if (r["scale"], r["devices"]) == (scale, devices)]
        rule = min(group, key=lambda r: (r["validation"], r["trial"]))
        for first in (90000, 190000):
            jobs.extend((rule, s, s == first) for s in range(first, first + args.count))
    temp = args.out.with_suffix(".part")
    with temp.open("w", newline="") as file, ProcessPoolExecutor(args.workers) as pool:
        writer = None
        for row in pool.map(measure, jobs):
            if writer is None:
                writer = csv.DictWriter(file, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            file.flush()
    temp.replace(args.out)


if __name__ == "__main__":
    main()
