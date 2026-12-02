"""Fingerprint B04 event inputs, including the bit pattern of every duration and release."""

import argparse
import csv
import hashlib
from itertools import product
from pathlib import Path

import numpy as np

from gpu.fitness import pack_draws
from paper import draw_workload


def check_matrix(scale, devices, seed, dax, shape, ints, floats):
    from .workload import draw

    stream = draw(scale, devices, seed, dax)
    offset = len(stream.jobs)
    if shape.warmup != stream.warmup or shape.resources != len(stream.nodes):
        raise ValueError("Different machine or metric definition")
    packed = np.frombuffer(floats, dtype=np.float64)
    if not np.array_equal(packed[:offset], [j.release for j in stream.jobs]):
        raise ValueError("Release mismatch")
    columns = len(stream.nodes) - devices + 1
    blocks = packed[offset:].reshape(3, shape.tasks, columns)
    wf, owner, first, parents, indptr, edges = [], [], [0], [], [0], []
    for j in stream.jobs:
        if list(j.nodes) != [j.owner, *range(devices, len(stream.nodes))]:
            raise ValueError("Eligibility mismatch")
        begin = first[-1]
        end = begin + len(j.ids)
        for raw, actual in zip(blocks, (j.upload, j.compute, j.download), strict=True):
            if not np.array_equal(
                raw[begin:end].view(np.uint64), actual.view(np.uint64)
            ):
                raise ValueError("Binary64 option matrix mismatch")
        wf.extend([j.wid] * len(j.ids))
        owner.append(j.owner)
        first.append(end)
        parents.extend(j.degree)
        for ch in j.children:
            edges.extend(begin + i for i in sorted(ch))
            indptr.append(len(edges))
    expected = (
        wf
        + owner
        + first
        + parents
        + indptr
        + edges
        + list(range(devices))
        + list(range(columns - 1))
    )
    if list(ints) != expected:
        raise ValueError("Topology, owner or task order mismatch")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--dax", required=True, type=Path)
    p.add_argument("--check-policy", action="store_true")
    args = p.parse_args()
    with args.out.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["scale", "devices", "seed", "tasks", "sha256"])
        for scale, n, start in product(
            ("small", "medium", "large"), (1, 2, 3), (90000, 190000)
        ):
            for seed in range(start, start + 30):
                shape, i, x = pack_draws(draw_workload(args.dax, scale, n, seed))
                if args.check_policy:
                    check_matrix(scale, n, seed, args.dax, shape, i, x)
                h = hashlib.sha256(bytes(shape))
                h.update(i)
                h.update(x)
                writer.writerow([scale, n, seed, shape.tasks, h.hexdigest()])


if __name__ == "__main__":
    main()
