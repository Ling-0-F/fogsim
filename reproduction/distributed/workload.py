"""Immutable per-workflow inputs, plus an offline critical-path certificate."""

from collections import deque
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np

from paper import draw_workload

DAX = (
    Path(__file__).resolve().parents[2] / "python实现/fogsim-0.4.0-B04/fogsim-0.4.0/dax"
)


@dataclass(eq=False)
class Workflow:
    wid: int
    owner: int
    release: float
    ids: tuple
    nodes: np.ndarray
    upload: np.ndarray
    compute: np.ndarray
    download: np.ndarray
    children: list
    degree: tuple
    order: list
    tail: np.ndarray
    duration: np.ndarray
    critical_path: float
    external_id: int

    @cached_property
    def competitiveness(self):
        per_option = (self.upload + self.compute) + self.download
        premium = per_option / self.duration[:, None] - 1.0
        return np.mean(np.exp(-4.0 * premium), axis=0)

    @classmethod
    def build(
        cls,
        wid,
        owner,
        release,
        ids,
        nodes,
        upload,
        compute,
        download,
        dependencies,
        external_id=None,
    ):
        index = {key: t for t, key in enumerate(ids)}
        children = [[] for _ in ids]
        degree = [0] * len(ids)
        for parent, child in dependencies:
            p, c = index[parent], index[child]
            children[p].append(c)
            degree[c] += 1
        pending = degree.copy()
        ready = deque(i for i, d in enumerate(degree) if d == 0)
        order = []
        while ready:
            t = ready.popleft()
            order.append(t)
            for ch in children[t]:
                pending[ch] -= 1
                if pending[ch] == 0:
                    ready.append(ch)
        if len(order) != len(ids):
            raise ValueError("Cyclic workflow")
        duration = (upload + compute + download).min(axis=1)
        if not np.isfinite(duration).all():
            raise ValueError("Task without an eligible destination")
        tail = np.zeros(len(ids))
        for t in reversed(order):
            tail[t] = max((duration[c] + tail[c] for c in children[t]), default=0.0)
        span = max(float(duration[t] + tail[t]) for t in order if degree[t] == 0)
        return cls(
            wid,
            owner,
            release,
            tuple(ids),
            np.asarray(nodes),
            upload,
            compute,
            download,
            children,
            tuple(degree),
            order,
            tail,
            duration,
            span,
            wid if external_id is None else external_id,
        )


@dataclass
class Stream:
    nodes: tuple
    mobiles: int
    jobs: list
    warmup: int

    @property
    def origin(self):
        return min(j.release for j in self.jobs[self.warmup :])

    @property
    def bound(self):
        return (
            max(j.release + j.critical_path for j in self.jobs[self.warmup :])
            - self.origin
        )


def draw(scale, mobiles, seed, dax=DAX):
    warmup, resources, rates, links, draws = draw_workload(dax, scale, mobiles, seed)
    nodes = tuple(r.id for r in resources)
    servers = tuple(links)
    speed = np.array([rates[r] for r in servers])
    up, down = np.asarray([links[r] for r in servers]).T
    jobs = []
    for wid, owner, release, dag, rows in draws:
        work, tx, rx = np.asarray(rows).T
        n = len(rows)
        upload, compute, download = np.zeros((3, n, 1 + len(servers)))
        compute[:, 0] = work / rates[owner]
        np.divide(work[:, None], speed, out=compute[:, 1:])
        np.divide(tx[:, None], up, out=upload[:, 1:])
        np.divide(rx[:, None], down, out=download[:, 1:])
        owner_id = nodes.index(owner)
        options = np.r_[owner_id, mobiles : len(nodes)]
        jobs.append(
            Workflow.build(
                wid,
                owner_id,
                release,
                [t.xml_id for t in dag.tasks],
                options,
                upload,
                compute,
                download,
                dag.dependencies,
            )
        )
    return Stream(nodes, mobiles, jobs, warmup)


def from_spec(spec, warmup=0):
    """Adapt a B04 fixed instance, including peer mobiles and task-specific eligibility."""
    resources = [
        r
        for kind in ("MOBILE", "EDGE", "CLOUD")
        for r in spec.resources
        if r.type == kind
    ]
    names = tuple(r.id for r in resources)
    physical = {name: r for r, name in enumerate(names)}
    mobiles = sum(r.type == "MOBILE" for r in resources)
    if not 0 <= warmup < len(spec.workflows):
        raise ValueError("A stream needs at least one measured workflow")
    jobs = []
    for w, item in enumerate(spec.workflows):
        nodes = tuple(
            dict.fromkeys(
                physical[o.resource_id] for t in item.tasks for o in t.options
            )
        )
        index = {r: i for i, r in enumerate(nodes)}
        upload, cpu, down = np.zeros((3, len(item.tasks), len(nodes)))
        cpu.fill(np.inf)
        for t, task in enumerate(item.tasks):
            for o in task.options:
                s = index[physical[o.resource_id]]
                upload[t, s], cpu[t, s], down[t, s] = (
                    o.upload_time,
                    o.processing_time,
                    o.download_time,
                )
        jobs.append(
            Workflow.build(
                w,
                physical[item.owner_device_id],
                item.release_time,
                [t.id for t in item.tasks],
                nodes,
                upload,
                cpu,
                down,
                item.dependencies,
                item.id,
            )
        )
    return Stream(names, mobiles, jobs, warmup)
