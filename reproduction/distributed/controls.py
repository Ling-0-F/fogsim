"""Compare the seven B04 heuristics and two all-destination online controls on matched inputs."""

import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

import numpy as np
from paper import BASELINES

from .analyze import indexed, read, write
from .policy import Config
from .simulator import simulate
from .workload import draw


def all_destinations(case):
    scale, devices, seed = case
    stream = draw(scale, devices, seed)
    rows = []
    for method in ("earliest", "slack"):
        run = simulate(stream, Config(mode=method, probes=len(stream.nodes)))
        rows.append(
            dict(
                scale=scale,
                devices=devices,
                seed=seed,
                method="all-" + method,
                makespan=run.makespan,
                tasks=run.tasks,
                probes=run.probes,
            )
        )
    return rows


def measure(root, workers):
    dest = root / "all-destinations.csv"
    temp = dest.with_suffix(".part")
    with ProcessPoolExecutor(workers) as pool, temp.open("w", newline="") as output:
        writer = csv.DictWriter(
            output, fieldnames="scale devices seed method makespan tasks probes".split()
        )
        writer.writeheader()
        for first in (90000, 190000):
            cases = product(
                ("small", "medium", "large"), (1, 2, 3), range(first, first + 30)
            )
            for rows in pool.map(all_destinations, cases):
                writer.writerows(rows)
                output.flush()
    temp.replace(dest)


def summarize(root):
    archive = Path(__file__).resolve().parents[1] / "results/baselines.csv"
    full = indexed(
        read(root / "all-destinations.csv"), ("scale", "devices", "seed", "method")
    )
    output = []
    for split, first, native in (
        ("public", 90000, archive),
        ("fresh", 190000, root / "reference-heuristics-fresh.csv"),
    ):
        raw = indexed(read(native), ("scale", "devices", "seed", "method"))
        primary = indexed(
            read(root / (split + ".csv")), ("scale", "devices", "seed", "method")
        )
        for scale, devices in product(("small", "medium", "large"), ("1", "2", "3")):
            keys = [(scale, devices, str(seed)) for seed in range(first, first + 30)]
            target = np.array([float(primary[(*k, "slack")]["makespan"]) for k in keys])
            reference = {}
            for method in (*BASELINES, "all-earliest", "all-slack"):
                table = full if method.startswith("all-") else raw
                if any(
                    table[(*k, method)]["tasks"] != primary[(*k, "slack")]["tasks"]
                    for k in keys
                ):
                    raise ValueError(
                        f"Input size mismatch for {method} in {scale}/{devices}"
                    )
                reference[method] = np.array(
                    [float(table[(*k, method)]["makespan"]) for k in keys]
                )
            reference["per-stream-best-of-seven"] = np.min(
                [reference[m] for m in BASELINES], axis=0
            )
            for method, scores in reference.items():
                diff = scores - target
                output.append(
                    dict(
                        split=split,
                        scale=scale,
                        devices=devices,
                        method=method,
                        policy_s=target.mean(),
                        reference_s=scores.mean(),
                        gain_pct=100 * (1 - target.mean() / scores.mean()),
                        wins=int((diff > 1e-8).sum()),
                        ties=int((np.abs(diff) <= 1e-8).sum()),
                        losses=int((diff < -1e-8).sum()),
                    )
                )
    write(root / "controls-summary.csv", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "summarize"))
    parser.add_argument("results", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.command == "run":
        measure(args.results, args.workers)
    else:
        summarize(args.results)
