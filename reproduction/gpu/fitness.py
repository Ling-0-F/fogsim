"""Pack a B04 scenario and evaluate independent rule pairs on the selected GPU."""

from array import array
import ctypes as ct
from functools import lru_cache
import os
from pathlib import Path
from time import perf_counter

from fogsim.instances.identity import resource_identities


OPS = "PT UT DT NIQ WIQ TTIQ MRT TIS TWT NTR literal + - * / Min Max".split()
INT_PTR = ct.POINTER(ct.c_int)
DOUBLE_PTR = ct.POINTER(ct.c_double)


class Shape(ct.Structure):
    _fields_ = [
        (name, ct.c_int) for name in "tasks resources workflows mobiles edges warmup policies words".split()
    ]


def pack_instance(sample, *, compact=True):
    """Keep tasks in B04's workflow order and resources in its numeric priority order."""
    spec = sample.spec
    resources = resource_identities(spec.resources)
    resource_ids = {resource.id: i for i, resource in enumerate(resources)}
    nr, nt, nw = len(resources), sample.tasks, len(spec.workflows)
    nm = sum(r.type == "MOBILE" for r in resources)
    compact = compact and nm > 1 and all(r.type == "MOBILE" for r in resources[:nm])
    columns = nr - nm + 1 if compact else nr
    slot_ids = ({r.id: i + 1 for i, r in enumerate(resources[nm:])} if compact else resource_ids)
    upload, processing, download = (array("d", [0.0]) * (nt * columns) for _ in range(3))
    workflow, owners, first, releases = [], [], [0], []
    ranks = None
    parents = [0] * nt
    children = [[] for _ in range(nt)]
    for wi, item in enumerate(spec.workflows):
        if wi != item.id:
            raise ValueError("Expected contiguous B04 workflow IDs")
        owners.append(resource_ids[item.owner_device_id])
        releases.append(item.release_time)
        if compact:
            slot_ids[item.owner_device_id] = 0
        task_ids = {}
        for task in item.tasks:
            task_ids[task.id] = t = len(workflow)
            workflow.append(wi)
            previous = -1
            ordered = True
            for option in task.options:
                slot = slot_ids.get(option.resource_id)
                if slot is None and compact:
                    # General B04 inputs can allow computing on a peer mobile.
                    return pack_instance(sample, compact=False)
                if slot is None:
                    raise KeyError(option.resource_id)
                ordered = ordered and previous < slot
                previous = slot
                cell = t * columns + slot
                upload[cell] = option.upload_time
                processing[cell] = option.processing_time
                download[cell] = option.download_time
            if not ordered:
                if ranks is None:
                    ranks = array("i", range(columns)) * nt
                for rank, candidate in enumerate(task.options):
                    ranks[t * columns + slot_ids[candidate.resource_id]] = rank
        if compact:
            del slot_ids[item.owner_device_id]
        for parent, child in item.dependencies:
            children[task_ids[parent]].append(task_ids[child])
            parents[task_ids[child]] += 1
        first.append(len(workflow))
    edges, offsets = [], [0]
    for successors in children:
        edges.extend(sorted(successors))
        offsets.append(len(edges))
    ints = array("i")
    for block in (workflow, owners, first, parents, offsets, edges, [r.numeric_id for r in resources]):
        ints.extend(block)
    if ranks is not None:
        ints.extend(ranks)
    floats = array("d", releases)
    for block in (upload, processing, download):
        floats.extend(block)
    shape = Shape(nt, nr, nw, nm, len(edges), sample.warmup, 0, 0)
    if ints.itemsize != 4 or floats.itemsize != 8:
        raise RuntimeError("The GPU ABI requires 32-bit integers and binary64 values")
    return shape, ints, floats


