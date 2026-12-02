"""Extract validated B04 full-budget trees and evaluate frozen rules on fresh streams."""

import argparse
import csv
import io
import json
from functools import lru_cache
from pathlib import Path
from statistics import fmean
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]


def collect(extra):
    archive = ROOT / "reproduction/gpu/benchmark/rtx-3080-ti/raw-results.zip"
    runs = []
    with ZipFile(archive) as z:
        for name in sorted(z.namelist()):
            if name.startswith("search/trials/") and Path(name).match(
                "small-1-trial-*.json"
            ):
                runs.append(
                    (json.loads(z.read(name)), z.read(name[:-5] + ".csv").decode())
                )
    evidence = ROOT / "GPU测试/fogsim-gpu-evidence-20261127-134932/runs"
    for source in (evidence, extra):
        if source is None:
            continue
        for path in sorted(source.glob("*/*-trial-*.json")):
            runs.append(
                (json.loads(path.read_text()), path.with_suffix(".csv").read_text())
            )
    seen, rules, tests = set(), [], []
    for data, contents in runs:
        scale, devices, trial = (data[k] for k in ("scale", "devices", "trial"))
        key = scale, devices, trial
        if key in seen or (
            data["population"],
            data["generations"],
            len(data["history"]),
        ) != (1000, 51, 51):
            raise ValueError(f"Duplicate or incomplete full-budget run {key}")
        seen.add(key)
        if data["validation_seeds"] != list(range(80000, 80003)):
            raise ValueError(f"Unexpected validation seeds {key}")
        selected = data["selected"]
        best = min(data["validation"], key=lambda item: fmean(item["makespans"]))
        if best["pair"] != [selected["sequencing"], selected["routing"]]:
            raise ValueError(f"Unexpected validation winner {key}")
        rules.append(
            dict(
                scale=scale,
                devices=devices,
                trial=trial,
                validation=fmean(best["makespans"]),
                **selected,
            )
        )
        rows = list(csv.DictReader(io.StringIO(contents)))
        if [int(r["seed"]) for r in rows] != list(range(90000, 90030)):
            raise ValueError(f"Unexpected test stream {key}")
        for r in rows:
            if (r["scale"], int(r["devices"]), int(r["trial"])) != key:
                raise ValueError(f"Mislabeled archive {key}")
            tests.append(
                dict(
                    scale=scale,
                    devices=devices,
                    trial=trial,
                    seed=int(r["seed"]),
                    makespan=float(r["makespan"]),
                )
            )
    for s, d in {(s, d) for s, d, t in seen}:
        if {t for scale, n, t in seen if (scale, n) == (s, d)} != set(range(1, 31)):
            raise ValueError(f"Incomplete trial set for {s}/{d}")
    return sorted(rules, key=lambda r: (r["scale"], r["devices"], r["trial"])), tests


@lru_cache(maxsize=1024)
def encode(expr):
    from fogsim.gp.parser import parse_expression
    from fogsim.gp.program import compile_expression
    from gpu.fitness import OPS

    program = compile_expression(parse_expression(expr))
    return bytes(OPS.index(i.operand.value) for i in program.instructions)


def fresh(rules, seeds, engine, lanes, dax):
    from paper import draw_workload, generate, simulate_sample
    from gpu.fitness import attach_programs, device_scores, pack_draws

    for scale, devices in sorted({(r["scale"], r["devices"]) for r in rules}):
        group = [r for r in rules if (r["scale"], r["devices"]) == (scale, devices)]
        pairs = [(r["sequencing"], r["routing"]) for r in group]
        for seed in seeds:
            if engine == "python":
                sample = generate(dax, scale, devices, seed)
                scores = [
                    simulate_sample(sample, "MTGP", pair)["makespan"] for pair in pairs
                ]
            else:
                packed = pack_draws(draw_workload(dax, scale, devices, seed))
                merged = attach_programs(packed, pairs, encode)
                scores, _ = device_scores(merged, lanes, engine)
            for r, score in zip(group, scores, strict=True):
                yield dict(
                    scale=scale,
                    devices=devices,
                    trial=r["trial"],
                    seed=seed,
                    makespan=float(score),
                )


def write_rows(path, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(
            file, fieldnames=["scale", "devices", "trial", "seed", "makespan"]
        )
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    extraction = sub.add_parser("collect")
    extraction.add_argument("--extra", type=Path)
    extraction.add_argument("--out", required=True, type=Path)
    replay = sub.add_parser("replay")
    replay.add_argument("--rules", required=True, type=Path)
    replay.add_argument("--dax", required=True, type=Path)
    replay.add_argument(
        "--engine", choices=["python", "musa", "cuda"], default="python"
    )
    replay.add_argument("--lanes", type=int, default=128)
    replay.add_argument("--first-seed", type=int, default=190000)
    replay.add_argument("--count", type=int, default=30)
    replay.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "collect":
        rules, tests = collect(args.extra)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "rules.json").write_text(json.dumps(rules, indent=2) + "\n")
        write_rows(args.out / "mtgp-public.csv", tests)
    else:
        write_rows(
            args.out,
            fresh(
                json.loads(args.rules.read_text()),
                range(args.first_seed, args.first_seed + args.count),
                args.engine,
                args.lanes,
                args.dax,
            ),
        )


if __name__ == "__main__":
    main()
