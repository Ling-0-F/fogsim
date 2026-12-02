"""Paired B04 comparisons with separate resampling of streams and MTGP training trials."""

import argparse
import csv
import json
from itertools import product
from pathlib import Path

import numpy as np
from scipy.stats import binomtest


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def bootstrap(a, g, winner, rng, repeats=10000):
    # Training trials all share the same test streams. Resampling the Cartesian
    # product as independent observations would understate uncertainty.
    n, m = g.shape
    seeds = rng.multinomial(m, np.ones(m) / m, size=repeats) / m
    trials = rng.multinomial(n, np.ones(n) / n, size=repeats) / n
    ours = seeds @ a
    average = np.sum((trials @ g) * seeds, axis=1)
    champ = seeds @ g[winner]
    return tuple(
        np.percentile(100 * (1 - ours / base), [2.5, 97.5]) for base in (average, champ)
    )


def indexed(rows, keys):
    result = {}
    for row in rows:
        k = tuple(row[key] for key in keys)
        if k in result:
            raise ValueError(f"Duplicate measurements {k}")
        result[k] = row
    return result


def analyze(root, *, partial=False):
    rules = json.loads((root / "rules.json").read_text())
    comparisons, mechanisms = [], []
    rng = np.random.default_rng(782698)
    for label, first in (("public", 90000), ("fresh", 190000)):
        outcomes = read(root / (label + ".csv"))
        gp = read(root / ("mtgp-" + label + ".csv"))
        raw = indexed(gp, ("scale", "devices", "trial", "seed"))
        data = indexed(outcomes, ("scale", "devices", "method", "seed"))
        for scale, devices in product(("small", "medium", "large"), (1, 2, 3)):
            group = sorted(
                (r for r in rules if (r["scale"], r["devices"]) == (scale, devices)),
                key=lambda r: r["trial"],
            )
            if not group and partial:
                continue
            if [r["trial"] for r in group] != list(range(1, 31)):
                raise ValueError(f"Incomplete training trials for {scale}/{devices}")
            winner = min(range(30), key=lambda i: group[i]["validation"])
            seeds = list(range(first, first + 30))
            base = (scale, str(devices))
            g = np.asarray(
                [
                    [float(raw[(*base, str(t), str(s))]["makespan"]) for s in seeds]
                    for t in range(1, 31)
                ]
            )
            sampled = [data[(*base, "slack", str(s))] for s in seeds]
            metrics = lambda col: np.asarray([float(r[col]) for r in sampled])
            a, lb, release = map(metrics, ("makespan", "lower", "release_span"))
            mean = g.mean(axis=0)
            champion = g[winner]
            if np.any(a < lb - 1e-7) or np.any(g < lb[None, :] - 1e-7):
                raise ValueError("A measured result falls below the lower bound")
            (lo, hi), (clo, chi) = bootstrap(a, g, winner, rng)
            ties = np.isclose(a, champion, rtol=0, atol=1e-8)
            wins = int(np.count_nonzero((a < champion) & ~ties))
            losses = int((~ties).sum()) - wins
            gaps = 100 * (a / lb - 1)
            comparisons.append(
                dict(
                    split=label,
                    scale=scale,
                    devices=devices,
                    streams=len(seeds),
                    trials=len(group),
                    validation_trial=winner + 1,
                    policy_s=a.mean(),
                    lower_s=lb.mean(),
                    mtgp_s=mean.mean(),
                    validation_winner_s=champion.mean(),
                    best_per_stream_s=g.min(axis=0).mean(),
                    gain_pct=100 * (1 - a.mean() / mean.mean()),
                    gain_lo=lo,
                    gain_hi=hi,
                    champion_gain_pct=100 * (1 - a.mean() / champion.mean()),
                    champion_lo=clo,
                    champion_hi=chi,
                    champion_wins=wins,
                    champion_ties=int(ties.sum()),
                    champion_losses=losses,
                    champion_sign_p=binomtest(
                        wins, wins + losses, 0.5, alternative="greater"
                    ).pvalue
                    if wins + losses
                    else 1.0,
                    beats_per_stream_best=int(np.sum(a < g.min(axis=0) - 1e-8)),
                    ratio_of_means_gap_pct=100 * (a.mean() / lb.mean() - 1),
                    mean_instance_gap_pct=gaps.mean(),
                    median_instance_gap_pct=np.median(gaps),
                    p95_instance_gap_pct=np.percentile(gaps, 95),
                    max_instance_gap_pct=gaps.max(),
                    certified_gain_fraction_pct=100
                    * (mean.mean() - a.mean())
                    / (mean.mean() - lb.mean()),
                    champion_headroom_closed_pct=100
                    * (champion.mean() - a.mean())
                    / (champion.mean() - lb.mean()),
                    release_span_s=release.mean(),
                    policy_drain_s=(a - release).mean(),
                    mtgp_drain_s=(mean - release).mean(),
                    champion_drain_s=(champion - release).mean(),
                    lower_drain_s=(lb - release).mean(),
                    drain_gap_upper_pct=100
                    * ((a - release).mean() / (lb - release).mean() - 1),
                    probes_per_task=metrics("probes").sum() / metrics("tasks").sum(),
                    control_messages_per_task=(
                        2 * metrics("probes").sum() + metrics("notices").sum()
                    )
                    / metrics("tasks").sum(),
                )
            )
            for method in sorted({r["method"] for r in outcomes}):
                rows = [data[(*base, method, str(s))] for s in seeds]
                b = np.array([float(r["makespan"]) for r in rows])
                mechanisms.append(
                    dict(
                        split=label,
                        scale=scale,
                        devices=devices,
                        method=method,
                        makespan_s=b.mean(),
                        change_vs_slack_pct=100 * (b.mean() / a.mean() - 1),
                        wins_vs_slack=int(np.sum(b < a - 1e-8)),
                        ties=int(np.sum(np.abs(b - a) <= 1e-8)),
                        probes_per_task=sum(int(r["probes"]) for r in rows)
                        / sum(int(r["tasks"]) for r in rows),
                    )
                )
    # Holm-adjust the exact paired sign tests over all reported scenario/split cells.
    order = sorted(
        range(len(comparisons)), key=lambda i: comparisons[i]["champion_sign_p"]
    )
    last = 0.0
    for j, i in enumerate(order):
        last = max(last, (len(order) - j) * comparisons[i]["champion_sign_p"])
        comparisons[i]["champion_holm_p"] = min(1.0, last)
    write(root / "comparison.csv", comparisons)
    write(root / "mechanisms.csv", mechanisms)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    analyze(args.results, partial=args.partial)
