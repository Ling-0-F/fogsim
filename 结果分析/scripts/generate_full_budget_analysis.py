#!/usr/bin/env python3
"""Generate summary CSV and publication-grade comparison charts for full-budget MTGP analysis."""

import csv
import glob
import json
import math
import os
import statistics
import zipfile
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


ROOT = "/home/ai/git"
OUT_DIR = os.path.join(ROOT, "结果分析")
FIG_DIR = os.path.join(OUT_DIR, "figures")
DATA_DIR = os.path.join(OUT_DIR, "data")
os.makedirs(FIG_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

# Matplotlib global styling
plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.titlesize": 11.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 10,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "legend.frameon": True,
    "legend.facecolor": "white",
    "legend.framealpha": 0.9,
    "figure.dpi": 150,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
})

SCENARIOS = [("small", 1), ("small", 3), ("medium", 3), ("large", 3)]
SCENARIO_LABELS = {
    ("small", 1): "Small 1",
    ("small", 3): "Small 3",
    ("medium", 3): "Medium 3",
    ("large", 3): "Large 3",
}


def pearson(x, y):
    mx, my = statistics.mean(x), statistics.mean(y)
    num = sum((a - mx) * (b - my) for a, b in zip(x, y))
    den = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return num / den if den else 0.0


def rankdata(a):
    indexed = sorted(enumerate(a), key=lambda t: t[1])
    ranks = [0.0] * len(a)
    i = 0
    while i < len(a):
        j = i
        while j + 1 < len(a) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def spearman(x, y):
    return pearson(rankdata(x), rankdata(y))


def wilcoxon_two_sided(x, y):
    diffs = [a - b for a, b in zip(x, y) if a != b]
    n = len(diffs)
    if n == 0:
        return 0.0, 1.0
    ranks = rankdata([abs(d) for d in diffs])
    w_plus = sum(r for r, d in zip(ranks, diffs) if d > 0)
    w_minus = sum(r for r, d in zip(ranks, diffs) if d < 0)
    w = min(w_plus, w_minus)
    mean_w = n * (n + 1) / 4.0
    sd_w = math.sqrt(n * (n + 1) * (2 * n + 1) / 24.0)
    z = (w - mean_w) / sd_w
    p = math.erfc(abs(z) / math.sqrt(2.0))
    return w, p


def extract_val_score(jd):
    val = jd.get("validation")
    sel = jd.get("selected", {})
    target_pair = [sel.get("sequencing"), sel.get("routing")]
    if isinstance(val, list) and val:
        for item in val:
            if item.get("pair") == target_pair and "makespans" in item:
                return statistics.mean(item["makespans"])
        return min(statistics.mean(item["makespans"]) for item in val if "makespans" in item)
    return None