def pack_draws(draws, inactive_mobiles=0):
    """Pack paper.draw_workload directly. Optional idle mobile slots preserve physical IDs in scaling tests."""
    import numpy as np

    warmup, resources, rates, links, workflows = draws
    resource_ids = {r.id: i for i, r in enumerate(resources)}
    servers = tuple(links)
    devices = len(resources) - len(servers) + inactive_mobiles
    columns = 1 + len(servers)
    count = sum(len(rows) for _, _, _, _, rows in workflows)
    shape = Shape(count, devices + len(servers), len(workflows), devices, 0, warmup, 0, 0)
    data = array("d", [0.0]) * (len(workflows) + 3 * count * columns)
    view = np.frombuffer(data, dtype=np.float64)
    upload, processing, download = view[len(workflows):].reshape(3, count, columns)
    up, down = np.asarray([links[r] for r in servers], dtype=np.float64).T
    speeds = np.asarray([rates[r] for r in servers], dtype=np.float64)
    workflow, owners, first, parents, offsets, children = array("i"), [], [0], [], [0], []
    for wid, owner, release, dag, rows in workflows:
        start = first[-1]
        stop = start + len(rows)
        first.append(stop)
        workflow.extend([wid] * len(rows))
        owners.append(resource_ids[owner])
        view[wid] = release
        work, tx, rx = np.asarray(rows, dtype=np.float64).T
        np.divide(work, rates[owner], out=processing[start:stop, 0])
        np.divide(work[:, None], speeds, out=processing[start:stop, 1:])
        np.divide(tx[:, None], up, out=upload[start:stop, 1:])
        np.divide(rx[:, None], down, out=download[start:stop, 1:])
        task_ids = {task.xml_id: i for i, task in enumerate(dag.tasks)}
        degrees = [0] * len(rows)
        successors = [[] for _ in rows]
        for parent, child in dag.dependencies:
            j = task_ids[child]
            successors[task_ids[parent]].append(start + j)
            degrees[j] += 1
        parents.extend(degrees)
        for group in successors:
            children.extend(sorted(group))
            offsets.append(len(children))
    shape.edges = len(children)
    for values in (owners, first, parents, offsets, children, range(devices), range(len(servers))):
        workflow.extend(values)
    return shape, workflow, data


def attach_programs(instance, pairs, encode):
    shape, ints, floats = instance
    offsets = array("i", [0])
    opcodes = array("i")
    for pair in pairs:
        for tree in pair:
            opcodes.extend(encode(tree))
            offsets.append(len(opcodes))
    sized = Shape(
        shape.tasks,
        shape.resources,
        shape.workflows,
        shape.mobiles,
        shape.edges,
        shape.warmup,
        len(pairs),
        len(opcodes),
    )
    # B04's fixed training grammar has no ephemeral numeric constants.
    base = instance_ints(shape)
    if len(ints) == base:
        words = ints + offsets + opcodes
    else:
        words = ints[:base]
        words.extend(offsets)
        words.extend(opcodes)
        words.extend(ints[base:])
    return sized, words, floats + array("d", [0.0]) * len(opcodes)


def instance_ints(shape):
    return 3 * shape.tasks + 2 * shape.workflows + 2 + shape.edges + shape.resources


def option_ranks(shape, ints, columns):
    start = instance_ints(shape) + 2 * shape.policies + 1 + shape.words
    if len(ints) == start:
        return None
    if len(ints) != start + shape.tasks * columns:
        raise ValueError("Invalid packed option rank table")
    return ct.cast(ints.buffer_info()[0] + start * ints.itemsize, INT_PTR)


@lru_cache(maxsize=1)
def _native_functions(path):
    try:
        library = ct.CDLL(path)
    except OSError as exc:
        raise RuntimeError(
            f"Cannot load {path}. Build the selected library as described in reproduction/gpu/README.md"
        ) from exc
    dense = library.full_fitness
    dense.argtypes = [
        Shape,
        INT_PTR,
        DOUBLE_PTR,
        INT_PTR,
        DOUBLE_PTR,
        ct.c_int,
        INT_PTR,
        DOUBLE_PTR,
        ct.c_int,
        ct.POINTER(ct.c_float),
    ]
    dense.restype = ct.c_char_p
    compact = getattr(library, "full_fitness_v2", None)
    if compact is not None:
        compact.argtypes = [*dense.argtypes, ct.c_int]
        compact.restype = ct.c_char_p
    many = getattr(library, "full_fitness_many", None)
    if many is not None:
        many.argtypes = [ct.c_int, ct.POINTER(Shape), INT_PTR, ct.POINTER(INT_PTR), ct.POINTER(DOUBLE_PTR),
                         INT_PTR, DOUBLE_PTR, ct.c_int, ct.POINTER(ct.c_float)]
        many.restype = ct.c_char_p
    return dense, compact, many


@lru_cache(maxsize=2)
def ranked_function(path):
    library = ct.CDLL(path)
    fn = getattr(library, "full_fitness_ranked", None)
    if fn is None:
        raise RuntimeError("Rebuild the GPU library to preserve per-task option order")
    fn.argtypes = [*_native_functions(path)[0].argtypes, ct.c_int, INT_PTR]
    fn.restype = ct.c_char_p
    return fn


def native_function(path):
    """Return the original dense C entry point for callers that prepare their own arrays."""
    return _native_functions(path)[0]


