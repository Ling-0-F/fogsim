"""Replay both routings on B04 and compare completion times for every workflow."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import json
from pathlib import Path

from paper import generate, run_kernel
from .simulator import simulate
from .workload import DAX, draw


def measure(case):
    rule, seed = case
    scale, n = rule["scale"], rule["devices"]
    stream = draw(scale, n, seed)
    ours = simulate(stream)
    ref = run_kernel(
        generate(DAX, scale, n, seed), "MTGP", (rule["sequencing"], rule["routing"])
    )
    completed = {r["workflow_id"]: r["completion_time"] for r in ref.workflow_records}
    return [
        dict(
            scale=scale,
            devices=n,
            seed=seed,
            trial=rule["trial"],
            workflow=j.wid,
            measured=int(j.wid >= stream.warmup),
            release=j.release,
            policy_finish=ours.completions[j.wid],
            mtgp_finish=completed[j.external_id],
        )
        for j in stream.jobs
    ]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rules", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    rules = json.loads(args.rules.read_text())
    cases = []
    for s, n in sorted({(r["scale"], r["devices"]) for r in rules}):
        rule = min(
            (r for r in rules if (r["scale"], r["devices"]) == (s, n)),
            key=lambda r: (r["validation"], r["trial"]),
        )
        for start in (90000, 190000):
            cases.extend((rule, seed) for seed in range(start, start + 30))
    temp = args.out.with_suffix(".part")
    with ProcessPoolExecutor(args.workers) as pool, temp.open("w", newline="") as f:
        writer = None
        for rows in pool.map(measure, cases):
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=rows[0])
                writer.writeheader()
            writer.writerows(rows)
            f.flush()
    temp.replace(args.out)


if __name__ == "__main__":
    main()
