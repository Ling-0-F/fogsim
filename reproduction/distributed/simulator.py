"""B04 event order on matrix-valued inputs. The owner sees one released DAG at a time."""

from dataclasses import dataclass
from math import isfinite

from fogsim.simulation.event_queue import JavaPriorityQueue

from .batch import SlackDispatcher
from .policy import Config, Network, Sender


RELEASE, START, VISIT, FINISH, REPLY = range(5)


@dataclass
class Run:
    makespan: float
    completions: list
    decisions: dict
    events: int
    tasks: int
    probes: int
    notices: int
    remote_tasks: int


def simulate(stream, config=Config(), *, trace=False):
    jobs = stream.jobs
    count = len(stream.nodes)
    network = Network(count, config)
    dispatcher = Sender if config.mode == "sender" else SlackDispatcher
    owners = [dispatcher(i, count, config) for i in range(stream.mobiles)]
    queues = [[] for _ in range(count)]
    available = [0.0] * count
    reserved = [False] * count
    degrees = [list(job.degree) for job in jobs]
    remaining = [len(job.ids) for job in jobs]
    completions = [None] * len(jobs)
    dispatch_time, starts, choices = {}, {}, {}
    log, priority = {}, {}
    pending_batches = {}
    event_count = tasks = remote_tasks = delayed_batches = 0

    def compare(a, b):
        if a[0] != b[0]:
            return -1 if a[0] < b[0] else 1
        if a[1] != b[1]:
            return -1 if a[1] < b[1] else 1
        if a[1] == RELEASE:
            return 1 if jobs[a[2]].external_id > jobs[b[2]].external_id else -1
        if a[1] == FINISH:

            def finish_order(e):
                r = e[4]
                return (0, jobs[e[2]].owner) if r < stream.mobiles else (1, r)

            return -1 if finish_order(a) < finish_order(b) else 1
        return 0

    heap = JavaPriorityQueue(compare)
    staging = [JavaPriorityQueue(compare) for _ in owners]
    for j in jobs:
        staging[j.owner].offer((j.release, RELEASE, j.wid, -1, -1))
    for q in staging:
        while q:
            heap.offer(q.poll())

    while heap:
        now, kind, w, t, r = heap.poll()
        job = jobs[w]
        outgoing = staging[job.owner]
        key = w, t
        ready = ()
        selected = None
        if kind == RELEASE:
            ready = [i for i, d in enumerate(job.degree) if d == 0]
        elif kind == REPLY:
            quotes = pending_batches.pop(key)
            ready = quotes.tasks
            selected = owners[job.owner].receive(job, quotes, network)
        elif kind == VISIT:
            if available[r] > now or reserved[r]:
                queues[r].append(key)
            else:
                reserved[r] = True
                outgoing.offer((now, START, w, t, r))
        elif kind == START:
            s = choices[key]
            finish = (now + float(job.compute[t, s])) + float(job.download[t, s])
            if not isfinite(finish) or finish <= now:
                raise ValueError(
                    f"Unrepresentable execution end for {job.external_id}/{job.ids[t]} at {now}"
                )
            available[r], reserved[r] = finish, False
            network.workers[r].start(key, now, finish)
            starts[key] = now
            outgoing.offer((finish, FINISH, w, t, r))
        else:
            start = starts.pop(key)
            owners[job.owner].complete(key, start)
            choices.pop(key)
            priority.pop(key)
            if trace:
                log[key] = (r, dispatch_time.pop(key), start, now)
            if queues[r] and not reserved[r]:
                queue = queues[r]
                if config.fifo:
                    idx = 0
                else:
                    idx = min(range(len(queue)), key=lambda i: -priority[queue[i]])
                ww, tt = queue.pop(idx)
                reserved[r] = True
                outgoing.offer((max(now, available[r]), START, ww, tt, r))
            for ch in job.children[t]:
                degrees[w][ch] -= 1
            ready = sorted(ch for ch in job.children[t] if degrees[w][ch] == 0)
            remaining[w] -= 1
            if remaining[w] == 0:
                completions[w] = now
        if len(ready) and selected is None:
            delay = network.delay(job, ready)
            if delay:
                first = int(ready[0])
                pending_batches[w, first] = owners[job.owner].probe(
                    job, ready, now, network, delay
                )
                outgoing.offer((now + delay, REPLY, w, first, -1))
                delayed_batches += 1
            else:
                selected = owners[job.owner].decide(job, ready, now, network)
        if selected is not None:
            for i in ready:
                i = int(i)
                s = selected[i]
                node = int(job.nodes[s])
                choices[w, i] = s
                priority[w, i] = float(job.tail[i])
                if trace:
                    dispatch_time[w, i] = now
                tasks += 1
                remote_tasks += int(node != job.owner)
                outgoing.offer((now + float(job.upload[i, s]), VISIT, w, i, node))
        while outgoing:
            heap.offer(outgoing.poll())
        event_count += 1
    if (
        any(c is None for c in completions)
        or pending_batches
        or event_count != len(jobs) + 3 * tasks + delayed_batches
    ):
        raise RuntimeError("Incomplete event stream")
    span = max(completions[stream.warmup :]) - stream.origin
    return Run(
        span,
        completions,
        log,
        event_count,
        tasks,
        network.probes,
        network.notices,
        remote_tasks,
    )
