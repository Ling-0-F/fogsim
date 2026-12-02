#pragma once
#define FOG_GPU 1
#include "fitness_core.hpp"
#include <algorithm>
#include <numeric>
#include <vector>
#include <new>
#include <stdexcept>
using namespace fitness;

template <class T> struct Buffer {
    T *ptr = nullptr;
    ~Buffer() {
        if (ptr)
            FOG_RUNTIME(Free)(ptr);
    }
    FOG_RUNTIME(Error_t) allocate(size_t n) {
        return FOG_RUNTIME(Malloc)(reinterpret_cast<void **>(&ptr), n * sizeof(T));
    }
};
struct Event {
    FOG_RUNTIME(Event_t) handle = nullptr;
    ~Event() {
        if (handle)
            FOG_RUNTIME(EventDestroy)(handle);
    }
};
#define CHECK(call)                                                                                          \
    do {                                                                                                     \
        auto error = (call);                                                                                 \
        if (error != FOG_RUNTIME(Success))                                                                   \
            return FOG_RUNTIME(GetErrorString)(error);                                                       \
    } while (0)

__global__ void generation(Shape d, const int *input_i, const double *input_d, int *work_i, double *work_d,
                           int *status, double *scores, int columns, bool precompute, int trace_count,
                           int stage_capacity, const int *ranks) {
    int p = input_i[ints_in(d) + blockIdx.x];
    __shared__ Scratch scratch;
    __shared__ Program programs[2];
    Input a = input(d, input_i, input_d, columns);
    for (int k = lane(); k < 2; k += lanes()) {
        int i = 2 * p + k;
        decode_program(a.code + a.programs[i], a.programs[i + 1] - a.programs[i], programs[k]);
        if (!precompute)
            programs[k].static_route = false;
    }
    barrier();
    a.decoded = programs;
    a.option_ranks = ranks;
    simulate(p, d, a, state(d, p, work_i, work_d, trace_count, stage_capacity), scratch, status, scores);
}

