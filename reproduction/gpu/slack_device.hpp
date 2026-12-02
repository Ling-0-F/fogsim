// Zero-control-latency SlackRouting. Each block owns an independent stream.
// Worker queues, owner observations and in-flight reservations stay on the device.
#pragma once
#include <cmath>
#include <limits>

namespace slack {
using namespace fitness;

struct Worker {
    double utilization, last_start, horizon;
    int head;
};
struct Owner {
    double horizon;
    int cursor;
};
struct Observation {
    double free, extra, load, seen;
    int samples;
};
struct Candidate {
    double cached_load, finish, price, regret, free, usage;
    int selected;
};
struct Counts {
    int probes, notices, remote_tasks, shortlist;
};

FOG_HD double utilization(Worker node, double free, double now) {
    double busy = maximum(0., (free < now ? free : now) - node.last_start);
    double idle = maximum(0., now - free);
    return (1. - (1. - node.utilization) * exp(-busy / 120.)) * exp(-idle / 120.);
}
struct Budget {
    double best, seconds, fraction;
};
FOG_HD Budget task_budget(double best, double slack_time, double now) {
    const double latency = best - now;
    const double budget = fmin(.5 * maximum(0., slack_time - best), .8 * latency);
    const double share = apply_op(Divide, budget, latency == 0. ? 1. : latency);
    return {best, budget, fmin(1., share)};
}
FOG_HD double price(double finish, Budget budget, double service, double load, double value) {
    const double delta = finish - budget.best;
    return delta + service * (.25 * load + 2. * value * budget.fraction) -
           .98 * fmin(delta, budget.seconds);
}
struct Policy {
    static constexpr bool distributed = true;
    const double *tail, *duration, *critical, *value;
    const int *nodes;
    int resources;
    Worker *workers;
    Owner *owners;
    Observation *cache;
    Candidate *bids;
    int *book_next, *task_order, *slots;
    double *estimate;
    Counts *counts;
    Budget *probe_budget;

