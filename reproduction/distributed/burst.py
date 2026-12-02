"""Double the arrival rate halfway through a stream; compare identical frozen rules."""

import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from paper import generate, simulate_sample
from .certificate import certified_bound
from .simulator import simulate
from .workload import DAX, draw


def measure(case):
    rule, seed = case
    scale, devices = rule["scale"], rule["devices"]
    stream = draw(scale, devices, seed)
    sample = generate(DAX, scale, devices, seed)
    cut = stream.jobs[len(stream.jobs) // 2].release

    def release(time):
        return time if time <= cut else cut + 0.5 * (time - cut)

    jobs = [replace(j, release=release(j.release)) for j in stream.jobs]
    stream = replace(stream, jobs=jobs)
    workflows = tuple(
        replace(w, release_time=release(w.release_time)) for w in sample.spec.workflows
    )
    sample = replace(sample, spec=replace(sample.spec, workflows=workflows))
    run = simulate(stream)
    gp = simulate_sample(sample, "MTGP", (rule["sequencing"], rule["routing"]))
    return dict(
        scale=scale,
        devices=devices,
        seed=seed,
        trial=rule["trial"],
        policy_s=run.makespan,
        mtgp_s=gp["makespan"],
        lower_s=certified_bound(stream, run),
        rate_change_time=cut,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rules", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--count", type=int, default=8)
    p.add_argument("--first", type=int, default=290100)
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    rules = json.loads(args.rules.read_text())
    cases = []
    for scale in ("small", "medium", "large"):
        rule = min(
            (r for r in rules if r["scale"] == scale and r["devices"] == 3),
            key=lambda r: (r["validation"], r["trial"]),
        )
        cases.extend(
            (rule, seed) for seed in range(args.first, args.first + args.count)
        )
    with args.out.open("w", newline="") as f, ProcessPoolExecutor(args.workers) as pool:
        writer = None
        for row in pool.map(measure, cases):
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            f.flush()


if __name__ == "__main__":
    main()