// Candidate scores with only PT/UT/DT are independent of event history.
__global__ void static_routes(Shape d, const int *ii, const double *xx, int *wi, int cols,
                              int stage_capacity, const int *ranks) {
    constexpr int chunk = 16;
    const int p = ii[ints_in(d) + d.policies + d.workflows + blockIdx.x];
    Input a = input(d, ii, xx, cols);
    a.option_ranks = ranks;
    const int program = 2 * p + 1;
    __shared__ Program compiled;
    __shared__ int picks[128];
    __shared__ double scores[128];
    if (!lane())
        decode_program(a.code + a.programs[program], a.programs[program + 1] - a.programs[program], compiled);
    barrier();
    int *routes = wi + static_cast<size_t>(p) * ints_per_policy(d, stage_capacity) + d.workflows +
                  d.tasks; // State::route
    for (int t = blockIdx.y * chunk; t < d.tasks && t < (blockIdx.y + 1) * chunk; ++t) {
        int best = -1;
        double best_value = 0.;
        for (int col = lane(); col < cols; col += lanes()) {
            const int r = cols == d.resources ? col : (col ? d.mobiles + col - 1 : a.owner[a.workflow[t]]);
            const size_t cell = option_cell(t, r, d, a);
            if (a.processing[cell] <= 0.)
                continue;
            double values[26];
            values[PT] = a.processing[cell];
            values[UT] = a.upload[cell];
            values[DT] = a.download[cell];
            for (int i = 0; i < compiled.size; ++i) {
                auto ins = compiled.instructions[i];
                values[ins.dest] = apply_op(ins.op, values[ins.lhs], values[ins.rhs]);
            }
            double x = values[compiled.result];
            int cmp = compare_double(x, best_value);
            if (best < 0 || cmp < 0 || (cmp == 0 && earlier_option(t, r, best, d, a))) {
                best = r;
                best_value = x;
            }
        }
        picks[lane()] = best;
        scores[lane()] = best_value;
        barrier();
        if (!lane()) {
            for (int i = 1; i < lanes(); ++i) {
                int r = picks[i];
                int cmp = compare_double(scores[i], best_value);
                if (r >= 0 && (best < 0 || cmp < 0 || (cmp == 0 && earlier_option(t, r, best, d, a)))) {
                    best = r;
                    best_value = scores[i];
                }
            }
            routes[t] = best;
        }
        barrier();
    }
}
// The staging heap is drained before every event. Release stages one arrival
// per root. Finish stages at most its out-degree plus one queued start.
inline int staging_capacity(Shape d, const int *ii) {
    const int *first = ii + d.tasks + d.workflows;
    const int *parents = first + d.workflows + 1;
    const int *children = parents + d.tasks;
    int limit = 1;
    for (int w = 0; w < d.workflows; ++w) {
        int roots = 0;
        for (int t = first[w]; t < first[w + 1]; ++t) {
            roots += parents[t] == 0;
            limit = std::max(limit, 1 + children[t + 1] - children[t]);
        }
        limit = std::max(limit, roots);
    }
    return limit;
}
// Start expensive programs early to limit the final partially occupied wave.
inline std::vector<int> policy_order(Shape d, const int *input_i) {
    const int *offsets = input_i + ints_in(d) - d.words - (2 * d.policies + 1);
    const int *code = offsets + 2 * d.policies + 1;
    std::vector<int> order(d.policies), cost(d.policies);
    std::iota(order.begin(), order.end(), 0);
    for (int p = 0; p < d.policies; ++p) {
        for (int pos = offsets[2 * p]; pos < offsets[2 * p + 2]; ++pos) {
            int weight = pos < offsets[2 * p + 1] ? 1 : 8;
            cost[p] += weight * (code[pos] == Divide ? 12 : 1);
        }
    }
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return cost[a] > cost[b]; });
    return order;
}
inline std::vector<int> release_heap(Shape d, const int *owners, const double *release) {
    std::vector<int> order(d.workflows), heap;
    std::iota(order.begin(), order.end(), 0);
    auto earlier = [&](int a, int b) { return release[a] != release[b] ? release[a] < release[b] : a < b; };
    std::sort(order.begin(), order.end(),
              [&](int a, int b) { return owners[a] != owners[b] ? owners[a] < owners[b] : earlier(a, b); });
    heap.reserve(d.workflows);
    for (int w : order) {
        int k = static_cast<int>(heap.size());
        heap.push_back(0);
        while (k > 0) {
            int parent = (k - 1) >> 1;
            if (!earlier(w, heap[parent] >> 2))
                break;
            heap[k] = heap[parent];
            k = parent;
        }
        heap[k] = event(w, Release);
    }
    return heap;
}
extern "C" const char *full_fitness_ranked(Shape d, const int *input_i, const double *input_d, int *status,
                                       double *scores, int trace_count, int *routes, double *times,
                                       int workers, float *kernel_ms, int columns, const int *ranks) try {
    if (columns != d.resources && columns != d.resources - d.mobiles + 1)
        return "invalid option column count";
    if (trace_count < 0 || trace_count > d.policies)
        return "invalid GPU trace dimensions";
    if (workers < 1 || workers > 128)
        return "invalid GPU block width";
    const int stage_capacity = staging_capacity(d, input_i);
    Buffer<int> ii, wi, flags, rank_table;
    if (ranks) {
        size_t cells = static_cast<size_t>(d.tasks) * columns;
        CHECK(rank_table.allocate(cells));
        CHECK(FOG_RUNTIME(Memcpy)(rank_table.ptr, ranks, cells * sizeof(int), FOG_RUNTIME(MemcpyHostToDevice)));
    }
    Buffer<double> xx, wx, values;
    CHECK(ii.allocate(ints_in(d) + 2 * d.policies + d.workflows));
    CHECK(xx.allocate(doubles_in(d, columns)));
    CHECK(wi.allocate(static_cast<size_t>(d.policies) * ints_per_policy(d, stage_capacity)));
    CHECK(wx.allocate(workspace_doubles(d, d.policies, trace_count)));
    CHECK(flags.allocate(d.policies));
    CHECK(values.allocate(d.policies));
    CHECK(FOG_RUNTIME(Memcpy)(ii.ptr, input_i, ints_in(d) * sizeof(int), FOG_RUNTIME(MemcpyHostToDevice)));
    auto order = policy_order(d, input_i);
    CHECK(FOG_RUNTIME(Memcpy)(ii.ptr + ints_in(d), order.data(), d.policies * sizeof(int),
                              FOG_RUNTIME(MemcpyHostToDevice)));
    auto initial = release_heap(d, input_i + d.tasks, input_d);
    CHECK(FOG_RUNTIME(Memcpy)(ii.ptr + ints_in(d) + d.policies, initial.data(), initial.size() * sizeof(int),
                              FOG_RUNTIME(MemcpyHostToDevice)));
    CHECK(FOG_RUNTIME(Memcpy)(xx.ptr, input_d, doubles_in(d, columns) * sizeof(double),
                              FOG_RUNTIME(MemcpyHostToDevice)));
    std::vector<int> fixed;
    const int *offsets = input_i + ints_in(d) - d.words - 2 * d.policies - 1;
    const int *code = offsets + 2 * d.policies + 1;
    if (columns >= 96 && d.tasks >= 2048 && d.tasks <= 16 * 65535 && d.policies >= 128) {
        for (int p = 0; p < d.policies; ++p) {
            Program program;
            int start = offsets[2 * p + 1], stop = offsets[2 * p + 2];
            decode_program(code + start, stop - start, program);
            if (program.static_route)
                fixed.push_back(p);
        }
    }
    if (!fixed.empty())
        CHECK(FOG_RUNTIME(Memcpy)(ii.ptr + ints_in(d) + d.policies + d.workflows, fixed.data(),
                                  fixed.size() * sizeof(int), FOG_RUNTIME(MemcpyHostToDevice)));
    Event begin, end;
    CHECK(FOG_RUNTIME(EventCreate)(&begin.handle));
    CHECK(FOG_RUNTIME(EventCreate)(&end.handle));
    CHECK(FOG_RUNTIME(EventRecord)(begin.handle));
    if (!fixed.empty()) {
        dim3 grid(fixed.size(), (d.tasks + 15) / 16);
        static_routes<<<grid, workers>>>(d, ii.ptr, xx.ptr, wi.ptr, columns, stage_capacity, rank_table.ptr);
        CHECK(FOG_RUNTIME(GetLastError)());
    }
    generation<<<d.policies, workers>>>(d, ii.ptr, xx.ptr, wi.ptr, wx.ptr, flags.ptr, values.ptr, columns,
                                        !fixed.empty(), trace_count, stage_capacity, rank_table.ptr);
    CHECK(FOG_RUNTIME(GetLastError)());
    CHECK(FOG_RUNTIME(EventRecord)(end.handle));
    CHECK(FOG_RUNTIME(EventSynchronize)(end.handle));
    CHECK(FOG_RUNTIME(EventElapsedTime)(kernel_ms, begin.handle, end.handle));
    CHECK(FOG_RUNTIME(Memcpy)(status, flags.ptr, d.policies * sizeof(int), FOG_RUNTIME(MemcpyDeviceToHost)));
    CHECK(FOG_RUNTIME(Memcpy)(scores, values.ptr, d.policies * sizeof(double),
                              FOG_RUNTIME(MemcpyDeviceToHost)));
    for (int p = 0; p < trace_count; ++p) {
        State memory = state(d, p, wi.ptr, wx.ptr, trace_count, stage_capacity);
        CHECK(FOG_RUNTIME(Memcpy)(routes + static_cast<size_t>(p) * d.tasks, memory.route,
                                  d.tasks * sizeof(int), FOG_RUNTIME(MemcpyDeviceToHost)));
        CHECK(FOG_RUNTIME(Memcpy)(times + static_cast<size_t>(p) * 5 * d.tasks, memory.sent,
                                  5 * d.tasks * sizeof(double), FOG_RUNTIME(MemcpyDeviceToHost)));
    }
    return nullptr;
} catch (const std::bad_alloc &) {
    return "insufficient host memory for GPU input preparation";
} catch (const std::length_error &) {
    return "GPU input dimensions exceed the host allocation limit";
}