def load_csv_trials(paths):
    res = []
    for p in sorted(paths):
        with open(p, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        trial = int(rows[0]["trial"])
        seed_scores = {int(r["seed"]): float(r["makespan"]) for r in rows}
        jp = p[:-4] + ".json"
        val_score = None
        if os.path.exists(jp):
            with open(jp, encoding="utf-8") as jf:
                val_score = extract_val_score(json.load(jf))
        res.append({
            "trial": trial,
            "seed_scores": seed_scores,
            "test_mean": statistics.mean(seed_scores.values()),
            "val_score": val_score,
        })
    res.sort(key=lambda x: x["trial"])
    return res


def load_small1_from_zip(zip_path):
    res = []
    with zipfile.ZipFile(zip_path) as zf:
        main_csvs = sorted(n for n in zf.namelist() if n.startswith("search/trials/") and n.endswith(".csv"))
        for n in main_csvs:
            with zf.open(n) as f:
                rows = list(csv.DictReader(line.decode("utf-8") for line in f))
            trial = int(rows[0]["trial"])
            seed_scores = {int(r["seed"]): float(r["makespan"]) for r in rows}
            jn = n[:-4] + ".json"
            val_score = None
            if jn in zf.namelist():
                with zf.open(jn) as jf:
                    val_score = extract_val_score(json.load(jf))
            res.append({
                "trial": trial,
                "seed_scores": seed_scores,
                "test_mean": statistics.mean(seed_scores.values()),
                "val_score": val_score,
            })
    res.sort(key=lambda x: x["trial"])
    return res


def load_all_data():
    paper = {}
    with open(os.path.join(ROOT, "reproduction/paper_table_vii.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            key = (row["scale"], int(row["devices"]))
            paper[key] = {k: float(v) for k, v in row.items() if k not in ("scale", "devices")}

    baselines = defaultdict(lambda: defaultdict(dict))
    with open(os.path.join(ROOT, "reproduction/results/baselines.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            key = (row["scale"], int(row["devices"]))
            baselines[key][row["method"]][int(row["seed"])] = float(row["makespan"])

    pilot = defaultdict(list)
    for p in sorted(glob.glob(os.path.join(ROOT, "reproduction/results/pilot/*.csv"))):
        with open(p, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
            key = (rows[0]["scale"], int(rows[0]["devices"]))
            pilot[key].append(statistics.mean(float(r["makespan"]) for r in rows))

    long_run = defaultdict(list)
    for p in sorted(glob.glob(os.path.join(ROOT, "reproduction/results/long/*.csv"))):
        with open(p, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
            key = (rows[0]["scale"], int(rows[0]["devices"]))
            long_run[key].append(statistics.mean(float(r["makespan"]) for r in rows))

    full = {
        ("small", 1): load_small1_from_zip(os.path.join(ROOT, "reproduction/gpu/benchmark/rtx-3080-ti/raw-results.zip")),
        ("small", 3): load_csv_trials(glob.glob(os.path.join(ROOT, "GPU测试/fogsim-gpu-evidence-20261127-134932/runs/small3-paper-gpu-20261127-132833/small-3-trial-*.csv"))),
        ("medium", 3): load_csv_trials(glob.glob(os.path.join(ROOT, "GPU测试/fogsim-gpu-evidence-20261127-134932/runs/medium3-paper-gpu-20261127-133223/medium-3-trial-*.csv"))),
        ("large", 3): load_csv_trials(glob.glob(os.path.join(ROOT, "GPU测试/fogsim-gpu-evidence-20261127-134932/runs/large3-paper-gpu-20261127-145152/large-3-trial-*.csv"))),
    }
    cpu_medium3 = load_csv_trials(glob.glob(os.path.join(ROOT, "result_cputext/medium3-paper-128570140/medium3-paper-128570140/trial-*/medium-3-trial-*.csv")))
    return paper, baselines, pilot, long_run, full, cpu_medium3


def export_summary_csv(paper, baselines, pilot, long_run, full):
    out_csv = os.path.join(DATA_DIR, "full_budget_summary.csv")
    fields = [
        "scenario", "scale", "devices", "trials",
        "mtgp_mean", "mtgp_sd", "mtgp_cv_pct", "mtgp_median", "mtgp_q25", "mtgp_q75", "mtgp_min", "mtgp_max",
        "paper_mtgp_mean", "paper_mtgp_sd", "diff_vs_paper_pct", "welch_t",
        "best_baseline_name", "best_baseline_mean", "reduction_vs_best_baseline_pct",
        "fcfs_mean", "reduction_vs_fcfs_pct", "heft_mean", "sdls_mean",
        "pilot_mean", "pilot_sd", "long_mean", "long_sd",
        "val_test_pearson_r", "val_test_spearman_rho",
        "wilcoxon_w_vs_best_baseline", "wilcoxon_p_vs_best_baseline",
    ]
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for key in SCENARIOS:
            trials = full[key]
            means = [t["test_mean"] for t in trials]
            vals = [t["val_score"] for t in trials]
            m, sd = statistics.mean(means), statistics.stdev(means)
            med = statistics.median(means)
            q = statistics.quantiles(means, n=4)
            pm, psd = paper[key]["MTGP"], paper[key]["mtgp_sd"]
            se = math.sqrt((sd ** 2) / len(means) + (psd ** 2) / 30.0)
            b_means = {meth: statistics.mean(seeds.values()) for meth, seeds in baselines[key].items()}
            best_b_name, best_b_val = min(b_means.items(), key=lambda x: x[1])
            seeds = sorted(trials[0]["seed_scores"].keys())
            mtgp_per_seed = [statistics.mean(t["seed_scores"][s] for t in trials) for s in seeds]
            best_b_per_seed = [baselines[key][best_b_name][s] for s in seeds]
            w_stat, w_p = wilcoxon_two_sided(mtgp_per_seed, best_b_per_seed)
            writer.writerow({
                "scenario": SCENARIO_LABELS[key],
                "scale": key[0],
                "devices": key[1],
                "trials": len(trials),
                "mtgp_mean": f"{m:.4f}",
                "mtgp_sd": f"{sd:.4f}",
                "mtgp_cv_pct": f"{sd / m * 100:.4f}",
                "mtgp_median": f"{med:.4f}",
                "mtgp_q25": f"{q[0]:.4f}",
                "mtgp_q75": f"{q[2]:.4f}",
                "mtgp_min": f"{min(means):.4f}",
                "mtgp_max": f"{max(means):.4f}",
                "paper_mtgp_mean": f"{pm:.2f}",
                "paper_mtgp_sd": f"{psd:.2f}",
                "diff_vs_paper_pct": f"{(m - pm) / pm * 100:.4f}",
                "welch_t": f"{(m - pm) / se:.4f}",
                "best_baseline_name": best_b_name,
                "best_baseline_mean": f"{best_b_val:.4f}",
                "reduction_vs_best_baseline_pct": f"{(best_b_val - m) / best_b_val * 100:.4f}",
                "fcfs_mean": f"{b_means['FCFS']:.4f}",
                "reduction_vs_fcfs_pct": f"{(b_means['FCFS'] - m) / b_means['FCFS'] * 100:.4f}",
                "heft_mean": f"{b_means['HEFT']:.4f}",
                "sdls_mean": f"{b_means['SDLS']:.4f}",
                "pilot_mean": f"{statistics.mean(pilot[key]):.4f}",
                "pilot_sd": f"{statistics.stdev(pilot[key]):.4f}",
                "long_mean": f"{statistics.mean(long_run[key]):.4f}" if key in long_run else "",
                "long_sd": f"{statistics.stdev(long_run[key]):.4f}" if key in long_run else "",
                "val_test_pearson_r": f"{pearson(vals, means):.4f}",
                "val_test_spearman_rho": f"{spearman(vals, means):.4f}",
                "wilcoxon_w_vs_best_baseline": f"{w_stat:.1f}",
                "wilcoxon_p_vs_best_baseline": f"{w_p:.6e}",
            })
    print("Saved:", out_csv)


def plot_01_mtgp_vs_baselines_and_paper(paper, baselines, full):
    fig, ax = plt.subplots(figsize=(11.5, 5.4))
    x = np.arange(len(SCENARIOS))
    width = 0.13

    series = [
        ("Paper MTGP (Table VII)", [paper[k]["MTGP"] for k in SCENARIOS], [paper[k]["mtgp_sd"] for k in SCENARIOS], "#1b9e77"),
        ("Our MTGP (1000x51, n=30)", [statistics.mean(t["test_mean"] for t in full[k]) for k in SCENARIOS],
         [statistics.stdev(t["test_mean"] for t in full[k]) for k in SCENARIOS], "#2166ac"),
        ("HEFT", [statistics.mean(baselines[k]["HEFT"].values()) for k in SCENARIOS], None, "#f4a582"),
        ("SDLS", [statistics.mean(baselines[k]["SDLS"].values()) for k in SCENARIOS], None, "#d6604d"),
        ("FCFS", [statistics.mean(baselines[k]["FCFS"].values()) for k in SCENARIOS], None, "#b2182b"),
        ("MaxMin", [statistics.mean(baselines[k]["MaxMin"].values()) for k in SCENARIOS], None, "#878787"),
    ]

    offsets = (np.arange(len(series)) - (len(series) - 1) / 2.0) * width
    for (label, vals, errs, color), off in zip(series, offsets):
        bars = ax.bar(
            x + off, vals, width=width * 0.92, label=label, color=color,
            yerr=errs, capsize=3 if errs else 0, error_kw={"elinewidth": 1.1, "ecolor": "#222222"}
        )
        if label.startswith("Our MTGP"):
            for i, (bar, v) in enumerate(zip(bars, vals)):
                best_b = min(statistics.mean(baselines[SCENARIOS[i]][m].values()) for m in ["HEFT", "SDLS", "FCFS", "MaxMin", "MinMin"])
                red = (best_b - v) / best_b * 100
                ax.text(
                    bar.get_x() + bar.get_width() / 2.0, v + (errs[i] if errs else 0) + 220,
                    f"-{red:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#2166ac"
                )

    ax.set_xticks(x)
    ax.set_xticklabels([SCENARIO_LABELS[k] for k in SCENARIOS], fontsize=10.5, fontweight="bold")
    ax.set_ylabel("Mean Makespan (simulated seconds, lower is better)")
    ax.set_title("Full-Budget MTGP vs Paper Table VII & Handcrafted Baselines (30 Held-out Test Seeds)")
    ax.set_ylim(0, 16000)
    ax.legend(ncol=3, loc="upper left", fontsize=9)
    ax.text(
        0.99, 0.96,
        "Note: Blue labels show Our MTGP reduction vs best handcrafted baseline.\nBWAWA & CEAS (18.9k-99.8k s) omitted for y-axis clarity.",
        transform=ax.transAxes, ha="right", va="top", fontsize=8.5, color="#444444",
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#f7f7f7", edgecolor="#cccccc")
    )

    out_path = os.path.join(FIG_DIR, "01_mtgp_vs_baselines_and_paper.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def plot_02_30trials_distribution(paper, baselines, full):
    fig, axes = plt.subplots(2, 2, figsize=(11.0, 7.6))
    rng = np.random.default_rng(42)

    for ax, key in zip(axes.flat, SCENARIOS):
        means = [t["test_mean"] for t in full[key]]
        pm, psd = paper[key]["MTGP"], paper[key]["mtgp_sd"]
        m, sd = statistics.mean(means), statistics.stdev(means)
        b_means = {meth: statistics.mean(seeds.values()) for meth, seeds in baselines[key].items()}
        best_b_name, best_b_val = min(b_means.items(), key=lambda x: x[1])

        # Paper mean ± SD band
        ax.axhspan(pm - psd, pm + psd, color="#1b9e77", alpha=0.16, label=f"Paper MTGP ± SD ({pm:.1f} ± {psd:.1f})")
        ax.axhline(pm, color="#1b9e77", linestyle="--", linewidth=1.6)

        # Boxplot + jittered points
        ax.boxplot(
            [means], positions=[1.0], widths=0.32, patch_artist=True, showfliers=False,
            boxprops=dict(facecolor="#92c5de", edgecolor="#2166ac", linewidth=1.4),
            medianprops=dict(color="#053061", linewidth=2.0),
            whiskerprops=dict(color="#2166ac", linewidth=1.2),
            capprops=dict(color="#2166ac", linewidth=1.2),
        )
        jitter = rng.uniform(-0.09, 0.09, size=len(means))
        ax.scatter(1.0 + jitter, means, color="#2166ac", alpha=0.75, s=26, zorder=3, label=f"Our 30 Trials ({m:.1f} ± {sd:.1f})")

        # Annotate Best Baseline in corner box (since it's far above the y-range)
        diff_pct = (m - pm) / pm * 100
        ax.set_title(f"{SCENARIO_LABELS[key]}  (Ours vs Paper: {diff_pct:+.2f}%)")
        ax.set_xticks([1.0])
        ax.set_xticklabels(["Our Full-Budget MTGP\n(30 Independent Trials)"])
        ax.set_xlim(0.55, 1.45)
        ax.set_ylabel("30-Seed Mean Makespan (s)")

        y_lo = min(min(means), pm - psd) * 0.96
        y_hi = max(max(means), pm + psd) * 1.07
        ax.set_ylim(y_lo, y_hi)

        ax.legend(loc="upper left", fontsize=8.3)
        ax.text(
            0.97, 0.05,
            f"Best Baseline ({best_b_name}): {best_b_val:.1f} s\n(All 30/30 trials beat {best_b_name} by >{(best_b_val - max(means))/best_b_val*100:.0f}%)",
            transform=ax.transAxes, ha="right", va="bottom", fontsize=8.2, color="#7f0000",
            bbox=dict(boxstyle="round,pad=0.3", facecolor="#fff5f0", edgecolor="#fcbba1")
        )

    fig.suptitle("30-Trial Held-out Test Makespan Distribution vs Paper Table VII (Mean ± SD)", fontsize=13, fontweight="bold", y=1.01)
    fig.tight_layout()
    out_path = os.path.join(FIG_DIR, "02_mtgp_30trials_distribution_vs_paper.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def plot_03_budget_scaling(baselines, pilot, long_run, full):
    fig, ax = plt.subplots(figsize=(10.5, 5.2))
    x = np.arange(len(SCENARIOS))
    width = 0.24

    pilot_m = [statistics.mean(pilot[k]) for k in SCENARIOS]
    pilot_sd = [statistics.stdev(pilot[k]) for k in SCENARIOS]
    full_m = [statistics.mean(t["test_mean"] for t in full[k]) for k in SCENARIOS]
    full_sd = [statistics.stdev(t["test_mean"] for t in full[k]) for k in SCENARIOS]
    best_b = [min(statistics.mean(seeds.values()) for seeds in baselines[k].values()) for k in SCENARIOS]

    b1 = ax.bar(x - width, pilot_m, width=width * 0.92, yerr=pilot_sd, capsize=4, color="#fdae61", edgecolor="#d95f02",
                label="Pilot MTGP (8 pop x 3 gen, n=3)", error_kw={"elinewidth": 1.2, "ecolor": "#7f2704"})
    b2 = ax.bar(x, best_b, width=width * 0.92, color="#bdbdbd", edgecolor="#636363",
                label="Best Handcrafted Baseline (HEFT / SDLS)")
    b3 = ax.bar(x + width, full_m, width=width * 0.92, yerr=full_sd, capsize=4, color="#2166ac", edgecolor="#053061",
                label="Full Paper MTGP (1000 pop x 51 gen, n=30)", error_kw={"elinewidth": 1.2, "ecolor": "#053061"})

    # Also plot Small 1 Long (32x51) as a diamond marker on Small 1
    long_m = statistics.mean(long_run[("small", 1)])
    long_sd = statistics.stdev(long_run[("small", 1)])
    ax.errorbar(
        [0 + width], [long_m], yerr=[long_sd], fmt="D", color="#7570b3", markersize=7, capsize=4, zorder=5,
        label=f"Long MTGP Small 1 (32x51, n=3: {long_m:.0f} ± {long_sd:.0f} s)"
    )

    for i, (pm, fm) in enumerate(zip(pilot_m, full_m)):
        drop = (pm - fm) / pm * 100
        if i == 0:
            ax.text(x[i] + width, fm * 0.48, f"{fm:.0f}s\n(-{drop:.0f}%)",
                    ha="center", va="center", fontsize=8.5, fontweight="bold", color="white")
        else:
            ax.text(x[i] + width, fm + full_sd[i] + 220, f"{fm:.0f}s\n(-{drop:.0f}%)",
                    ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#053061")
        ax.text(x[i] - width, pm + pilot_sd[i] + 220, f"{pm:.0f}s",
                ha="center", va="bottom", fontsize=8.2, color="#7f2704")

    ax.set_xticks(x)
    ax.set_xticklabels([SCENARIO_LABELS[k] for k in SCENARIOS], fontsize=10.5, fontweight="bold")
    ax.set_ylabel("Mean Makespan ± SD (simulated seconds)")
    ax.set_title("Effect of Evolution Budget on MTGP Performance and Stability")
    ax.set_ylim(0, 13200)
    ax.legend(loc="upper left", fontsize=8.8)

    out_path = os.path.join(FIG_DIR, "03_budget_scaling_effect.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def plot_04_validation_vs_test(full):
    fig, axes = plt.subplots(2, 2, figsize=(10.5, 8.2))
    for ax, key in zip(axes.flat, SCENARIOS):
        trials = full[key]
        vals = np.array([t["val_score"] for t in trials])
        tests = np.array([t["test_mean"] for t in trials])
        r = pearson(vals.tolist(), tests.tolist())
        rho = spearman(vals.tolist(), tests.tolist())

        best_val_idx = int(np.argmin(vals))
        best_test_idx = int(np.argmin(tests))

        ax.scatter(vals, tests, color="#2166ac", alpha=0.75, s=42, label="30 Independent Trials")

        # Regression line
        slope, intercept = np.polyfit(vals, tests, 1)
        xs = np.linspace(vals.min(), vals.max(), 100)
        ax.plot(xs, slope * xs + intercept, color="#d6604d", linestyle="--", linewidth=1.6,
                label=f"Linear fit (r={r:.3f}, rho={rho:.3f})")

        # Highlight val-best and test-best
        ax.scatter([vals[best_val_idx]], [tests[best_val_idx]], color="#1b9e77", s=110, marker="*", zorder=5,
                   label=f"Val-best: #{trials[best_val_idx]['trial']} (test={tests[best_val_idx]:.1f})")
        if best_test_idx != best_val_idx:
            ax.scatter([vals[best_test_idx]], [tests[best_test_idx]], color="#e7298a", s=85, marker="D", zorder=5,
                       label=f"Test-best: #{trials[best_test_idx]['trial']} (test={tests[best_test_idx]:.1f})")

        ax.set_title(f"{SCENARIO_LABELS[key]}  (Pearson r={r:.3f}, Spearman rho={rho:.3f})")
        ax.set_xlabel("Validation Mean (3 seeds: 80000-80002, s)")
        ax.set_ylabel("Held-out Test Mean (30 seeds: 90000-90029, s)")
        ax.legend(loc="upper left", fontsize=8.2)

    fig.suptitle("Validation-to-Test Generalization Across 30 Full-Budget MTGP Trials", fontsize=13, fontweight="bold", y=1.01)
    fig.tight_layout()
    out_path = os.path.join(FIG_DIR, "04_validation_vs_test_correlation.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def main():
    paper, baselines, pilot, long_run, full, _ = load_all_data()
    export_summary_csv(paper, baselines, pilot, long_run, full)
    plot_01_mtgp_vs_baselines_and_paper(paper, baselines, full)
    plot_02_30trials_distribution(paper, baselines, full)
    plot_03_budget_scaling(baselines, pilot, long_run, full)
    plot_04_validation_vs_test(full)


if __name__ == "__main__":
    main()
