"""Plot paired performance and certified distance to the offline lower bound."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def plot(root):
    with (root / "comparison.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    labels = ("S1", "S2", "S3", "M1", "M2", "M3", "L1", "L2", "L3")
    x = np.arange(len(labels))
    fig, axes = plt.subplots(
        1, 2, figsize=(10.5, 3.9), gridspec_kw={"width_ratios": [1.12, 1]}
    )
    for split, name, color, offset in (
        ("public", "Repository test seeds", "#285b87", -0.12),
        ("fresh", "Independent test seeds", "#be6638", 0.12),
    ):
        group = [r for r in rows if r["split"] == split]
        if len(group) != 9:
            raise ValueError("Plot requires all nine scenarios in both splits")
        values = lambda key: np.array([float(r[key]) for r in group])
        gain = values("champion_gain_pct")
        ci = np.vstack((gain - values("champion_lo"), values("champion_hi") - gain))
        axes[0].errorbar(
            x + offset,
            gain,
            yerr=ci,
            fmt="o",
            capthick=1,
            capsize=2.5,
            color=color,
            markersize=4,
            label=name,
        )
        axes[1].bar(
            x + offset,
            values("ratio_of_means_gap_pct"),
            width=0.23,
            color=color,
            label=name,
        )
    axes[0].set_title(
        "Gain over validation-selected MTGP", loc="left", fontweight="bold", fontsize=11
    )
    axes[0].set_ylabel("Makespan reduction (%) · paired 95% CI", fontsize=9)
    axes[1].set_title(
        "Certified gap to offline optimum", loc="left", fontweight="bold", fontsize=11
    )
    axes[1].set_ylabel("Upper bound from mean makespans (%)", fontsize=9)
    for ax in axes:
        ax.set_xticks(x, labels)
        ax.set_xlabel("Scale and number of mobile devices", fontsize=9)
        ax.axhline(0, color="#344350", lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dde3e6", lw=0.6)
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="lower center",
        ncol=2,
        frameon=False,
        bbox_to_anchor=(0.5, -0.01),
        fontsize=9,
    )
    fig.tight_layout(rect=(0, 0.08, 1, 1), w_pad=2.3)
    fig.savefig(
        root / "comparison.png", dpi=175, bbox_inches="tight", facecolor="white"
    )
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    plot(parser.parse_args().results)