extern "C" const char *full_fitness_v2(Shape d, const int *input_i, const double *input_d, int *status,
                                       double *scores, int trace_count, int *routes, double *times,
                                       int workers, float *kernel_ms, int columns) {
    return full_fitness_ranked(d, input_i, input_d, status, scores, trace_count, routes, times, workers,
                               kernel_ms, columns, nullptr);
}

extern "C" const char *full_fitness(Shape d, const int *input_i, const double *input_d, int *status,
                                    double *scores, int trace_count, int *routes, double *times, int workers,
                                    float *kernel_ms) {
    return full_fitness_v2(d, input_i, input_d, status, scores, trace_count, routes, times, workers,
                           kernel_ms, d.resources);
}

struct Scenario {
    Shape shape;
    int columns, stage_capacity;
    size_t input_i, input_d, work_i, work_d;
};

__global__ void independent_tests(const Scenario *scenarios, const int *ii, const double *xx, int *wi,
                                  double *wx, int *flags, double *scores) {
    const int j = blockIdx.x;
    Scenario scene = scenarios[j];
    Shape d = scene.shape;
    __shared__ Scratch scratch;
    __shared__ Program programs[2];
    Input a = input(d, ii + scene.input_i, xx + scene.input_d, scene.columns);
    for (int k = lane(); k < 2; k += lanes()) {
        decode_program(a.code + a.programs[k], a.programs[k + 1] - a.programs[k], programs[k]);
        programs[k].static_route = false;
    }
    barrier();
    a.decoded = programs;
    simulate(0, d, a, state(d, 0, wi + scene.work_i, wx + scene.work_d, 0, scene.stage_capacity), scratch,
             flags + j, scores + j);
}

