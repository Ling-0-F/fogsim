"""Point-to-point workload advertisements and per-owner observations."""

from dataclasses import dataclass
from math import exp, isfinite

import numpy as np

LOAD_WINDOW = 120.0  # seconds, for an exponentially weighted fraction of busy time


@dataclass(frozen=True)
class Config:
    mode: str = "slack"
    probes: int = 8
    share_horizon: bool = True
    feedback: bool = True
    announce: bool = True
    scarcity: float = 2.0
    explore: bool = True
    rtt: float = 0.0
    fifo: bool = False

    def __post_init__(self):
        if self.mode not in ("slack", "earliest", "sender", "lsq"):
            raise ValueError(f"Unknown dispatch mode {self.mode}")
        if self.probes < 1 or not isfinite(self.rtt) or self.rtt < 0:
            raise ValueError(
                "Positive probe count and finite nonnegative control RTT required"
            )
        if not isfinite(self.scarcity) or self.scarcity < 0:
            raise ValueError("Scarcity weight must be finite and nonnegative")


class Worker:
    def __init__(self):
        self.free = self.last_start = self.busy_fraction = self.horizon = 0.0
        self.booked = {}

    def load(self, now):
        busy = max(0.0, min(self.free, now) - self.last_start)
        idle = max(0.0, now - self.free)
        return (1.0 - (1.0 - self.busy_fraction) * exp(-busy / LOAD_WINDOW)) * exp(
            -idle / LOAD_WINDOW
        )

    def snapshot(self, now, horizon):
        self.horizon = max(self.horizon, horizon)
        clear = max(now, self.free)
        for eta, cpu, down in sorted(self.booked.values(), key=lambda row: row[0]):
            clear = (max(clear, eta) + cpu) + down
        count = len(self.booked) + int(self.free > now)
        return clear, self.load(now), self.horizon, count

    def start(self, key, now, finish):
        self.busy_fraction = self.load(now)
        self.last_start, self.free = now, finish
        self.booked.pop(key, None)


class Network:
    """Zero-RTT by default. With RTT, quotes are snapshots at request time and notices travel on reply."""

    def __init__(self, count, config):
        self.workers = [Worker() for _ in range(count)]
        self.rtt = config.rtt if config.mode != "sender" else 0.0
        self.announce = config.announce
        self.probes = self.notices = 0

    def delay(self, job, tasks):
        if not self.rtt:
            return 0.0
        remote = job.nodes != job.owner
        return (
            self.rtt
            if np.isfinite(job.compute[np.asarray(tasks)][:, remote]).any()
            else 0.0
        )

    def snapshot(self, owner, node, now, horizon):
        self.probes += int(node != owner)
        return self.workers[node].snapshot(now, horizon)

    def reserve(self, owner, node, key, arrival, cpu, down):
        if self.announce:
            self.notices += int(node != owner)
            self.workers[node].booked[key] = arrival, cpu, down


class Owner:
    """Private cache; other owners' queues, traffic and unfinished DAGs are inaccessible."""

    def __init__(self, owner, count, config):
        self.owner, self.config = owner, config
        self.free = np.zeros(count)
        self.extra = np.zeros(count)
        self.samples = np.zeros(count, dtype=int)
        self.load = np.zeros(count)
        self.seen = np.zeros(count)
        self.horizon = 0.0
        self.pending = {}
        self.cursor = owner

    def complete(self, key, actual_start):
        if self.config.feedback:
            node, estimate = self.pending.pop(key)
            residual = max(0.0, actual_start - estimate)
            self.samples[node] += 1
            self.extra[node] += (residual - self.extra[node]) / (3 + self.samples[node])

    def record(self, key, node, estimate):
        if self.config.feedback:
            self.pending[key] = node, float(estimate)


class Sender(Owner):
    """Zero-probe baseline. Receive completion feedback and account for own dispatches."""

    def decide(self, job, ready, now, network):
        selected = {}
        for t in sorted(ready, key=lambda t: -(job.duration[t] + job.tail[t])):
            arrival = now + job.upload[t]
            estimate = np.maximum(arrival, self.free[job.nodes])
            start = estimate + self.extra[job.nodes]
            end = (start + job.compute[t]) + job.download[t]
            slot = int(end.argmin())
            node = job.nodes[slot]
            self.free[node] = end[slot]
            self.record((job.wid, t), node, estimate[slot])
            selected[t] = slot
        return selected
