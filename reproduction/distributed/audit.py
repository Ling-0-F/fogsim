"""Check all paired inputs, implementations, trials and outputs, then summarize workflow latency."""

import argparse
import csv
import gzip
import hashlib
from itertools import product
import json
from pathlib import Path

import numpy as np

from .analyze import read, write


def audit(root):
    inputs = read(root / "inputs.csv")
    if (
        len(inputs) != 540
        or len({(r["scale"], r["devices"], r["seed"]) for r in inputs}) != 540
    ):
        raise ValueError("Need all 540 distinct stream fingerprints")
    if (root / "inputs.csv").read_bytes() != (root / "inputs-gpu.csv").read_bytes():
        raise ValueError("Remote and local simulation inputs differ")
    rules = json.loads((root / "rules.json").read_text())
    if len(rules) != 270:
        raise ValueError("Need 30 full-budget rule pairs in all nine scenarios")
    config = json.loads((root / "protocol.json").read_text())
    if config["training_population"] != 1000 or config["training_generations"] != 51:
        raise ValueError("Wrong training budget")
    methods = set(config["evaluated_methods"])
    cases = {}
    all_gp = {}
    for split, first in (("public", 90000), ("fresh", 190000)):
        scores = read(root / (split + ".csv"))
        gp = read(root / ("mtgp-" + split + ".csv"))
        if len(scores) != 270 * len(methods) or len(gp) != 8100:
            raise ValueError(f"Incomplete {split} measurements")
        for s, n, seed in product(
            ("small", "medium", "large"), (1, 2, 3), range(first, first + 30)
        ):
            data = [
                r
                for r in scores
                if (r["scale"], int(r["devices"]), int(r["seed"])) == (s, n, seed)
            ]
            if len(data) != len(methods) or {r["method"] for r in data} != methods:
                raise ValueError("Missing method or duplicate result")
            policy = next(r for r in data if r["method"] == "slack")
            group = [r for r in rules if (r["scale"], r["devices"]) == (s, n)]
            winner = min(group, key=lambda r: (r["validation"], r["trial"]))["trial"]
            cases[s, n, seed] = dict(split=split, policy=policy, winner=winner)
        for r in gp:
            key = r["scale"], int(r["devices"]), int(r["seed"]), int(r["trial"])
            if key in all_gp:
                raise ValueError("Duplicate MTGP row")
            all_gp[key] = float(r["makespan"])
    controls = read(root / "gpu-controls.csv")
    control_keys = {
        (r["scale"], int(r["devices"]), int(r["seed"]), int(r["trial"]))
        for r in controls
    }
    expected_controls = {(r["scale"], r["devices"], 90000, r["trial"]) for r in rules}
    if len(controls) != 270 or control_keys != expected_controls:
        raise ValueError("Need one matched public positive control per trained pair")
    for r in controls:
        key = r["scale"], int(r["devices"]), int(r["seed"]), int(r["trial"])
        if float(r["makespan"]) != all_gp[key]:
            raise ValueError(f"GPU replay drift {key}")
    for r in read(root / "hybrid.csv"):
        key = r["scale"], int(r["devices"]), int(r["seed"])
        entry = cases[key]
        if int(r["trial"]) != entry["winner"] or "hybrid" in entry:
            raise ValueError("Wrong hybrid comparator")
        if (
            r["canonical_gp_s"]
            and float(r["canonical_gp_s"]) != all_gp[(*key, entry["winner"])]
        ):
            raise ValueError("Canonical positive control mismatch")
        entry["hybrid"] = float(r["hybrid_s"])
    flows = {}
    with gzip.open(root / "workflows.csv.gz", "rt") as file:
        for r in csv.DictReader(file):
            key = r["scale"], int(r["devices"]), int(r["seed"])
            if int(r["trial"]) != cases[key]["winner"]:
                raise ValueError("Wrong workflow comparator")
            flows.setdefault(key, []).append(r)
    summaries = []
    for key, case in cases.items():
        s, n, seed = key
        data = flows[key]
        if len(data) != int(case["policy"]["workflows"]) or len(
            {r["workflow"] for r in data}
        ) != len(data):
            raise ValueError("Missing workflow")
        measured = [r for r in data if r["measured"] == "1"]
        if len(measured) != int(case["policy"]["measured"]):
            raise ValueError("Wrong warmup")
        release = np.array([float(r["release"]) for r in measured])
        a = np.array([float(r["policy_finish"]) for r in measured])
        b = np.array([float(r["mtgp_finish"]) for r in measured])
        A = a.max() - release.min()
        G = b.max() - release.min()
        if (
            A != float(case["policy"]["makespan"])
            or G != all_gp[(*key, case["winner"])]
        ):
            raise ValueError(
                f"Per-workflow replay disagrees with paired benchmark {key}: {A}, {G}"
            )
        summaries.append(
            dict(
                split=case["split"],
                scale=s,
                devices=n,
                seed=seed,
                mtgp=G,
                hybrid=case["hybrid"],
                policy=A,
                policy_mean_flow=(a - release).mean(),
                mtgp_mean_flow=(b - release).mean(),
                policy_p95_flow=np.percentile(a - release, 95),
                mtgp_p95_flow=np.percentile(b - release, 95),
            )
        )
    write(root / "routing-and-latency.csv", summaries)
    preserved = read(root / "frozen-parity.csv")
    frozen = {(r["scale"], int(r["devices"]), int(r["seed"])): r for r in preserved}
    if len(preserved) != len(cases) or frozen.keys() != cases.keys():
        raise ValueError("Missing frozen-policy trajectory")
    for key, r in frozen.items():
        policy = cases[key]["policy"]
        if (
            r["frozen_trajectory_sha256"] != r["trajectory_sha256"]
            or r["makespan"] != policy["makespan"]
            or r["tasks"] != policy["tasks"]
        ):
            raise ValueError(
                f"Zero-delay policy changed after the RTT correction: {key}"
            )
    original = read(root / "parity.csv")
    java = read(root / "java-replay.csv")
    digests = {
        (r["scale"], r["devices"], r["seed"]): r["trajectory_sha256"] for r in original
    }
    if (
        len(digests) != 18
        or len(java) != 9
        or any(
            r["trajectory_sha256"]
            != frozen[r["scale"], int(r["devices"]), int(r["seed"])][
                "trajectory_sha256"
            ]
            for r in original
        )
        or any(
            r["trajectory_sha256"] != digests[r["scale"], r["devices"], r["seed"]]
            for r in java
        )
    ):
        raise ValueError("Event trajectory verification incomplete")
    exact = read(root / "tiny-exact.csv")
    ratios = np.array([float(r["makespan"]) / float(r["optimal"]) for r in exact])
    if (
        len(exact) != 128
        or ratios.min() < 1
        or any(
            max(float(r["analytical_lower"]), float(r["relaxed_lower"]))
            > float(r["optimal"]) + 1e-8
            for r in exact
        )
    ):
        raise ValueError("Exact offline brackets failed")
    forks = read(root / "indistinguishable.csv")
    expected = {
        (width, r["scale"], r["devices"], r["trial"])
        for width in (2, 4, 8, 16)
        for r in rules
    }
    found = {
        (int(r["branches"]), r["scale"], int(r["devices"]), int(r["trial"]))
        for r in forks
    }
    if (
        found != expected
        or len(forks) != len(expected)
        or any(
            float(r["policy"]) != 11.5
            or float(r["optimal"]) != 11.5
            or float(r["mtgp"])
            not in (1.5 + 10 * int(r["branches"]), 0.5 + 100 * int(r["branches"]))
            for r in forks
        )
    ):
        raise ValueError("Incomplete or inconsistent GP observability counterexample")
    output = dict(
        streams=len(cases),
        full_budget_rule_pairs=len(rules),
        paired_mtgp_scores=len(all_gp),
        inputs_sha256=hashlib.sha256((root / "inputs.csv").read_bytes()).hexdigest(),
        routed_tasks=sum(int(r["policy"]["tasks"]) for r in cases.values()),
        unchanged_primary_traces=len(frozen),
        canonical_gp_winner_replays=len(flows),
        matched_gpu_controls=len(controls),
        symmetric_fork_rule_replays=len(forks),
        live_b04_policy_tasks=sum(int(r["tasks"]) for r in original),
        java_replay_tasks=sum(int(r["tasks"]) for r in java),
        exact_cases=len(exact),
        exactly_optimal=int((ratios == 1).sum()),
        mean_tiny_gap_pct=100 * (ratios.mean() - 1),
        max_tiny_gap_pct=100 * (ratios.max() - 1),
    )
    (root / "audit.json").write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    audit(parser.parse_args().results)
