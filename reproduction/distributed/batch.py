"""Spend branch slack on less contested workers; reserve only the current ready set."""

from dataclasses import dataclass

import numpy as np

from .policy import LOAD_WINDOW, Owner


def tariff_score(finish, service, usage, value, slack, now, weight):
    """Score in seconds. Broadcasts over either one task or a task-by-worker matrix."""
    best = finish.min(axis=-1, keepdims=True)
    delta = finish - best
    latency = best - now
    budget = np.minimum(0.5 * np.maximum(0.0, slack - best), 0.8 * latency)
    # At large absolute clock values a positive duration can round back to "now".
    # Such an offer has no representable latency or spendable slack.
    denominator = np.where(latency == 0.0, 1.0, latency)
    tariff = service * (
        0.25 * usage + weight * value * np.minimum(1.0, budget / denominator)
    )
    return delta + tariff - 0.98 * np.minimum(delta, budget)


@dataclass
class ProbeBatch:
    tasks: np.ndarray
    slots: np.ndarray
    issued: float
    arrival: np.ndarray
    estimated_start: np.ndarray
    replies: np.ndarray
    dispatch_counts: np.ndarray | None


class SlackDispatcher(Owner):
    def __init__(self, owner, count, config):
        super().__init__(owner, count, config)
        self.dispatch_counts = np.zeros(count, dtype=int)
        self.last_booked_end = np.zeros(count)

    def shortlist(self, ranked, nodes):
        # Cover every eligible ready task, including fixed instances with distinct domains.
        eligible = np.isfinite(ranked)
        local = np.flatnonzero(nodes == self.owner)
        remotes = np.flatnonzero((nodes != self.owner) & eligible.any(axis=0))
        regret = ranked - ranked.min(axis=1, keepdims=True)
        order = remotes[np.argsort(regret[:, remotes].min(axis=0), kind="stable")]
        width = min(len(order), self.config.probes + len(ranked) - 1)
        primary = list(order[:width])
        if not np.all(eligible[:, [*primary, *local]].any(axis=1)):
            needed = []
            for row in eligible:
                if not row[local].any() and not row[needed].any():
                    needed.append(next(s for s in order if row[s]))
            primary = (needed + [s for s in order if s not in needed])[:width]
        if self.config.explore and len(remotes):
            s = remotes[self.cursor % len(remotes)]
            self.cursor += 1
            if s not in primary:
                primary.append(s)
        return np.asarray([*primary, *local], dtype=int)

    def decide(self, job, ready, now, network):
        quotes = self.probe(job, ready, now, network, delay=0.0)
        return self.receive(job, quotes, network)

    def probe(self, job, ready, now, network, delay):
        """Issue requests. The response payload stays in transit until receive()."""
        ids = np.asarray(ready)
        nodes = job.nodes
        arrival = (now + delay) + job.upload[ids]
        cpu, down = job.compute[ids], job.download[ids]
        service = np.where(np.isfinite(cpu), cpu + down, 0.0)
        estimated = np.maximum(arrival, self.free[nodes])
        forecast = (estimated + self.extra[nodes] + cpu) + down
        tails = job.tail[ids]
        horizon = max(
            job.release + job.critical_path,
            now + float(np.max(job.duration[ids] + tails)),
        )
        self.horizon = max(self.horizon, horizon)
        priced = self.config.mode == "slack"
        ranked = forecast
        if priced:
            usage = self.load[nodes] * np.exp(-(now - self.seen[nodes]) / LOAD_WINDOW)
            ranked = tariff_score(
                forecast,
                service,
                usage,
                job.competitiveness,
                self.horizon - tails[:, None],
                now,
                self.config.scarcity,
            )
        slots = self.shortlist(ranked, nodes)
        # A fixed-size reply contains clearance, utilization, horizon and outstanding count.
        message = self.horizon if self.config.share_horizon else 0.0
        replies = np.asarray(
            [network.snapshot(self.owner, int(nodes[s]), now, message) for s in slots]
        ).T
        return ProbeBatch(
            ids,
            slots,
            now,
            arrival[:, slots],
            estimated[:, slots],
            replies,
            self.dispatch_counts[nodes[slots]].copy() if delay else None,
        )

    def receive(self, job, batch, network):
        ids, slots = batch.tasks, batch.slots
        nodes = job.nodes[slots]
        free, usage, horizons, counts = batch.replies
        if batch.dispatch_counts is not None:
            # This owner may have confirmed another overlapping batch since it probed.
            added = self.dispatch_counts[nodes] - batch.dispatch_counts
            free = np.where(
                added > 0, np.maximum(free, self.last_booked_end[nodes]), free
            )
            counts = counts + added
        if self.config.share_horizon:
            self.horizon = max(self.horizon, float(max(horizons)))
        self.load[nodes] = usage
        self.seen[nodes] = batch.issued
        tails = job.tail[ids]
        subset = np.ix_(ids, slots)
        cpu, down = job.compute[subset], job.download[subset]
        service = np.where(np.isfinite(cpu), cpu + down, 0.0)

        selected = {}
        for i in np.argsort(-(job.duration[ids] + tails), kind="stable"):
            end = (np.maximum(batch.arrival[i], free) + cpu[i]) + down[i]
            if self.config.mode == "slack":
                score = tariff_score(
                    end,
                    service[i],
                    usage,
                    job.competitiveness[slots],
                    self.horizon - tails[i],
                    batch.issued,
                    self.config.scarcity,
                )
                k = int(score.argmin())
            elif self.config.mode == "lsq":
                # Sampled shortest queue; resolve equal counts by the estimated finish.
                available = np.isfinite(end)
                k = int(
                    np.argmin(
                        np.where(
                            available & (counts == counts[available].min()), end, np.inf
                        )
                    )
                )
            else:
                k = int(end.argmin())
            t, s = int(ids[i]), int(slots[k])
            node = int(nodes[k])
            network.reserve(
                self.owner,
                node,
                (job.wid, t),
                float(batch.arrival[i, k]),
                float(cpu[i, k]),
                float(down[i, k]),
            )
            self.record((job.wid, t), node, batch.estimated_start[i, k])
            free[k] = end[k]
            counts[k] += 1
            if self.config.rtt:
                self.dispatch_counts[node] += 1
                self.last_booked_end[node] = end[k]
            selected[t] = s
        self.free[nodes] = free
        return selected
