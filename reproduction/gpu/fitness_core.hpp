#pragma once
#include <cstddef>
#include <cstdint>

#ifdef FOG_GPU
#define FOG_HD __host__ __device__ inline
#else
#define FOG_HD inline
#endif

#include "binary64_divide.hpp"

namespace fitness {
struct Shape {
    int tasks, resources, workflows, mobiles, edges, warmup, policies, words;
};
struct Instruction {
    unsigned char op, lhs, rhs, dest;
};
struct Program {
    int size, result, resource_dependent;
    bool static_route;
    Instruction instructions[127];
};
struct Input {
    const Program *decoded;
    int columns;
    const int *workflow, *owner, *first, *parents, *child_offsets, *children, *numeric, *programs, *code;
    const int *initial_heap, *option_ranks = nullptr, *release_ids = nullptr;
    const double *release, *upload, *processing, *download, *literals;
};
struct State {
    int *remaining, *degree, *route, *next, *heap, *stage, *list, *head, *tail, *queued, *pending;
    double *sent, *arrival, *start, *computed, *finish, *available, *waiting_work, *waiting_total;
};
struct Scratch {
    int heap_size, stage_size;
    // The event-controller lane publishes these values to the whole block after barriers.
    volatile int event, count, chosen, events, error;
    double now;
    int picks[128];
    double scores[128];
};

FOG_HD int lane() {
#if defined(__MUSA_ARCH__) || defined(__CUDA_ARCH__)
    return threadIdx.x;
#else
    return 0;
#endif
}
FOG_HD int lanes() {
#if defined(__MUSA_ARCH__) || defined(__CUDA_ARCH__)
    return blockDim.x;
#else
    return 1;
#endif
}
FOG_HD void barrier() {
#if defined(__MUSA_ARCH__) || defined(__CUDA_ARCH__)
    __syncthreads();
#endif
}
FOG_HD int ints_in(Shape d) {
    return 3 * d.tasks + 2 * d.workflows + 2 + d.edges + d.resources + 2 * d.policies + 1 + d.words;
}
FOG_HD size_t doubles_in(Shape d, int columns) {
    return d.workflows + static_cast<size_t>(3) * columns * d.tasks + d.words;
}
FOG_HD int ints_per_policy(Shape d, int stage_capacity) {
    return d.workflows + 4 * d.tasks + (d.tasks + d.workflows + 2) + stage_capacity + 4 * d.resources;
}
FOG_HD size_t workspace_doubles(Shape d, int policies, int trace_count) {
    return static_cast<size_t>(policies) * (3 * d.tasks + 3 * d.resources) +
           static_cast<size_t>(trace_count) * 2 * d.tasks;
}
FOG_HD Input input(Shape d, const int *i, const double *x, int columns) {
    Input a;
    a.initial_heap = i + ints_in(d) + d.policies;
    a.decoded = nullptr;
    a.columns = columns;
    a.workflow = i;
    i += d.tasks;
    a.owner = i;
    i += d.workflows;
    a.first = i;
    i += d.workflows + 1;
    a.parents = i;
    i += d.tasks;
    a.child_offsets = i;
    i += d.tasks + 1;
    a.children = i;
    i += d.edges;
    a.numeric = i;
    i += d.resources;
    a.programs = i;
    i += 2 * d.policies + 1;
    a.code = i;
    const size_t cells = static_cast<size_t>(d.tasks) * columns;
    a.release = x;
    x += d.workflows;
    a.upload = x;
    x += cells;
    a.processing = x;
    x += cells;
    a.download = x;
    x += cells;
    a.literals = x;
    return a;
}
FOG_HD State state(Shape d, int p, int *ints, double *values, int trace_count, int stage_capacity) {
    int *i = ints + static_cast<size_t>(p) * ints_per_policy(d, stage_capacity);
    double *x = values + workspace_doubles(d, p, p < trace_count ? p : trace_count);
    const int heap_capacity = d.tasks + d.workflows + 2;
    State s;
    s.remaining = i;
    i += d.workflows;
    s.degree = i;
    i += d.tasks;
    s.route = i;
    i += d.tasks;
    s.next = i;
    i += d.tasks;
    s.heap = i;
    i += heap_capacity;
    s.stage = i;
    i += stage_capacity;
    s.list = i;
    i += d.tasks;
    s.head = i;
    i += d.resources;
    s.tail = i;
    i += d.resources;
    s.queued = i;
    i += d.resources;
    s.pending = i;
    s.sent = p < trace_count ? x : nullptr;
    if (s.sent)
        x += d.tasks;
    s.arrival = x;
    x += d.tasks;
    s.start = x;
    x += d.tasks;
    s.computed = p < trace_count ? x : nullptr;
    if (s.computed)
        x += d.tasks;
    s.finish = x;
    x += d.tasks;
    s.available = x;
    x += d.resources;
    s.waiting_work = x;
    x += d.resources;
    s.waiting_total = x;
    return s;
}
FOG_HD double maximum(double a, double b) { return a > b ? a : b; }
FOG_HD int compare_double(double a, double b) {
    if (a < b)
        return -1;
    if (a > b)
        return 1;
    if (__builtin_isnan(a))
        return __builtin_isnan(b) ? 0 : 1;
    if (__builtin_isnan(b))
        return -1;
    if (a == 0. && b == 0.) {
        union Bits {
            double value;
            std::int64_t bits;
        } x, y;
        x.value = a;
        y.value = b;
        return x.bits < y.bits ? -1 : (x.bits > y.bits ? 1 : 0);
    }
    return 0;
}

enum EventKind { Release, Start, Arrival, Finish };
FOG_HD int event(int index, EventKind kind) { return (index << 2) | kind; }
FOG_HD double event_time(int ev, Input a, State s) {
    const int i = ev >> 2;
    switch (ev & 3) {
    case Release:
        return a.release[i];
    case Start:
        return s.start[i];
    case Arrival:
        return s.arrival[i];
    default:
        return s.finish[i];
    }
}
FOG_HD int compare_event(int aev, int bev, Shape d, Input a, State s) {
    const double x = event_time(aev, a, s), y = event_time(bev, a, s);
    if (x != y)
        return x < y ? -1 : 1;
    const int ka = aev & 3, kb = bev & 3, ia = aev >> 2, ib = bev >> 2;
    if (ka != kb)
        return ka < kb ? -1 : 1;
    if (ka == Release)
        return (a.release_ids ? a.release_ids[ia] <= a.release_ids[ib] : ia <= ib) ? -1 : 1;
    if (ka == Finish) {
        const int ra = s.route[ia], rb = s.route[ib];
        if ((ra < d.mobiles) != (rb < d.mobiles))
            return ra < d.mobiles ? -1 : 1;
        if (ra < d.mobiles)
            return a.numeric[a.owner[a.workflow[ia]]] < a.numeric[a.owner[a.workflow[ib]]] ? -1 : 1;
        return a.numeric[ra] < a.numeric[rb] ? -1 : 1;
    }
    return 0;
}
FOG_HD void push(int ev, int *heap, int &size, Shape d, Input a, State s) {
    int k = size++;
    while (k > 0) {
        const int parent = (k - 1) >> 1;
        if (compare_event(ev, heap[parent], d, a, s) >= 0)
            break;
        heap[k] = heap[parent];
        k = parent;
    }
    heap[k] = ev;
}
FOG_HD int pop(int *heap, int &size, Shape d, Input a, State s) {
    const int result = heap[0], last = heap[--size];
    if (size) {
        int k = 0;
        while (k < (size >> 1)) {
            int child = 2 * k + 1;
            if (child + 1 < size && compare_event(heap[child], heap[child + 1], d, a, s) > 0)
                ++child;
            if (compare_event(last, heap[child], d, a, s) <= 0)
                break;
            heap[k] = heap[child];
            k = child;
        }
        heap[k] = last;
    }
    return result;
}
FOG_HD void merge(Shape d, Input a, State s, Scratch &c) {
    while (c.stage_size)
        push(pop(s.stage, c.stage_size, d, a, s), s.heap, c.heap_size, d, a, s);
}

enum Op {
    PT,
    UT,
    DT,
    NIQ,
    WIQ,
    TTIQ,
    MRT,
    TIS,
    TWT,
    NTR,
    Literal,
    Add,
    Subtract,
    Multiply,
    Divide,
    Min,
    Max
};
FOG_HD void decode_program(const int *code, int length, Program &program) {
    program.static_route = false;
    program.resource_dependent = 1;
    program.size = -1;
    if (length < 1 || length > 255)
        return;
    int slots[16], used = 0, n = 0;
    bool uses_resource = false, fixed = true;
    for (int i = 0; i < length; ++i) {
        int op = code[i];
        if (op >= PT && op < Literal) {
            if (used == 16)
                return;
            slots[used++] = op;
            fixed &= op <= DT;
            if (op <= MRT)
                uses_resource = true;
        } else if (op > Literal && op <= Max && used >= 2) {
            int right = slots[--used], left = slots[used - 1], dest = 10 + used - 1;
            program.instructions[n++] = {static_cast<unsigned char>(op), static_cast<unsigned char>(left),
                                         static_cast<unsigned char>(right), static_cast<unsigned char>(dest)};
            slots[used - 1] = dest;
        } else
            return;
    }
    if (used == 1) {
        program.size = n;
        program.result = slots[0];
        program.static_route = fixed;
        program.resource_dependent = uses_resource;
    }
}
FOG_HD size_t option_cell(int t, int r, Shape d, Input a) {
    const int col = a.columns == d.resources ? r : (r < d.mobiles ? 0 : r - d.mobiles + 1);
    return static_cast<size_t>(t) * a.columns + col;
}
FOG_HD bool earlier_option(int task, int r, int other, Shape d, Input a) {
    if (a.option_ranks)
        return a.option_ranks[option_cell(task, r, d, a)] < a.option_ranks[option_cell(task, other, d, a)];
    return r < other;
}
FOG_HD double apply_op(int op, double x, double b) {
    switch (op) {
    case Add:
        x += b;
        break;
    case Subtract:
        x -= b;
        break;
    case Multiply:
        x *= b;
        break;
    case Divide:
#ifdef __MUSA_ARCH__
        x = divide_round_nearest(x, b);
#elif defined(__CUDA_ARCH__)
        x = b == 0. ? 1. : __ddiv_rn(x, b);
#else
        x = b == 0. ? 1. : x / b;
#endif
        break;
    case Min:
        x = x < b ? x : b;
        break;
    default:
        x = b < x ? x : b;
    }
    return x;
}
FOG_HD double score(int t, int r, bool routing, int p, Shape d, Input a, State s, double now) {
    double stack[16];
    int used = 0;
    int program = 2 * p + static_cast<int>(routing), w = a.workflow[t];
    const size_t cell = option_cell(t, r, d, a);
    const Program *compiled = a.decoded ? a.decoded + static_cast<int>(routing) : nullptr;
    if (compiled && compiled->size >= 0) {
        double values[26];
        values[PT] = a.processing[cell];
        values[UT] = a.upload[cell];
        values[DT] = a.download[cell];
        values[NIQ] = s.queued[r];
        values[WIQ] = s.waiting_work[r];
        values[TTIQ] = s.waiting_total[r];
        values[MRT] = s.available[r];
        values[TIS] = now - a.release[w];
        values[TWT] = now - (routing ? (a.parents[t] ? 0. : a.release[w]) : s.arrival[t]);
        values[NTR] = s.remaining[w];
        for (int j = 0; j < compiled->size; ++j) {
            auto ins = compiled->instructions[j];
            values[ins.dest] = apply_op(ins.op, values[ins.lhs], values[ins.rhs]);
        }
        return values[compiled->result];
    }
    for (int i = a.programs[program]; i < a.programs[program + 1]; ++i) {
        int op = a.code[i];
        if (op <= Literal) {
            double x;
            switch (op) {
            case PT:
                x = a.processing[cell];
                break;
            case UT:
                x = a.upload[cell];
                break;
            case DT:
                x = a.download[cell];
                break;
            case NIQ:
                x = s.queued[r];
                break;
            case WIQ:
                x = s.waiting_work[r];
                break;
            case TTIQ:
                x = s.waiting_total[r];
                break;
            case MRT:
                x = s.available[r];
                break;
            case TIS:
                x = now - a.release[w];
                break;
            case TWT:
                x = now - (routing ? (a.parents[t] ? 0. : a.release[w]) : s.arrival[t]);
                break;
            case NTR:
                x = s.remaining[w];
                break;
            default:
                x = a.literals[i];
            }
            stack[used++] = x;
        } else {
            double b = stack[--used], x = stack[used - 1];
            x = apply_op(op, x, b);
            stack[used - 1] = x;
        }
    }
    return stack[0];
}
FOG_HD bool better(int j, double x, int other, double y, bool routing, Input a, State s, int item, Shape d) {
    if (other < 0)
        return true;
    int cmp = compare_double(x, y);
    if (cmp)
        return cmp < 0;
    if (routing)
        return earlier_option(item, j, other, d, a);
    int wi = a.workflow[s.list[j]], wo = a.workflow[s.list[other]];
    if (a.release[wi] != a.release[wo])
        return a.release[wi] < a.release[wo];
    if (a.owner[wi] != a.owner[wo])
        return a.owner[wi] < a.owner[wo];
    if (wi != wo)
        return wi < wo;
    return j < other;
}
FOG_HD int choose(int item, int count, bool routing, int p, Shape d, Input a, State s, Scratch &c) {
    if (!routing && count == 1)
        return 0;
    if (routing && !a.option_ranks && a.decoded && !a.decoded[1].resource_dependent) {
        if (!lane()) {
            c.chosen = -1;
            for (int col = 0; col < count; ++col) {
                int r =
                    a.columns == d.resources ? col : (col ? d.mobiles + col - 1 : a.owner[a.workflow[item]]);
                if (a.processing[option_cell(item, r, d, a)] > 0.) {
                    c.chosen = r;
                    break;
                }
            }
        }
        barrier();
        return c.chosen;
    }
    int best = -1;
    double value = 0.;
    for (int j = lane(); j < count; j += lanes()) {
        const int t = routing ? item : s.list[j];
        int r = routing ? j : item;
        if (routing && a.columns != d.resources)
            r = j == 0 ? a.owner[a.workflow[t]] : d.mobiles + j - 1;
        const int candidate = routing ? r : j;
        if (routing && a.processing[option_cell(t, r, d, a)] <= 0.)
            continue;
        double x = score(t, r, routing, p, d, a, s, c.now);
        if (better(candidate, x, best, value, routing, a, s, item, d)) {
            best = candidate;
            value = x;
        }
    }
#if defined(__CUDA_ARCH__) && !defined(__MUSA_ARCH__)
    // In a complete CUDA warp, the comparator defines a total order on candidate IDs.
    if (lanes() % 32 == 0) {
        constexpr unsigned mask = 0xffffffffu;
        const int local_lane = lane() % 32;
        for (int offset = 16; offset > 0; offset /= 2) {
            int candidate = __shfl_down_sync(mask, best, offset);
            double candidate_value = __shfl_down_sync(mask, value, offset);
            if (local_lane + offset < 32 && candidate >= 0 &&
                better(candidate, candidate_value, best, value, routing, a, s, item, d)) {
                best = candidate;
                value = candidate_value;
            }
        }
        if (lanes() == 32) {
            int chosen = __shfl_sync(mask, best, 0);
            __syncwarp(mask);
            return chosen;
        }
        if (local_lane == 0) {
            c.picks[lane() / 32] = best;
            c.scores[lane() / 32] = value;
        }
        barrier();
        if (!lane()) {
            for (int w = 1; w < lanes() / 32; ++w) {
                int candidate = c.picks[w];
                if (candidate >= 0 && better(candidate, c.scores[w], best, value, routing, a, s, item, d)) {
                    best = candidate;
                    value = c.scores[w];
                }
            }
            c.chosen = best;
        }
        barrier();
        return c.chosen;
    }
#endif
    c.picks[lane()] = best;
    c.scores[lane()] = value;
    barrier();
    // Each group reduces a contiguous range, retaining the original stable tie order.
    constexpr int group = 8;
    if (lane() % group == 0) {
        for (int j = lane() + 1; j < lanes() && j < lane() + group; ++j) {
            int candidate = c.picks[j];
            if (candidate >= 0 && better(candidate, c.scores[j], best, value, routing, a, s, item, d)) {
                best = candidate;
                value = c.scores[j];
            }
        }
        c.picks[lane()] = best;
        c.scores[lane()] = value;
    }
    barrier();
    if (!lane()) {
        for (int j = group; j < lanes(); j += group) {
            int candidate = c.picks[j];
            if (candidate >= 0 && better(candidate, c.scores[j], best, value, routing, a, s, item, d)) {
                best = candidate;
                value = c.scores[j];
            }
        }
        c.chosen = best;
    }
    barrier();
    return c.chosen;
}
FOG_HD void reserve(int t, int r, Shape d, Input a, State s, Scratch &c) {
    const size_t cell = option_cell(t, r, d, a);
    double at = maximum(c.now, maximum(s.arrival[t], s.available[r]));
    s.start[t] = at;
    const double computed = at + a.processing[cell];
    if (s.computed)
        s.computed[t] = computed;
    s.finish[t] = computed + a.download[cell];
    if (!__builtin_isfinite(s.finish[t]) || s.finish[t] <= at)
        c.error = 1;
    s.pending[r] = 1;
    push(event(t, Start), s.stage, c.stage_size, d, a, s);
}
FOG_HD void queue_sums(int t, int r, bool add, Shape d, Input a, State s) {
    if (r >= d.mobiles && s.queued[r] == 0) {
        s.waiting_work[r] = 0.;
        s.waiting_total[r] = 0.;
        return;
    }
    size_t cell = option_cell(t, r, d, a);
    double work = a.processing[cell], total = (work + a.upload[cell]) + a.download[cell];
    if (add) {
        s.waiting_work[r] += work;
        s.waiting_total[r] += total;
    } else {
        s.waiting_work[r] -= work;
        s.waiting_total[r] -= total;
    }
}
struct GPController {
    static constexpr bool distributed = false;
};
template <class Controller = GPController>
FOG_HD void simulate(int p, Shape d, Input a, State s, Scratch &c, int *status, double *fitness,
                     Controller policy = {}) {
    for (int t = lane(); t < d.tasks; t += lanes()) {
        s.degree[t] = a.parents[t];
        if (!a.decoded || !a.decoded[1].static_route)
            s.route[t] = -1;
        s.next[t] = -1;
    }
    for (int r = lane(); r < d.resources; r += lanes()) {
        s.head[r] = s.tail[r] = -1;
        s.queued[r] = s.pending[r] = 0;
        s.available[r] = s.waiting_work[r] = s.waiting_total[r] = 0.;
    }
    for (int w = lane(); w < d.workflows; w += lanes())
        s.remaining[w] = a.first[w + 1] - a.first[w];
    for (int i = lane(); i < d.workflows; i += lanes())
        s.heap[i] = a.initial_heap[i];
    if (!lane()) {
        c.heap_size = d.workflows;
        c.stage_size = c.events = c.error = 0;
    }
    barrier();
    while (true) {
        if (!lane()) {
            merge(d, a, s, c);
            c.event = c.heap_size && !c.error ? pop(s.heap, c.heap_size, d, a, s) : -1;
            if (c.event >= 0) {
                c.now = event_time(c.event, a, s);
                ++c.events;
            }
            c.count = 0;
        }
        barrier();
        const int ev = c.event;
        if (ev < 0)
            break;
        const int kind = ev & 3, t = ev >> 2;
        if (kind == Arrival && !lane()) {
            int r = s.route[t];
            if (s.available[r] > c.now || s.pending[r]) {
                if (s.head[r] < 0)
                    s.head[r] = t;
                else
                    s.next[s.tail[r]] = t;
                s.tail[r] = t;
                ++s.queued[r];
                queue_sums(t, r, true, d, a, s);
            } else
                reserve(t, r, d, a, s, c);
        }
        if (kind == Start && !lane()) {
            int r = s.route[t];
            s.pending[r] = 0;
            if constexpr (Controller::distributed)
                policy.start(t, r, c.now, s);
            s.available[r] = s.finish[t];
            push(event(t, Finish), s.stage, c.stage_size, d, a, s);
        }
        if (kind == Finish) {
            int r = s.route[t];
            if (!lane()) {
                --s.remaining[a.workflow[t]];
                if constexpr (Controller::distributed)
                    policy.complete(t, r, a, s);
                if (!s.pending[r])
                    for (int j = s.head[r]; j >= 0; j = s.next[j])
                        s.list[c.count++] = j;
            }
            barrier();
            if (c.count) {
                int pos;
                if constexpr (Controller::distributed) {
                    pos = 0;
                    if (!lane())
                        for (int i = 1; i < c.count; ++i)
                            if (policy.tail[s.list[i]] > policy.tail[s.list[pos]])
                                pos = i;
                } else {
                    pos = choose(r, c.count, false, p, d, a, s, c);
                }
                if (!lane()) {
                    int chosen = s.list[pos], prev = pos ? s.list[pos - 1] : -1;
                    if (prev < 0)
                        s.head[r] = s.next[chosen];
                    else
                        s.next[prev] = s.next[chosen];
                    if (s.tail[r] == chosen)
                        s.tail[r] = prev;
                    --s.queued[r];
                    queue_sums(chosen, r, false, d, a, s);
                    reserve(chosen, r, d, a, s, c);
                }
            }
            barrier();
            if (!lane()) {
                c.count = 0;
                for (int j = a.child_offsets[t]; j < a.child_offsets[t + 1]; ++j) {
                    int child = a.children[j];
                    if (--s.degree[child] == 0)
                        s.list[c.count++] = child;
                }
            }
        }
        if (kind == Release && !lane())
            for (int root = a.first[t]; root < a.first[t + 1]; ++root)
                if (!a.parents[root])
                    s.list[c.count++] = root;
        barrier();
        if (kind == Finish || kind == Release) {
            if constexpr (Controller::distributed) {
                if (c.count)
                    policy.dispatch(d, a, s, c);
                if (c.error)
                    break;
            }
            for (int j = 0; j < c.count; ++j) {
                int ready = s.list[j];
                int r = Controller::distributed || (a.decoded && a.decoded[1].static_route)
                            ? s.route[ready]
                            : choose(ready, a.columns, true, p, d, a, s, c);
                if (!lane()) {
                    s.route[ready] = r;
                    if (s.sent)
                        s.sent[ready] = c.now;
                    s.arrival[ready] = c.now + a.upload[option_cell(ready, r, d, a)];
                    push(event(ready, Arrival), s.stage, c.stage_size, d, a, s);
                }
                barrier();
            }
        }
        barrier();
    }
    if (!lane()) {
        double last = 0.;
        for (int w = 0; w < d.workflows; ++w)
            if (s.remaining[w] && !c.error)
                c.error = 2;
        for (int t = a.first[d.warmup]; t < d.tasks; ++t)
            last = maximum(last, s.finish[t]);
        status[p] = c.error ? -c.error : c.events;
        double origin = a.release[d.warmup];
        for (int w = d.warmup + 1; w < d.workflows; ++w)
            if (a.release[w] < origin)
                origin = a.release[w];
        fitness[p] = last - origin;
    }
}
} // namespace fitness