    FOG_HD void start(int t, int r, double now, State s) {
        Worker &worker = workers[r];
        worker.utilization = utilization(worker, s.available[r], now);
        worker.last_start = now;
        int *link = &worker.head;
        while (*link >= 0 && *link != t)
            link = &book_next[*link];
        if (*link >= 0)
            *link = book_next[t];
    }
    FOG_HD void complete(int t, int r, Input a, State s) {
        Observation &seen = cache[a.owner[a.workflow[t]] * resources + r];
        const double residual = maximum(0., s.start[t] - estimate[t]);
        ++seen.samples;
        seen.extra += apply_op(Divide, residual - seen.extra, 3. + seen.samples);
    }
    FOG_HD void book(int t, int r, double eta, State s) {
        // Insertion after equal ETAs reproduces the stable ordering of Python bookings.
        s.arrival[t] = eta;
        int *link = &workers[r].head;
        while (*link >= 0 && s.arrival[*link] <= eta)
            link = &book_next[*link];
        book_next[t] = *link;
        *link = t;
    }
    FOG_HD void dispatch(Shape d, Input a, State s, Scratch &c) {
        const int w = a.workflow[s.list[0]], owner = a.owner[w], n = d.resources;
        const int *node = nodes + w * n;
        const double *value_row = value + static_cast<size_t>(w) * n;
        Observation *seen = cache + owner * n;
        Owner &sender = owners[owner];
        constexpr double infinity = std::numeric_limits<double>::infinity();
        if (!lane()) {
            double length = 0.;
            for (int i = 0; i < c.count; ++i) {
                const int t = s.list[i];
                length = maximum(length, duration[t] + tail[t]);
                int j = i;
                while (j && duration[task_order[j - 1]] + tail[task_order[j - 1]] < duration[t] + tail[t]) {
                    task_order[j] = task_order[j - 1];
                    --j;
                }
                task_order[j] = t;
            }
            sender.horizon = maximum(sender.horizon, maximum(a.release[w] + critical[w], c.now + length));
        }
        for (int k = lane(); k < n; k += lanes()) {
            bids[k].regret = infinity;
            bids[k].selected = 0;
            const int r = node[k];
            if (r >= 0)
                bids[k].cached_load = seen[r].load * exp(-(c.now - seen[r].seen) / 120.);
        }
        barrier();
        for (int i = 0; i < c.count; ++i) {
            const int t = s.list[i];
            const size_t row = static_cast<size_t>(t) * n;
            for (int k = lane(); k < n; k += lanes()) {
                int r = node[k];
                double forecast = infinity;
                if (r >= 0 && a.processing[row + r] > 0.) {
                    const double estimated = maximum(c.now + a.upload[row + r], seen[r].free);
                    forecast = ((estimated + seen[r].extra) + a.processing[row + r]) + a.download[row + r];
                }
                bids[k].finish = forecast;
            }
            barrier();
            if (!lane()) {
                double best = infinity;
                for (int k = 0; k < n; ++k)
                    best = fmin(best, bids[k].finish);
                *probe_budget = task_budget(best, sender.horizon - tail[t], c.now);
            }
            barrier();
            for (int k = lane(); k < n; k += lanes()) {
                const int r = node[k];
                bids[k].price =
                    r < 0 || a.processing[row + r] <= 0.
                        ? infinity
                        : price(bids[k].finish, *probe_budget, a.processing[row + r] + a.download[row + r],
                                bids[k].cached_load, value_row[r]);
            }
            barrier();
            if (!lane()) {
                double best = infinity;
                for (int k = 0; k < n; ++k)
                    best = fmin(best, bids[k].price);
                c.scores[0] = best;
            }
            barrier();
            for (int k = lane(); k < n; k += lanes())
                bids[k].regret = fmin(bids[k].regret, bids[k].price - c.scores[0]);
            barrier();
        }

        if (!lane()) {
            int remote = 0, local = -1, order_count = 0, kept = 0;
            for (int k = 0; k < n && local < 0; ++k)
                if (node[k] == owner)
                    local = k;
            bool all_local = local >= 0;
            for (int i = 0; all_local && i < c.count; ++i)
                all_local = a.processing[static_cast<size_t>(s.list[i]) * n + owner] > 0.;
            // If local computation covers the batch, only the best probe slots are needed.
            const int limit = all_local ? 8 + c.count - 1 : n;
            for (int k = 0; k < n; ++k) {
                if (k != local && bids[k].regret < infinity) {
                    ++remote;
                    if (kept == limit && bids[k].regret >= bids[slots[kept - 1]].regret)
                        continue;
                    int j = kept < limit ? kept++ : kept - 1;
                    while (j && bids[k].regret < bids[slots[j - 1]].regret) {
                        slots[j] = slots[j - 1];
                        --j;
                    }
                    slots[j] = k;
                }
            }
            int width = 8 + c.count - 1;
            if (width > remote)
                width = remote;
            bool covered = true;
            for (int i = 0; i < c.count && covered; ++i) {
                const auto *cpu = a.processing + static_cast<size_t>(s.list[i]) * n;
                bool ok = local >= 0 && cpu[owner] > 0.;
                for (int k = 0; k < width && !ok; ++k)
                    ok = cpu[node[slots[k]]] > 0.;
                covered = ok;
            }
            if (!covered) {
                // Stable-partition the chosen mandatory slots to the front in task order.
                for (int i = 0; i < c.count; ++i) {
                    const auto *cpu = a.processing + static_cast<size_t>(s.list[i]) * n;
                    bool ok = local >= 0 && cpu[owner] > 0.;
                    for (int k = 0; k < order_count && !ok; ++k)
                        ok = cpu[node[slots[k]]] > 0.;
                    if (!ok) {
                        int k = order_count;
                        while (k < remote && cpu[node[slots[k]]] <= 0.)
                            ++k;
                        if (k == remote) {
                            c.error = 3;
                            break;
                        }
                        int slot = slots[k];
                        while (k > order_count) {
                            slots[k] = slots[k - 1];
                            --k;
                        }
                        slots[order_count++] = slot;
                    }
                }
            }
            for (int k = 0; k < width; ++k)
                bids[slots[k]].selected = 1;
            if (remote) {
                int position = sender.cursor++ % remote;
                for (int k = 0; k < n; ++k) {
                    if (node[k] != owner && bids[k].regret < infinity && position-- == 0) {
                        if (!bids[k].selected)
                            slots[width++] = k;
                        break;
                    }
                }
            }
            counts->probes += width;
            if (local >= 0)
                slots[width++] = local;
            counts->shortlist = width;
        }
        barrier();
        const int width = counts->shortlist;
        for (int j = lane(); j < width; j += lanes()) {
            const int k = slots[j], r = node[k];
            Worker &worker = workers[r];
            worker.horizon = maximum(worker.horizon, sender.horizon);
            bids[k].usage = utilization(worker, s.available[r], c.now);
            double clearance = maximum(c.now, s.available[r]);
            for (int t = worker.head; t >= 0; t = book_next[t]) {
                const size_t cell = static_cast<size_t>(t) * n + r;
                clearance = (maximum(clearance, s.arrival[t]) + a.processing[cell]) + a.download[cell];
            }
            bids[k].free = clearance;
            seen[r].load = bids[k].usage;
            seen[r].seen = c.now;
        }
        barrier();
        if (!lane()) {
            for (int j = 0; j < width; ++j)
                sender.horizon = maximum(sender.horizon, workers[node[slots[j]]].horizon);
            for (int i = 0; i < c.count; ++i) {
                const int t = task_order[i];
                const size_t row = static_cast<size_t>(t) * n;
                double best = infinity;
                for (int j = 0; j < width; ++j) {
                    const int k = slots[j], r = node[k];
                    bids[k].finish =
                        a.processing[row + r] > 0.
                            ? (maximum(c.now + a.upload[row + r], bids[k].free) + a.processing[row + r]) +
                                  a.download[row + r]
                            : infinity;
                    best = fmin(best, bids[k].finish);
                }
                Budget budget = task_budget(best, sender.horizon - tail[t], c.now);
                int chosen = -1;
                double cost = infinity;
                for (int j = 0; j < width; ++j) {
                    const int k = slots[j], r = node[k];
                    if (a.processing[row + r] <= 0.)
                        continue;
                    const double score =
                        price(bids[k].finish, budget, a.processing[row + r] + a.download[row + r],
                              bids[k].usage, value_row[r]);
                    if (chosen < 0 || score < cost) {
                        chosen = k;
                        cost = score;
                    }
                }
                if (chosen < 0) {
                    c.error = 3;
                    break;
                }
                int r = node[chosen];
                const double eta = c.now + a.upload[row + r];
                estimate[t] = maximum(eta, seen[r].free);
                s.route[t] = r;
                book(t, r, eta, s);
                bids[chosen].free = bids[chosen].finish;
                counts->remote_tasks += r != owner;
            }
            counts->notices = counts->remote_tasks;
            for (int j = 0; j < width; ++j)
                seen[node[slots[j]]].free = bids[slots[j]].free;
        }
        barrier();
    }
};
} // namespace slack

