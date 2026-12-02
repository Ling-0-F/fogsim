"""Check signed zero, equal timestamps, peer mobiles, fallback bytecode and both native ABIs."""
from array import array
import argparse
import csv
import os
from pathlib import Path

from fogsim.instances.spec import InstanceSpec, OptionSpec, ResourceSpec, TaskSpec, WorkflowSpec
from paper import Sample


def scenario(peer):
    resources = tuple(ResourceSpec(r, kind) for r, kind in
                      [("M0","MOBILE"), ("M1","MOBILE"), ("E0","EDGE"), ("C0","CLOUD")])
    workflows = []
    for wid, (owner, release) in enumerate([("M1",0.), ("M0",0.), ("M1",1.), ("M0",0.)]):
        options = [OptionSpec(owner,0.,1.,0.), OptionSpec("E0",0.,1.,0.), OptionSpec("C0",0.,1.,0.)]
        if peer:
            options.append(OptionSpec("M0" if owner=="M1" else "M1", 0., 1., 0.))
        tasks = tuple(TaskSpec(str(i), (tuple(options) if i != 4 else (options[1],))) for i in range(6))
        deps = (("0","3"), ("1","3"), ("3","4"), ("2","5"), ("4","5"))
        workflows.append(WorkflowSpec(wid,owner,release,tasks,deps))
    return Sample(InstanceSpec(resources,tuple(workflows)), 1, 24, {}, {}, {})


def packed(var, sample):
    # Include equal scores, NaNs last, signed zeros, protected 0/0 and repeated operands.
    rules = [([10],[-0.]),([10],[float("nan")]),([0],[0.]),([1,1,14],[0.]*3),
             ([3,4,11],[0.]*3),([8,9,15],[0.]*3),([10,10,16],[-0.,0.]),
             ([10,10,15],[0.,-0.]),([0,1,13,2,12],[0.]*5)]
    policies = [(rules[j], rules[(j+1)%len(rules)]) for j in range(len(rules))]
    data = var.module.attach_programs(var.module.pack_instance(sample), policies, lambda r:r[0])
    literals = array("d", [x for pair in policies for tree in pair for x in tree[1]])
    data[2][-len(literals):] = literals
    return data


def main(root, target, out="edge-cases.csv", engine="musa"):
    if __package__:
        from .bench import Variant, digest
    else:
        from bench import Variant, digest

    base = Variant(root, "base:base:base:32")
    new = Variant(root, "optimized:opt:" + target + ":128")
    # Old snapshots intentionally lack the task option-order field. On peer inputs
    # compare each implementation with its own scalar run and check the new one against B04.
    ranked = hasattr(new.library, "full_fitness_ranked")
    if ranked:
        from gpu.verify_boundaries import verify
        os.environ[f"FOGSIM_{engine.upper()}_LIBRARY"] = new.library_path
        verify(engine)
    with (root/"results"/out).open("x",newline="") as f:
        writer = csv.writer(f,lineterminator="\n")
        writer.writerow("peer_mobile variant lanes policies events_per_policy score_sha256 routes_timestamps_sha256".split())
        for peer in (False, True):
            sample = scenario(peer)
            ref = packed(base,sample)
            _,_,scores,traces = base.run(ref,ref[0].policies,2,2)
            for var, widths in ((base,(1,32,64)),(new,(1,3,17,32,63,64,93,127,128))):
                data = packed(var,sample)
                expected = (scores, traces)
                if peer and ranked and var is new:
                    var.lanes = 1
                    _, _, scalar_scores, scalar_trace = var.run(data, data[0].policies, 2, 2)
                    expected = scalar_scores, scalar_trace
                for width in widths:
                    var.lanes = width
                    _,_,h,t = var.run(data,data[0].policies,2,2)
                    assert (h,t)==expected, (peer,var.name,width)
                    writer.writerow([int(peer),var.name,width,data[0].policies,3*data[0].tasks+data[0].workflows,h,t])
            for count in (1,4,8):
                _,_,h1,t1=base.run(ref,count,2,2)
                _,_,h2,t2=new.run(packed(new,sample),count,2,2)
                if peer and ranked:
                    new.lanes = 1
                    _, _, scalar_scores, scalar_trace = new.run(packed(new,sample),count,2,2)
                    assert (h2,t2) == (scalar_scores,scalar_trace)
                else:
                    assert (h1,t1)==(h2,t2)
            if ranked and peer:
                # A pre-rank raw ABI cannot represent per-task order. Exercise the
                # cross-version pairs on representable inputs in the other iteration.
                continue
            # The new Python adapter can use an old dense library, and old Python can call the new dense entry.
            for module, path, data in ((new.module,"base",packed(new,sample)),(base.module,target,ref)):
                os.environ[f"FOGSIM_{engine.upper()}_LIBRARY"] = str(root/"lib"/(path+".so"))
                values, _ = module.device_scores(data,32,engine)
                assert digest(array("d",values)) == scores
        print("All trace bytes, score bytes, event counts and both cross-version calls matched.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("--out",default="edge-cases.csv")
    parser.add_argument("--engine",choices=("musa","cuda"),default="musa")
    args=parser.parse_args()
    main(Path.cwd(),args.target,args.out,args.engine)