// Each test has its own input, queues and event clock. This batches independent
// held-out streams after champion selection and returns scores in caller order.
extern "C" const char *full_fitness_many(int n, const Shape *shapes, const int *columns,
                                         const int *const *inputs, const double *const *options, int *status,
                                         double *scores, int workers, float *kernel_ms) try {
    if (n < 1 || workers < 1 || workers > 128)
        return "invalid GPU test batch size or width";
    std::vector<Scenario> scenes;
    size_t ni = 0, nx = 0, wi_count = 0, wx_count = 0;
    for (int j = 0; j < n; ++j) {
        const Shape d = shapes[j];
        if (d.policies != 1 || (columns[j] != d.resources && columns[j] != d.resources - d.mobiles + 1))
            return "GPU test batch requires one policy per valid instance";
        const int cap = staging_capacity(d, inputs[j]);
        scenes.push_back({d, columns[j], cap, ni, nx, wi_count, wx_count});
        ni += ints_in(d) + 1 + d.workflows;
        nx += doubles_in(d, columns[j]);
        wi_count += ints_per_policy(d, cap);
        wx_count += workspace_doubles(d, 1, 0);
    }
    Buffer<Scenario> desc;
    Buffer<int> ii, wi, flags;
    Buffer<double> xx, wx, values;
    CHECK(desc.allocate(n));
    CHECK(ii.allocate(ni));
    CHECK(xx.allocate(nx));
    CHECK(wi.allocate(wi_count));
    CHECK(wx.allocate(wx_count));
    CHECK(flags.allocate(n));
    CHECK(values.allocate(n));
    CHECK(
        FOG_RUNTIME(Memcpy)(desc.ptr, scenes.data(), n * sizeof(Scenario), FOG_RUNTIME(MemcpyHostToDevice)));
    for (int j = 0; j < n; ++j) {
        const auto &scene = scenes[j];
        const Shape d = scene.shape;
        int *dest = ii.ptr + scene.input_i;
        auto heap = release_heap(d, inputs[j] + d.tasks, options[j]);
        CHECK(
            FOG_RUNTIME(Memcpy)(dest, inputs[j], ints_in(d) * sizeof(int), FOG_RUNTIME(MemcpyHostToDevice)));
        CHECK(FOG_RUNTIME(Memcpy)(dest + ints_in(d) + 1, heap.data(), d.workflows * sizeof(int),
                                  FOG_RUNTIME(MemcpyHostToDevice)));
        CHECK(FOG_RUNTIME(Memcpy)(xx.ptr + scene.input_d, options[j],
                                  doubles_in(d, scene.columns) * sizeof(double),
                                  FOG_RUNTIME(MemcpyHostToDevice)));
    }
    Event begin, end;
    CHECK(FOG_RUNTIME(EventCreate)(&begin.handle));
    CHECK(FOG_RUNTIME(EventCreate)(&end.handle));
    CHECK(FOG_RUNTIME(EventRecord)(begin.handle));
    independent_tests<<<n, workers>>>(desc.ptr, ii.ptr, xx.ptr, wi.ptr, wx.ptr, flags.ptr, values.ptr);
    CHECK(FOG_RUNTIME(GetLastError)());
    CHECK(FOG_RUNTIME(EventRecord)(end.handle));
    CHECK(FOG_RUNTIME(EventSynchronize)(end.handle));
    CHECK(FOG_RUNTIME(EventElapsedTime)(kernel_ms, begin.handle, end.handle));
    CHECK(FOG_RUNTIME(Memcpy)(status, flags.ptr, n * sizeof(int), FOG_RUNTIME(MemcpyDeviceToHost)));
    CHECK(FOG_RUNTIME(Memcpy)(scores, values.ptr, n * sizeof(double), FOG_RUNTIME(MemcpyDeviceToHost)));
    return nullptr;
} catch (const std::bad_alloc &) {
    return "insufficient host memory for GPU test batch";
} catch (const std::length_error &) {
    return "GPU test batch exceeds the host allocation limit";
}

#include "slack_device.hpp"