namespace slack {
// Keep each stream's heterogeneous workspace naturally aligned in a single allocation.
struct Arena {
    char *base;
    size_t used = 0;
    template <class T> FOG_HD T *take(size_t count) {
        used = (used + alignof(T) - 1) & ~(alignof(T) - 1);
        T *result = base ? reinterpret_cast<T *>(base + used) : nullptr;
        used += sizeof(T) * count;
        return result;
    }
};
struct Scene {
    Shape d;
    int capacity;
    size_t integers, doubles, memory, output;
};
FOG_HD Policy layout(Arena &arena, Scene scene, int *&wi, double *&wx) {
    Shape d = scene.d;
    Policy p{};
    wi = arena.take<int>(ints_per_policy(d, scene.capacity));
    wx = arena.take<double>(workspace_doubles(d, 1, 1));
    p.resources = d.resources;
    p.workers = arena.take<Worker>(d.resources);
    p.owners = arena.take<Owner>(d.mobiles);
    p.cache = arena.take<Observation>(static_cast<size_t>(d.resources) * d.mobiles);
    p.bids = arena.take<Candidate>(d.resources);
    p.book_next = arena.take<int>(d.tasks);
    p.task_order = arena.take<int>(scene.capacity);
    p.slots = arena.take<int>(d.resources);
    p.estimate = arena.take<double>(d.tasks);
    return p;
}
__global__ void run(const Scene *scenes, const int *ii, const double *xx, char *memory, int *stats,
                    double *scores, int *routes, double *times) {
    const int i = blockIdx.x;
    Scene scene = scenes[i];
    Shape d = scene.d;
    Input a = input(d, ii + scene.integers, xx + scene.doubles, d.resources);
    a.release_ids = a.initial_heap + d.workflows;
    Arena arena{memory + scene.memory};
    int *wi;
    double *wx;
    Policy p = layout(arena, scene, wi, wx);
    p.nodes = a.release_ids + d.workflows;
    p.tail = a.literals;
    p.duration = p.tail + d.tasks;
    p.critical = p.duration + d.tasks;
    p.value = p.critical + d.workflows;
    constexpr int fast_slots = 128;
    __shared__ Candidate local_bids[fast_slots];
    __shared__ int local_slots[fast_slots];
    __shared__ Budget budget;
    if (d.resources <= fast_slots) {
        p.bids = local_bids;
        p.slots = local_slots;
    }
    p.probe_budget = &budget;
    __shared__ Counts counts;
    __shared__ Scratch scratch;
    p.counts = &counts;
    if (!lane())
        counts = {};
    for (int r = lane(); r < d.resources; r += lanes())
        p.workers[r].head = -1;
    for (int m = lane(); m < d.mobiles; m += lanes())
        p.owners[m].cursor = m;
    State s = state(d, 0, wi, wx, 1, scene.capacity);
    simulate(0, d, a, s, scratch, stats + 4 * i, scores + i, p);
    barrier();
    if (!lane()) {
        stats[4 * i + 1] = counts.probes;
        stats[4 * i + 2] = counts.notices;
        stats[4 * i + 3] = counts.remote_tasks;
    }
    for (int t = lane(); t < d.tasks; t += lanes()) {
        routes[scene.output + t] = s.route[t];
        double *dest = times + 3 * scene.output;
        dest[t] = s.sent[t];
        dest[d.tasks + t] = s.start[t];
        dest[2 * d.tasks + t] = s.finish[t];
    }
}
extern "C" const char *slack_routing_many(int n, const Shape *shapes, const int *ints, const double *values,
                                          int *stats, double *scores, int *routes, double *times, int width,
                                          float *kernel_ms) try {
    if (n < 1 || width < 1 || width > 128)
        return "invalid SlackRouting batch size or block width";
    size_t ni = 0, nx = 0, workspace = 0, tasks = 0;
    std::vector<Scene> scenes;
    for (int j = 0; j < n; ++j) {
        Shape d = shapes[j];
        if (d.tasks < 1 || d.resources < 1 || d.mobiles < 1 || d.mobiles > d.resources || d.warmup < 0 ||
            d.warmup >= d.workflows || d.policies || d.words)
            return "invalid SlackRouting input shape";
        int capacity = staging_capacity(d, ints + ni);
        Scene scene{d, capacity, ni, nx, workspace, tasks};
        Arena arena{nullptr};
        int *wi;
        double *wx;
        layout(arena, scene, wi, wx);
        workspace += (arena.used + 7) & ~size_t(7);
        const size_t worker_slots = static_cast<size_t>(d.workflows) * d.resources;
        ni += ints_in(d) + 2 * d.workflows + worker_slots;
        nx += doubles_in(d, d.resources) + 2 * d.tasks + d.workflows + worker_slots;
        tasks += d.tasks;
        scenes.push_back(scene);
    }
    Buffer<Scene> desc;
    Buffer<int> ii, flags, dest;
    Buffer<double> xx, fit, clocks;
    Buffer<char> mem;
    CHECK(desc.allocate(n));
    CHECK(ii.allocate(ni));
    CHECK(xx.allocate(nx));
    CHECK(mem.allocate(workspace));
    CHECK(flags.allocate(4 * n));
    CHECK(fit.allocate(n));
    CHECK(dest.allocate(tasks));
    CHECK(clocks.allocate(3 * tasks));
    CHECK(FOG_RUNTIME(Memcpy)(desc.ptr, scenes.data(), n * sizeof(Scene), FOG_RUNTIME(MemcpyHostToDevice)));
    CHECK(FOG_RUNTIME(Memcpy)(ii.ptr, ints, ni * sizeof(int), FOG_RUNTIME(MemcpyHostToDevice)));
    CHECK(FOG_RUNTIME(Memcpy)(xx.ptr, values, nx * sizeof(double), FOG_RUNTIME(MemcpyHostToDevice)));
    CHECK(FOG_RUNTIME(Memset)(mem.ptr, 0, workspace));
    Event begin, end;
    CHECK(FOG_RUNTIME(EventCreate)(&begin.handle));
    CHECK(FOG_RUNTIME(EventCreate)(&end.handle));
    CHECK(FOG_RUNTIME(EventRecord)(begin.handle));
    run<<<n, width>>>(desc.ptr, ii.ptr, xx.ptr, mem.ptr, flags.ptr, fit.ptr, dest.ptr, clocks.ptr);
    CHECK(FOG_RUNTIME(GetLastError)());
    CHECK(FOG_RUNTIME(EventRecord)(end.handle));
    CHECK(FOG_RUNTIME(EventSynchronize)(end.handle));
    CHECK(FOG_RUNTIME(EventElapsedTime)(kernel_ms, begin.handle, end.handle));
    CHECK(FOG_RUNTIME(Memcpy)(stats, flags.ptr, 4 * n * sizeof(int), FOG_RUNTIME(MemcpyDeviceToHost)));
    CHECK(FOG_RUNTIME(Memcpy)(scores, fit.ptr, n * sizeof(double), FOG_RUNTIME(MemcpyDeviceToHost)));
    CHECK(FOG_RUNTIME(Memcpy)(routes, dest.ptr, tasks * sizeof(int), FOG_RUNTIME(MemcpyDeviceToHost)));
    CHECK(FOG_RUNTIME(Memcpy)(times, clocks.ptr, 3 * tasks * sizeof(double),
                              FOG_RUNTIME(MemcpyDeviceToHost)));
    return nullptr;
} catch (const std::bad_alloc &) {
    return "insufficient host memory for SlackRouting batch";
} catch (const std::length_error &) {
    return "SlackRouting batch exceeds allocation limit";
}
} // namespace slack
