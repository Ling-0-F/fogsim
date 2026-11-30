#!/usr/bin/env python3
"""Generate CSV summaries and publication-grade charts for evolution convergence & rule feature analysis."""

import csv
import glob
import json
import math
import os
import statistics
import zipfile
from collections import Counter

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
SCENARIO_COLORS = {
    ("small", 1): "#1b9e77",
    ("small", 3): "#2166ac",
    ("medium", 3): "#d95f02",
    ("large", 3): "#7570b3",
}
TERMINALS_ORDERED = ["PT", "DT", "UT", "WIQ", "NIQ", "NTR", "TTIQ", "MRT", "TIS", "TWT"]
FUNCS_ORDERED = ["Max", "+", "-", "/", "*", "Min"]


def parse_sexpr(s):
    tokens = s.replace("(", " ( ").replace(")", " ) ").split()
    pos = 0

    def parse():
        nonlocal pos
        tok = tokens[pos]
        pos += 1
        if tok == "(":
            lst = []
            while tokens[pos] != ")":
                lst.append(parse())
            pos += 1
            return lst
        return tok

    return parse()


def tree_stats(expr):
    node = parse_sexpr(expr)
    funcs = Counter()
    terms = Counter()

    def walk(n):
        if isinstance(n, list):
            funcs[n[0]] += 1
            c_sizes, c_depths = [], []
            for ch in n[1:]:
                sz, dp = walk(ch)
                c_sizes.append(sz)
                c_depths.append(dp)
            return 1 + sum(c_sizes), 1 + max(c_depths)
        else:
            terms[n] += 1
            return 1, 1

    size, depth = walk(node)
    return size, depth, funcs, terms


def pearson(x, y):
    mx, my = statistics.mean(x), statistics.mean(y)
    num = sum((a - mx) * (b - my) for a, b in zip(x, y))
    den = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return num / den if den else 0.0


