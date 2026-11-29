"""Verify both 30-trial searches and optionally rebuild the tables used for the scaling figure."""
import argparse
import csv
import hashlib
import io
import json
from math import isclose
from pathlib import Path
import shutil
from statistics import fmean
import zipfile


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def save_rows(path, rows):
    with path.open("w", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def verify(folder, curves):
    gold = {int(row["trial"]): row for row in csv_rows((Path(__file__).resolve().parents[1] / "cross-device.csv").read_bytes())}
    totals = {row["engine"]: row for row in csv_rows((folder / "training.csv").read_bytes())}
    progress, generations = [], []
    with zipfile.ZipFile(folder / "paper-30.zip") as archive:
        for engine in ("base", "opt"):
            prefix = f"campaign-{engine}/search/"
            run = json.loads(archive.read(prefix + "run.json"))
            if run["wall_s"] != float(totals[engine]["wall_s"]) or [r["trial"] for r in run["trials"]] != list(range(1, 31)):
                raise ValueError(f"Wrong formal run or wall time in {engine}")
            samples = [r for r in csv_rows(archive.read(prefix + "device.csv")) if r["busy_pct"] and not r["error"]]
            if not samples or not isclose(fmean(float(r["busy_pct"]) for r in samples), float(totals[engine]["mean_gpu_busy_pct"])):
                raise ValueError(f"GPU utilization samples differ from the summary in {engine}")
            if max(float(r["memory_mib"]) for r in samples) != float(totals[engine]["peak_driver_memory_mib"]):
                raise ValueError(f"GPU memory peak differs from the summary in {engine}")
            batches = []
            for record in run["trials"]:
                n = record["trial"]
                name = f"small-1-trial-{n:02d}"
                for ext, field in ((".json", "history_and_validation_sha256"), (".csv", "heldout_csv_sha256")):
                    data = archive.read(f"{prefix}trials/{name}/{name}{ext}")
                    digest = hashlib.sha256(data).hexdigest()
                    if digest != gold[n][field] or digest != record["sha256"][ext]:
                        raise ValueError(f"Changed {name}{ext} in {engine}")
                events = csv_rows(archive.read(f"{prefix}events/{name}.csv"))
                if [r["phase"] for r in events] != ["train"] * 51 + ["validate"] * 3 + ["test"] * 30:
                    raise ValueError(f"Incomplete event trace in {engine}/{name}")
                elapsed = [float(r["elapsed_s"]) for r in events]
                if elapsed != sorted(elapsed) or elapsed[0] < record["start_s"] or elapsed[-1] > record["end_s"]:
                    raise ValueError(f"Event timestamps outside the trial in {engine}/{name}")
                for gen, row in enumerate(events[:51], start=1):
                    if int(row["index"]) != gen - 1:
                        raise ValueError(f"Wrong generation number in {engine}/{name}")
                    count = int(row["unique"])
                    batches.append((float(row["elapsed_s"]), count))
                    generations.append(dict(engine=engine,trial=n,generation=gen,unique=count,
                                            task_count=int(row["tasks"]),interval_s=float(row["interval_s"]),
                                            kernel_s=float(row["kernel_ms"]) / 1000))
            count = 0
            milestones = {}
            for index, (elapsed, unique) in enumerate(sorted(batches), start=1):
                count += unique
                for percent in (25, 50, 75, 100):
                    if count * 100 >= percent * run["unique_train"]:
                        milestones.setdefault(percent, elapsed)
                progress.append(dict(engine=engine,completed_batches=index,fraction=count / run["unique_train"],
                                     unique=count,wall_s=elapsed))
            if len(batches) != 1530 or count != run["unique_train"] or count != 1425960:
                raise ValueError(f"Incorrect training total in {engine}")
            if any(float(totals[engine][f"t{percent}_s"]) != t for percent, t in milestones.items()):
                raise ValueError(f"Incorrect training milestones in {engine}")
    if curves:
        curves.mkdir(parents=True, exist_ok=True)
        for name in ("training.csv", "holdout-summary.csv"):
            shutil.copyfile(folder / name, curves / name)
        save_rows(curves / "training-curve.csv", progress)
        save_rows(curves / "generation-times.csv", generations)
    print("Both 30-trial searches matched every archived history, validation and test file.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--curves", type=Path, help="Optional output directory for regenerated plotting tables")
    args = parser.parse_args()
    verify(args.folder, args.curves)
