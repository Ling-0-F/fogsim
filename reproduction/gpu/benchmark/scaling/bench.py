"""Time identical B04 batches, compare every status and score, and audit exact traces."""
import argparse
from array import array
import csv
import ctypes as ct
from dataclasses import replace
import hashlib
import gzip
import importlib.util
import json
import os
from pathlib import Path
import random
import sys
from time import perf_counter

from fogsim.instances.spec import ResourceSpec
from gpu import compact_gp
from gpu.calibrate import TREES
from paper import generate


def digest(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def programs(n):
    limits = dict(TREES, init_min_height=1, init_max_height=5, max_height=7)
    rng = random.Random(50001)
    return [compact_gp.initialize_dual(limits, rng)[0] for _ in range(n)]


def encode(tree):
    return compact_gp.compiled(tree)[1]


def load_packer(root, name):
    path = root / name / "reproduction/gpu/fitness.py"
    spec = importlib.util.spec_from_file_location("fitness_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_paper(root, name):
    spec = importlib.util.spec_from_file_location("paper_" + name, root / name / "reproduction/paper.py")
    paper = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = paper
    spec.loader.exec_module(paper)
    return paper


class Variant:
    def __init__(self, root, desc):
        self.name, packer, lib, lanes = desc.split(":")
        self.lanes = int(lanes)
        self.module = load_packer(root, packer)
        self.paper = load_paper(root, packer) if (root / packer / "reproduction/paper.py").exists() else None
        self.library_path = str(root / "lib" / (lib + ".so"))
        self.library = ct.CDLL(self.library_path)
        m = self.module
        self.compact = hasattr(self.library, "full_fitness_v2")
        self.fn = self.library.full_fitness_v2 if self.compact else self.library.full_fitness
        self.fn.argtypes = [m.Shape, m.INT_PTR, m.DOUBLE_PTR, m.INT_PTR, m.DOUBLE_PTR, ct.c_int,
                            m.INT_PTR, m.DOUBLE_PTR, ct.c_int, ct.POINTER(ct.c_float)]
        if self.compact:
            self.fn.argtypes += [ct.c_int]
        self.fn.restype = ct.c_char_p

    def pack(self, sample, pairs):
        return self.module.attach_programs(self.module.pack_instance(sample), pairs, encode)

    def prepare(self, dax, scale, owners, devices, seed, pairs):
        begin = perf_counter()
        if hasattr(self.module, "pack_draws"):
            draws = self.paper.draw_workload(dax, scale, owners, seed)
            generated = perf_counter()
            static = self.module.pack_draws(draws, devices - owners)
            del draws
        else:
            sample = self.paper.generate(dax, scale, owners, seed)
            generated = perf_counter()
            static = self.module.pack_instance(pad(sample, owners, devices))
            del sample
        packed = self.module.attach_programs(static, pairs, encode)
        del static
        return packed, generated - begin, perf_counter() - generated

    def run(self, packed, trace_count, owners, devices, evidence=None):
        m = self.module
        shape, ints, floats = packed
        status = (ct.c_int * shape.policies)()
        scores = (ct.c_double * shape.policies)()
        times = (ct.c_double * (5 * trace_count * shape.tasks))() if trace_count else None
        routes = (ct.c_int * (trace_count * shape.tasks))() if trace_count else None
        kernel = ct.c_float()
        args = [shape, ct.cast(ints.buffer_info()[0], m.INT_PTR), ct.cast(floats.buffer_info()[0], m.DOUBLE_PTR),
                status, scores, trace_count, routes, times, self.lanes, ct.byref(kernel)]
        fn = self.fn
        if self.compact:
            cells, remainder = divmod(len(floats) - shape.workflows - shape.words, 3 * shape.tasks)
            assert not remainder
            args.append(cells)
            if hasattr(m, "option_ranks"):
                ranks = m.option_ranks(shape, ints, cells)
                if ranks is not None:
                    fn = m.ranked_function(self.library_path)
                    args.append(ranks)
        begin = perf_counter()
        error = fn(*args)
        call = perf_counter() - begin
        if error:
            raise RuntimeError(error.decode())
        if any(s != 3 * shape.tasks + shape.workflows for s in status):
            raise ValueError(f"Wrong event count in {self.name}: {list(status)[:8]}")
        trace = ""
        if trace_count:
            normalized = array("i")
            for r in routes:
                if owners <= r < devices:
                    raise ValueError("Dispatched to inactive device")
                normalized.append(r if r < owners else r - devices + owners)
            trace = digest(normalized) + "/" + digest(times)
            if evidence:
                evidence.with_suffix(".routes.i32.gz").write_bytes(gzip.compress(bytes(normalized), mtime=0))
                evidence.with_suffix(".times.f64.gz").write_bytes(gzip.compress(bytes(times), mtime=0))
        elif evidence:
            evidence.with_suffix(".scores.f64.gz").write_bytes(gzip.compress(bytes(scores), mtime=0))
        return kernel.value, call, digest(scores), trace


def pad(sample, owners, devices):
    if devices == owners:
        return sample
    assert devices > owners
    existing = sample.spec.resources
    mobiles = tuple(ResourceSpec(f"M{i}", "MOBILE") for i in range(owners, devices))
    return replace(sample, spec=replace(sample.spec, resources=existing[:owners] + mobiles + existing[owners:]))


def run(args):
    root = args.root.resolve()
    variants = [Variant(root, tag) for tag in args.variant]
    if args.servers_per_kind or args.workflow_factor != 1:
        # Every process owns its fork of the scale table. Preserve the RNG for each variant.
        from paper import SCALES
        tables = [SCALES, *(v.paper.SCALES for v in variants if v.paper is not None)]
        for table in tables:
            for scale in args.scale:
                warm, recorded, servers, types = table[scale]
                table[scale] = (warm * args.workflow_factor, recorded * args.workflow_factor,
                                args.servers_per_kind or servers, types)
    pairs = programs(args.policies)
    fields = ("scale seed owners devices policies tasks workflows legal repeat variant lanes generation_s pack_s "
              "call_s kernel_ms total_s score_sha256 trace_hashes").split()
    with args.out.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for scale in args.scale:
            for seed in args.seed:
                begin = perf_counter()
                sample = generate(root / "package/dax", scale, args.owners, seed)
                generated = perf_counter() - begin
                gold_score = gold_trace = None
                for devices in args.devices or [args.owners]:
                    current = pad(sample, args.owners, devices)
                    cache = {}
                    for repeat in range(args.repeat + 1):
                        order = variants if repeat % 2 == 0 else variants[::-1]
                        for var in order:
                            begin = perf_counter()
                            case_gen = generated
                            if args.normal:
                                packed, case_gen, pack_s = var.prepare(root / "package/dax", scale, args.owners,
                                                                       devices, seed, pairs)
                            elif args.repack or var.name not in cache:
                                packed = var.pack(current, pairs)
                                if not args.repack:
                                    cache[var.name] = packed
                            else:
                                packed = cache[var.name]
                            if not args.normal:
                                pack_s = perf_counter() - begin
                            evidence = None
                            if args.normal and var.name=="optimized" and repeat==0 and devices==args.owners:
                                path = args.out.parent / "evidence"
                                path.mkdir(exist_ok=True)
                                evidence = path / f"{args.out.stem}-{scale}-{seed}-{devices}"
                                metadata = dict(active_owners=len({w.owner_device_id for w in sample.spec.workflows}),
                                                physical_resources=len(current.spec.resources), tasks=sample.tasks,
                                                workflows=len(sample.spec.workflows), warmup=sample.warmup)
                                evidence.with_suffix(".meta.json").write_text(json.dumps(metadata)+"\n")
                            ks, call, score, _ = var.run(packed, 0, args.owners, devices, evidence)
                            if gold_score is None:
                                gold_score = score
                            if score != gold_score:
                                raise ValueError(f"Score mismatch {scale}/{seed}/{devices}/{var.name}: {score} vs {gold_score}")
                            trace = ""
                            if repeat == 0 and args.trace:
                                idx = sorted({i * (len(pairs)-1) // max(1, args.trace-1) for i in range(args.trace)})
                                sampled = var.pack(current, [pairs[i] for i in idx])
                                _, _, _, trace = var.run(sampled, len(idx), args.owners, devices, evidence)
                                if gold_trace is None:
                                    gold_trace = trace
                                if trace != gold_trace:
                                    raise ValueError(f"Trace mismatch {scale}/{seed}/{devices}/{var.name}: {trace} vs {gold_trace}")
                            shape = packed[0]
                            writer.writerow(dict(scale=scale,seed=seed,owners=args.owners,devices=devices,policies=len(pairs),
                                tasks=shape.tasks,workflows=shape.workflows,legal=len(sample.spec.workflows[0].tasks[0].options),
                                repeat=repeat,variant=var.name,lanes=var.lanes,generation_s=case_gen,pack_s=pack_s,
                                call_s=call,kernel_ms=ks,total_s=case_gen+pack_s+call,score_sha256=score,trace_hashes=trace))
                            f.flush()
                            del packed
                    print(scale, seed, devices, len(pairs), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--variant", nargs="+", required=True, help="label:packer:library:lanes")
    parser.add_argument("--scale", nargs="+", default=["small", "medium", "large"])
    parser.add_argument("--seed", nargs="+", type=int, default=[52002600])
    parser.add_argument("--servers-per-kind", type=int, help="Non-paper routing width stress test")
    parser.add_argument("--workflow-factor", type=int, default=1)
    parser.add_argument("--owners", type=int, default=3)
    parser.add_argument("--devices", nargs="+", type=int)
    parser.add_argument("--policies", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--trace", type=int, default=4)
    parser.add_argument("--normal", action="store_true", help="Regenerate and pack through each production front end on every call")
    parser.add_argument("--repack", action="store_true")
    run(parser.parse_args())