def load_trials(key):
    trials = []
    if key == ("small", 1):
        with zipfile.ZipFile(os.path.join(ROOT, "reproduction/gpu/benchmark/rtx-3080-ti/raw-results.zip")) as zf:
            csvs = sorted(n for n in zf.namelist() if n.startswith("search/trials/") and n.endswith(".csv"))
            for cn in csvs:
                with zf.open(cn) as f:
                    rows = list(csv.DictReader(line.decode("utf-8") for line in f))
                test_mean = statistics.mean(float(r["makespan"]) for r in rows)
                with zf.open(cn[:-4] + ".json") as jf:
                    jd = json.load(jf)
                trials.append((jd, test_mean))
    else:
        folder_map = {
            ("small", 3): "GPU测试/fogsim-gpu-evidence-20261127-134932/runs/small3-paper-gpu-20261127-132833/small-3-trial-*.csv",
            ("medium", 3): "GPU测试/fogsim-gpu-evidence-20261127-134932/runs/medium3-paper-gpu-20261127-133223/medium-3-trial-*.csv",
            ("large", 3): "GPU测试/fogsim-gpu-evidence-20261127-134932/runs/large3-paper-gpu-20261127-145152/large-3-trial-*.csv",
        }
        for cp in sorted(glob.glob(os.path.join(ROOT, folder_map[key]))):
            with open(cp, encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            test_mean = statistics.mean(float(r["makespan"]) for r in rows)
            with open(cp[:-4] + ".json", encoding="utf-8") as jf:
                jd = json.load(jf)
            trials.append((jd, test_mean))
    trials.sort(key=lambda x: x[0]["trial"])
    return trials


def collect_all():
    all_data = {}
    for key in SCENARIOS:
        trials = load_trials(key)
        val_by_gen = [[] for _ in range(51)]
        bsf_by_gen = [[] for _ in range(51)]
        uniq_by_gen = [[] for _ in range(51)]
        seq_sz_by_gen = [[] for _ in range(51)]
        rout_sz_by_gen = [[] for _ in range(51)]
        sel_gens = []
        seq_terms, rout_terms = Counter(), Counter()
        seq_pres, rout_pres = Counter(), Counter()
        seq_funcs, rout_funcs = Counter(), Counter()
        selected_records = []

        for jd, test_mean in trials:
            val_map = {tuple(item["pair"]): statistics.mean(item["makespans"]) for item in jd["validation"]}
            sel_pair = (jd["selected"]["sequencing"], jd["selected"]["routing"])
            bsf = float("inf")
            sel_g = None
            for h in jd["history"]:
                g = h["generation"]
                p = tuple(h["best"])
                v = val_map[p]
                val_by_gen[g].append(v)
                if v < bsf:
                    bsf = v
                bsf_by_gen[g].append(bsf)
                uniq_by_gen[g].append(h["unique"])
                ssz, _, _, _ = tree_stats(p[0])
                rsz, _, _, _ = tree_stats(p[1])
                seq_sz_by_gen[g].append(ssz)
                rout_sz_by_gen[g].append(rsz)
                if p == sel_pair and sel_g is None:
                    sel_g = g
            sel_gens.append(sel_g)
            ssz, sdp, sf, st = tree_stats(sel_pair[0])
            rsz, rdp, rf, rt = tree_stats(sel_pair[1])
            seq_terms.update(st)
            rout_terms.update(rt)
            for t in st:
                seq_pres[t] += 1
            for t in rt:
                rout_pres[t] += 1
            seq_funcs.update(sf)
            rout_funcs.update(rf)
            selected_records.append({
                "trial": jd["trial"],
                "test_mean": test_mean,
                "val_mean": val_map[sel_pair],
                "sel_g": sel_g,
                "ssz": ssz,
                "sdp": sdp,
                "rsz": rsz,
                "rdp": rdp,
            })

        all_data[key] = {
            "val_by_gen": val_by_gen,
            "bsf_by_gen": bsf_by_gen,
            "uniq_by_gen": uniq_by_gen,
            "seq_sz_by_gen": seq_sz_by_gen,
            "rout_sz_by_gen": rout_sz_by_gen,
            "sel_gens": sel_gens,
            "seq_terms": seq_terms,
            "rout_terms": rout_terms,
            "seq_pres": seq_pres,
            "rout_pres": rout_pres,
            "seq_funcs": seq_funcs,
            "rout_funcs": rout_funcs,
            "selected_records": selected_records,
        }
    return all_data


def export_csvs(all_data):
    conv_csv = os.path.join(DATA_DIR, "evolution_convergence_by_gen.csv")
    with open(conv_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "scenario", "generation",
            "bsf_val_mean", "bsf_val_sd", "gen_best_val_mean", "gen_best_val_sd",
            "unique_mean", "seq_size_mean", "rout_size_mean",
        ])
        for key in SCENARIOS:
            d = all_data[key]
            for g in range(51):
                w.writerow([
                    SCENARIO_LABELS[key], g,
                    f"{statistics.mean(d['bsf_by_gen'][g]):.4f}",
                    f"{statistics.stdev(d['bsf_by_gen'][g]):.4f}",
                    f"{statistics.mean(d['val_by_gen'][g]):.4f}",
                    f"{statistics.stdev(d['val_by_gen'][g]):.4f}",
                    f"{statistics.mean(d['uniq_by_gen'][g]):.2f}",
                    f"{statistics.mean(d['seq_sz_by_gen'][g]):.2f}",
                    f"{statistics.mean(d['rout_sz_by_gen'][g]):.2f}",
                ])
    print("Saved:", conv_csv)

    feat_csv = os.path.join(DATA_DIR, "rule_feature_summary.csv")
    with open(feat_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["scenario", "tree_role", "item_type", "name", "count", "share_pct", "presence_out_of_30"])
        for key in SCENARIOS:
            d = all_data[key]
            for role, t_cnt, t_pres, f_cnt in [
                ("sequencing", d["seq_terms"], d["seq_pres"], d["seq_funcs"]),
                ("routing", d["rout_terms"], d["rout_pres"], d["rout_funcs"]),
            ]:
                tot_t = sum(t_cnt.values())
                for t in TERMINALS_ORDERED:
                    w.writerow([SCENARIO_LABELS[key], role, "terminal", t, t_cnt[t], f"{t_cnt[t]/tot_t*100:.2f}", t_pres[t]])
                tot_f = sum(f_cnt.values())
                for fn in FUNCS_ORDERED:
                    w.writerow([SCENARIO_LABELS[key], role, "function", fn, f_cnt[fn], f"{f_cnt[fn]/tot_f*100:.2f}", ""])
    print("Saved:", feat_csv)