def dense_options(shape, ints, floats, columns):
    """Expand owner-plus-server rows for an older native library with the dense ABI."""
    if columns == shape.resources:
        return floats
    import numpy as np

    size = shape.workflows + 3 * shape.tasks * shape.resources
    data = array("d", [0.0]) * (size + shape.words)
    packed = np.frombuffer(floats, dtype=np.float64)
    expanded = np.frombuffer(data, dtype=np.float64)
    expanded[:shape.workflows] = packed[:shape.workflows]
    expanded[size:] = packed[len(packed) - shape.words:]
    source = packed[shape.workflows:len(packed) - shape.words].reshape(3, shape.tasks, columns)
    target = expanded[shape.workflows:size].reshape(3, shape.tasks, shape.resources)
    index = np.frombuffer(ints, dtype=np.int32)
    owners = index[shape.tasks:shape.tasks + shape.workflows][index[:shape.tasks]]
    target[:, np.arange(shape.tasks), owners] = source[:, :, 0]
    target[:, :, shape.mobiles:] = source[:, :, 1:]
    return data


def selected_library(engine):
    if engine not in ("cuda", "musa"):
        raise ValueError(f"Unrecognized GPU engine {engine}")
    return os.environ.get(
        f"FOGSIM_{engine.upper()}_LIBRARY", str(Path(__file__).with_name(f"libfogsim_{engine}.so"))
    )


def calibration_widths(engine):
    """Include wider blocks when the loaded backend implements the new native interface."""
    widths = (1, 4, 8, 16, 32, 64)
    _, _, many = _native_functions(selected_library(engine))
    return (*widths, 128) if many is not None else widths


def option_columns(shape, floats):
    columns, extra = divmod(len(floats) - shape.workflows - shape.words, 3 * shape.tasks)
    if extra or columns not in (shape.resources, shape.resources - shape.mobiles + 1):
        raise ValueError("Inconsistent GPU option dimensions")
    return columns


def device_scores(packed, lanes, engine):
    shape, ints, floats = packed
    legacy, compact, _ = _native_functions(selected_library(engine))
    columns = option_columns(shape, floats)
    options = ()
    ranks = option_ranks(shape, ints, columns)
    if ranks is not None:
        fn = ranked_function(selected_library(engine))
        options = (columns, ranks)
    elif compact is not None:
        fn = compact
        options = (columns,)
    else:
        fn = legacy
        floats = dense_options(shape, ints, floats, columns)
    if lanes is None:
        lanes = 128 if engine == "musa" and compact is not None else 64
    status = (ct.c_int * shape.policies)()
    scores = (ct.c_double * shape.policies)()
    kernel_ms = ct.c_float()
    begin = perf_counter()
    error = fn(
        shape,
        ct.cast(ints.buffer_info()[0], INT_PTR),
        ct.cast(floats.buffer_info()[0], DOUBLE_PTR),
        status,
        scores,
        0,
        None,
        None,
        lanes,
        ct.byref(kernel_ms),
        *options,
    )
    wall = perf_counter() - begin
    if error:
        raise RuntimeError(error.decode())
    expected = 3 * shape.tasks + shape.workflows
    if any(count != expected for count in status):
        raise RuntimeError(f"Incomplete {engine} simulation, expected {expected} events per rule pair")
    return list(scores), dict(kernel_ms=kernel_ms.value, call_wall_s=wall)


def device_test_scores(cases, lanes, engine):
    """Evaluate one selected pair on a batch of independent test streams."""
    _, _, fn = _native_functions(selected_library(engine))
    if fn is None or any(option_ranks(d, i, option_columns(d, x)) is not None for d, i, x in cases):
        values, kernel, wall = [], 0.0, 0.0
        for case in cases:
            scores, timing = device_scores(case, lanes, engine)
            values.append(scores[0])
            kernel += timing["kernel_ms"]
            wall += timing["call_wall_s"]
        return values, kernel, wall

    n = len(cases)
    shapes = (Shape * n)(*(case[0] for case in cases))
    columns = (ct.c_int * n)(*(option_columns(shape, data) for shape, _, data in cases))
    inputs = (INT_PTR * n)(*(ct.cast(data.buffer_info()[0], INT_PTR) for _, data, _ in cases))
    options = (DOUBLE_PTR * n)(*(ct.cast(data.buffer_info()[0], DOUBLE_PTR) for _, _, data in cases))
    status, scores, kernel = (ct.c_int * n)(), (ct.c_double * n)(), ct.c_float()
    width = lanes if lanes is not None else (128 if engine == "musa" else 64)
    begin = perf_counter()
    error = fn(n, shapes, columns, inputs, options, status, scores, width, ct.byref(kernel))
    wall = perf_counter() - begin
    if error:
        raise RuntimeError(error.decode())
    if any(count != 3 * shape.tasks + shape.workflows for count, shape in zip(status, shapes)):
        raise RuntimeError(f"Incomplete {engine} test batch")
    return list(scores), kernel.value, wall