def plot_05_convergence_curves(all_data):
    fig, axes = plt.subplots(2, 2, figsize=(11.5, 7.8))
    gens = np.arange(51)

    for ax, key in zip(axes.flat, SCENARIOS):
        d = all_data[key]
        bsf_m = np.array([statistics.mean(d["bsf_by_gen"][g]) for g in gens])
        bsf_med = np.array([statistics.median(d["bsf_by_gen"][g]) for g in gens])
        bsf_q25 = np.array([np.percentile(d["bsf_by_gen"][g], 25) for g in gens])
        bsf_q75 = np.array([np.percentile(d["bsf_by_gen"][g], 75) for g in gens])
        cur_med = np.array([statistics.median(d["val_by_gen"][g]) for g in gens])
        cur_m = np.array([statistics.mean(d["val_by_gen"][g]) for g in gens])

        gain_10 = (bsf_m[0] - bsf_m[10]) / (bsf_m[0] - bsf_m[50]) * 100
        med_g = statistics.median(d["sel_gens"])

        ax.fill_between(gens, bsf_q25, bsf_q75, color="#2166ac", alpha=0.18, label="Best-so-far IQR (25%–75%)")
        ax.plot(gens, bsf_med, color="#2166ac", linewidth=2.2, label="Best-so-far Validation Median")
        ax.plot(gens, cur_med, color="#d95f02", linestyle="--", linewidth=1.5, alpha=0.88, label="Current-Gen Best Median")
        ax.axvline(med_g, color="#1b9e77", linestyle=":", linewidth=1.7, label=f"Median Selected Gen ({med_g:.1f})")

        ax.set_title(f"{SCENARIO_LABELS[key]}  (Mean Gen 0→50: {bsf_m[0]:.0f} → {bsf_m[50]:.0f} s)")
        ax.set_xlabel("Generation (0–50)")
        ax.set_ylabel("3-Seed Validation Makespan (s)")
        ax.set_xlim(0, 50)
        y_lo = bsf_q25.min() * 0.96
        y_hi = max(bsf_q75[0], cur_med[0]) * 1.06
        ax.set_ylim(y_lo, y_hi)
        ax.legend(loc="upper right", fontsize=8.2)
        ax.text(
            0.03, 0.06,
            f"Gen 10 achieves {gain_10:.1f}% of mean gain\nGen 50 mean gap (Cur vs BSF): +{cur_m[50]-bsf_m[50]:.0f} s",
            transform=ax.transAxes, ha="left", va="bottom", fontsize=8.3, color="#222222",
            bbox=dict(boxstyle="round,pad=0.3", facecolor="#f7f7f7", edgecolor="#cccccc")
        )

    fig.suptitle("51-Generation Evolution Convergence on Fixed 3-Seed Validation Set (30 Trials)", fontsize=13, fontweight="bold", y=1.01)
    fig.tight_layout()
    out_path = os.path.join(FIG_DIR, "05_evolution_convergence_curves.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def plot_06_diversity_and_tree_growth(all_data):
    fig, axes = plt.subplots(1, 3, figsize=(14.5, 4.6))
    gens = np.arange(51)
    rng = np.random.default_rng(7)

    # Panel A: Selected generation distribution
    ax = axes[0]
    data_gens = [all_data[k]["sel_gens"] for k in SCENARIOS]
    ax.boxplot(
        data_gens, positions=np.arange(len(SCENARIOS)), widths=0.45, patch_artist=True, showfliers=False,
        boxprops=dict(facecolor="#92c5de", edgecolor="#2166ac", linewidth=1.3),
        medianprops=dict(color="#053061", linewidth=2.0),
    )
    for i, k in enumerate(SCENARIOS):
        vals = all_data[k]["sel_gens"]
        ax.scatter(i + rng.uniform(-0.12, 0.12, len(vals)), vals, color=SCENARIO_COLORS[k], s=22, alpha=0.75, zorder=3)
    ax.axhspan(36, 50, color="#1b9e77", alpha=0.10, label="Late stage (Gen 36–50)")
    ax.set_xticks(np.arange(len(SCENARIOS)))
    ax.set_xticklabels([SCENARIO_LABELS[k] for k in SCENARIOS], fontsize=9.5, fontweight="bold")
    ax.set_ylabel("Selected Generation (0–50)")
    ax.set_ylim(8, 53)
    ax.set_title("(a) Generation of Final Selected Rule")
    ax.legend(loc="lower left", fontsize=8.5)

    # Panel B: Population uniqueness
    ax = axes[1]
    for k in SCENARIOS:
        u_m = [statistics.mean(all_data[k]["uniq_by_gen"][g]) for g in gens]
        ax.plot(gens, u_m, linewidth=2.0, color=SCENARIO_COLORS[k], label=SCENARIO_LABELS[k])
    ax.set_xlim(0, 50)
    ax.set_ylim(880, 1010)
    ax.set_xlabel("Generation (0–50)")
    ax.set_ylabel("Unique Individuals (out of 1,000)")
    ax.set_title("(b) Population Diversity Retention")
    ax.legend(loc="lower left", fontsize=8.5)

    # Panel C: Tree size growth (Sequencing vs Routing)
    ax = axes[2]
    for k in SCENARIOS:
        r_m = [statistics.mean(all_data[k]["rout_sz_by_gen"][g]) for g in gens]
        s_m = [statistics.mean(all_data[k]["seq_sz_by_gen"][g]) for g in gens]
        ax.plot(gens, r_m, linewidth=2.0, color=SCENARIO_COLORS[k], label=f"{SCENARIO_LABELS[k]} (Rout)")
        ax.plot(gens, s_m, linewidth=1.5, linestyle="--", color=SCENARIO_COLORS[k], alpha=0.8)
    ax.plot([], [], color="#333333", linewidth=2.0, label="Solid: Routing Tree")
    ax.plot([], [], color="#333333", linewidth=1.5, linestyle="--", label="Dashed: Sequencing Tree")
    ax.set_xlim(0, 50)
    ax.set_ylim(10, 68)
    ax.set_xlabel("Generation (0–50)")
    ax.set_ylabel("Mean Tree Size (nodes)")
    ax.set_title("(c) Tree Size Evolution (Rout vs Seq)")
    ax.legend(loc="upper left", fontsize=7.8, ncol=2)

    fig.tight_layout()
    out_path = os.path.join(FIG_DIR, "06_diversity_and_tree_growth.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def plot_07_terminal_heatmap(all_data):
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 5.2), sharey=True)
    scen_names = [SCENARIO_LABELS[k] for k in SCENARIOS]

    for ax, role, title in [
        (axes[0], "seq_terms", "Sequencing Tree Terminal Share (%)"),
        (axes[1], "rout_terms", "Routing Tree Terminal Share (%)"),
    ]:
        mat = np.zeros((len(TERMINALS_ORDERED), len(SCENARIOS)))
        for j, k in enumerate(SCENARIOS):
            cnt = all_data[k][role]
            tot = sum(cnt.values())
            for i, t in enumerate(TERMINALS_ORDERED):
                mat[i, j] = cnt[t] / tot * 100.0

        im = ax.imshow(mat, cmap="YlGnBu", aspect="auto", vmin=0, vmax=24)
        ax.set_xticks(np.arange(len(SCENARIOS)))
        ax.set_xticklabels(scen_names, fontsize=10, fontweight="bold")
        ax.set_yticks(np.arange(len(TERMINALS_ORDERED)))
        ax.set_yticklabels(TERMINALS_ORDERED, fontsize=10, fontweight="bold")
        ax.set_title(title)
        ax.grid(False)
        for i in range(len(TERMINALS_ORDERED)):
            for j in range(len(SCENARIOS)):
                val = mat[i, j]
                color = "white" if val >= 14.5 else "#111111"
                ax.text(j, i, f"{val:.1f}%", ha="center", va="center", color=color, fontsize=9.2, fontweight="bold" if val >= 12 else "normal")

    cbar = fig.colorbar(im, ax=axes.ravel().tolist(), shrink=0.88, pad=0.02)
    cbar.set_label("Share of Terminal Leaves (%)", fontsize=10)
    fig.suptitle("Terminal Feature Specialization: Sequencing vs Routing Trees (120 Frozen Rules)", fontsize=13, fontweight="bold", y=1.02)
    out_path = os.path.join(FIG_DIR, "07_terminal_usage_heatmap.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def plot_08_functions_and_size_perf(all_data):
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.8))

    # Panel A: Operator share across all 120 trials (Seq vs Rout)
    ax = axes[0]
    seq_f = Counter()
    rout_f = Counter()
    for k in SCENARIOS:
        seq_f.update(all_data[k]["seq_funcs"])
        rout_f.update(all_data[k]["rout_funcs"])
    tot_s = sum(seq_f.values())
    tot_r = sum(rout_f.values())
    s_pct = [seq_f[fn] / tot_s * 100 for fn in FUNCS_ORDERED]
    r_pct = [rout_f[fn] / tot_r * 100 for fn in FUNCS_ORDERED]

    x = np.arange(len(FUNCS_ORDERED))
    w = 0.36
    b1 = ax.bar(x - w / 2, s_pct, width=w, color="#6baed6", edgecolor="#2166ac", label="Sequencing Trees (120 rules)")
    b2 = ax.bar(x + w / 2, r_pct, width=w, color="#fdae6b", edgecolor="#d95f02", label="Routing Trees (120 rules)")
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.5, f"{h:.1f}%", ha="center", va="bottom", fontsize=8.3)
    ax.set_xticks(x)
    ax.set_xticklabels(FUNCS_ORDERED, fontsize=10.5, fontweight="bold")
    ax.set_ylabel("Share of Internal Function Nodes (%)")
    ax.set_ylim(0, 32)
    ax.set_title("(a) Binary Function Preference (All 4 Scenarios)")
    ax.legend(loc="upper right", fontsize=9)

    # Panel B: Large 3 Routing Tree Size vs Test Makespan (r = -0.488)
    ax = axes[1]
    recs = all_data[("large", 3)]["selected_records"]
    rsz = np.array([r["rsz"] for r in recs])
    tm = np.array([r["test_mean"] for r in recs])
    r_val = pearson(rsz.tolist(), tm.tolist())

    sorted_r = sorted(recs, key=lambda x: x["test_mean"])
    top5_ids = {x["trial"] for x in sorted_r[:5]}
    bot5_ids = {x["trial"] for x in sorted_r[-5:]}

    for rec in recs:
        if rec["trial"] in top5_ids:
            c, m, s = "#1b9e77", "o", 55
        elif rec["trial"] in bot5_ids:
            c, m, s = "#d6604d", "s", 55
        else:
            c, m, s = "#2166ac", "o", 38
        ax.scatter(rec["rsz"], rec["test_mean"], color=c, marker=m, s=s, alpha=0.85, zorder=3)

    slope, intercept = np.polyfit(rsz, tm, 1)
    xs = np.linspace(rsz.min(), rsz.max(), 100)
    ax.plot(xs, slope * xs + intercept, color="#444444", linestyle="--", linewidth=1.6, label=f"Linear trend (r = {r_val:+.3f})")
    ax.scatter([], [], color="#1b9e77", marker="o", s=55, label="Top-5 trials (avg size 57.0)")
    ax.scatter([], [], color="#d6604d", marker="s", s=55, label="Bottom-5 trials (avg size 30.6)")
    ax.scatter([], [], color="#2166ac", marker="o", s=38, label="Middle-20 trials")

    ax.set_xlabel("Routing Tree Size (nodes)")
    ax.set_ylabel("30-Seed Held-out Test Makespan (s)")
    ax.set_title("(b) Large 3: Routing Complexity vs Test Makespan")
    ax.legend(loc="upper right", fontsize=8.5)

    fig.tight_layout()
    out_path = os.path.join(FIG_DIR, "08_function_usage_and_size_vs_perf.png")
    fig.savefig(out_path)
    plt.close(fig)
    print("Saved:", out_path)


def main():
    all_data = collect_all()
    export_csvs(all_data)
    plot_05_convergence_curves(all_data)
    plot_06_diversity_and_tree_growth(all_data)
    plot_07_terminal_heatmap(all_data)
    plot_08_functions_and_size_perf(all_data)


if __name__ == "__main__":
    main()
