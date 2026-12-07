"""Phase 7.2c paired geometry requests. No combat, spatial analysis or fitness evaluator."""
import argparse
from collections import Counter,defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
import gzip
import json
from statistics import median
from time import perf_counter

import numpy as np
from .coarse_audit import OUT as BASE, GEOMETRY, parent, parent_file
from .common import ROOT,digest,read,write
from .constrained_shell import OPS,propose,signature
from .multiscale_audit import sha
from .shell_genome_v2 import realize
from .single_parent.experiment import writer_lock

OUT = GEOMETRY/"phase72c_constrained_v1"
METRICS = ("shell_iou","aligned_xor","partition_xor_m2","edge_edits","room_delta","cycle_delta")


def register():
    base = read(BASE/"registration.json")
    if base["spec"]["requests_per_cell"]!=10 or len(base["parents"])!=10 or base["spec"]["attempt_limit"]!=8:
        raise ValueError("unexpected_baseline")
    if any(sha(parent_file(k))!=v for k,v in base["parents"].items()):
        raise ValueError("changed_historical_parent")
    historical = set()
    with (GEOMETRY/base["spec"]["geometry_run"]/"requests.csv").open(encoding="utf-8-sig") as stream:
        historical.update(r["signature_2cm"] for r in csv.DictReader(stream) if r["signature_2cm"])
    for path in (BASE/"plans.json.gz",GEOMETRY/"phase72_mixed_shell_v1/viewer_layouts.json.gz"):
        with gzip.open(path,"rt",encoding="utf8") as stream:
            historical.update(signature(v) for v in json.load(stream)["layouts"].values())
    reg = {k:base[k] for k in ("parents","xor_floor","aligned_floor","spec")}
    reg.update(schema="constrained-shell/1",baseline_commit="ab1ea4de1710b2b88374e7209ea317ab81143f5e",
               baseline_summary=sha(BASE/"summary.json"),historical_signatures=sorted(historical),
               policies={"matrix":"all 300 slots; direction exhaustion charged; duplicates have no evaluation",
                         "chains":"independent regression fixtures; reuse valid duplicate geometry; reject lineage cycles",
                         "ordering":"root, matrix operator order, trial; then chain root, sequence, step"},
               sources={n:sha(ROOT/"full_pcg"/n) for n in ("constrained_regions.py","constrained_shell.py",
                        "constrained_audit.py","coarse_shell.py","shell_genome_v2.py","coarse_schedule.py",
                        "shell_layout.py","shell_openings.py","multiscale_verify.py","room_limits.py")})
    path=OUT/"registration.json"
    if path.exists() and digest(read(path))!=digest(reg):
        raise ValueError("registered_sources_or_inputs_changed")
    write(path,reg)
    return reg


def request(root,identity,op,base_key,g,p,reg,seen,used,ancestors):
    path = OUT/"requests"/(identity+".json")
    key = f"{reg['spec']['seed']}:{identity}"
    if path.exists():
        r=read(path)
        if (r["key"],r["parent_genome"])!=(key,digest(g)):
            raise ValueError("cache_identity")
        return r
    start=perf_counter()
    pending=path.with_suffix(".pending")
    pending.parent.mkdir(exist_ok=True,parents=True)
    if pending.exists():
        raise RuntimeError("inspect interrupted slot before retry: "+identity)
    pending.touch(exist_ok=False)
    child,new,detail=propose(g,p,op,key,reg,seen,used,ancestors)
    r={"id":identity,"root":root,"parent_id":base_key,"parent_genome":digest(g),"key":key,"operator":op,
       "detail":detail,"status":detail["status"],"combat_requests":0}
    if new is not None:
        replay=realize(child)
        if replay["package_hash"]!=new["package_hash"] or replay["layout_hash"]!=new["layout_hash"]:
            raise ValueError("replay_mismatch:"+identity)
        if op in ("local",OPS[2]) and detail["metrics"]["xor_fraction"]>1e-6:
            raise ValueError("lost_inherited_envelope:"+identity)
        r.update(genome=child,genome_hash=digest(child),package_hash=new["package_hash"],layout_hash=new["layout_hash"])
    r["seconds"]=perf_counter()-start
    write(path,r)
    pending.unlink()
    return r


def family(root):
    reg=read(OUT/"registration.json")
    g,p=parent(root)
    seen=set(reg["historical_signatures"])
    used=set()
    original=signature(p["layout"])
    for op in OPS:
        for i in range(10):
            identity=f"{root}_{op}_{i:02}"
            rec=request(root,identity,op,root,g,p,reg,seen,used,{original})
            used.update(rec["detail"]["used_directions"])
            if "genome" in rec:
                seen.add(rec["detail"]["signature"])
    if root not in reg["spec"]["chain_parents"]:
        return
    for seq,steps in enumerate(reg["spec"]["chains"]):
        current,packet,parent_id=g,p,root
        lineage={original}
        for i,op in enumerate(steps):
            identity=f"{root}_chain{seq}_{i}"
            if current is None:
                write(OUT/"requests"/(identity+".json"),{"id":identity,"root":root,"operator":op,"status":"blocked_dependency",
                      "combat_requests":0,"parent_id":None,"detail":{"trials":[],"applicability":{}}})
                continue
            r=request(root,identity,op,parent_id,current,packet,reg,seen,set(),lineage)
            current=r.get("genome")
            if current:
                packet,parent_id=realize(current),identity
                sig=r["detail"]["signature"]
                seen.add(sig)
                lineage.add(sig)


def distribution(values):
    if not values:
        return None
    return {f"p{q}":float(np.percentile(values,q)) for q in (10,25,50,75,90)}


def summarize(rows):
    legal=[r for r in rows if r["legal"]]
    eligible=sum(r["applicable"] for r in rows)
    return {"slots":len(rows),"applicable":eligible,"legal":len(legal),"novel":sum(r["status"]=="valid" for r in rows),
            "legal_all":len(legal)/len(rows),"legal_applicable":len(legal)/eligible if eligible else None,
            "status":dict(Counter(r["status"] for r in rows)),"unique_signatures":len({r["signature"] for r in legal}),
            "attempts":sum(r["attempts"] for r in rows),"worker_seconds":sum(r["seconds"] for r in rows),
            "attempt_class":dict(Counter(t["status"] for r in rows for t in r["trials"])),
            "causes":dict(Counter(t["issue"] for r in rows for t in r["trials"] if "issue" in t)),
            "distribution":{k:distribution([r[k] for r in legal]) for k in METRICS}}


def collect(reg):
    old={r["id"]:r for r in read(BASE/"summary.json")["entries"]}
    rows=[]
    known=set(reg["historical_signatures"])
    ordering=[f"{k}_{op}_{i:02}" for k in reg["parents"] for op in OPS for i in range(10)]
    ordering += [f"{k}_chain{n}_{i}" for k in reg["spec"]["chain_parents"] for n,steps in enumerate(reg["spec"]["chains"]) for i in range(len(steps))]
    if set(ordering)!=set(old) or len(ordering)!=356:
        raise ValueError("paired_slots_mismatch")
    for identity in ordering:
        r=read(OUT/"requests"/(identity+".json"))
        d=r["detail"]
        m=d.get("metrics",{})
        legal="genome" in r
        status=r["status"]
        sig=d.get("signature")
        if legal:
            if digest(r["genome"])!=r["genome_hash"]:
                raise ValueError("child_integrity")
            status="duplicate" if sig in known else "valid"
            known.add(sig)
        attempts=d.get("local_attempts",len(d["trials"]))
        if attempts>8 or r["combat_requests"]!=0:
            raise ValueError("budget")
        prev=old[identity]
        if "key" in r and r["key"]!=f"{reg['spec']['seed']}:{identity}":
            raise ValueError("wrong_random_key")
        rows.append({"id":identity,"root":r["root"],"operator":r["operator"],"key":r.get("key"),
                     "parent_id":r["parent_id"],"child_genome":r.get("genome_hash"),"package_hash":r.get("package_hash"),
                     "applicable":bool(d["applicability"]),"legal":legal,"signature":sig,"status":status,
                     "seconds":r.get("seconds",0),"attempts":attempts,"trials":d["trials"],
                     **{k:m.get(k) for k in METRICS},"isomorphic":m.get("isomorphic"),
                     "old":{k:prev.get(k) for k in ("status","attempts","seconds","signature_2cm",*METRICS)}})
    matrix=[r for r in rows if "_chain" not in r["id"]]
    all_chains=[r for r in rows if "_chain" in r["id"]]
    counts={op:summarize([r for r in matrix if r["operator"]==op]) for op in OPS}
    chains=[{"root":k,"sequence":i,"old":old[f"{k}_chain{i}_{len(steps)-1}"]["status"]=="valid",
             "new":next(r["legal"] for r in all_chains if r["id"]==f"{k}_chain{i}_{len(steps)-1}")}
            for k in reg["spec"]["chain_parents"] for i,steps in enumerate(reg["spec"]["chains"])]
    report={"registration":digest(reg),"total":summarize(matrix),"operators":counts,"chains":chains,
            "parents":{k:{op:summarize([r for r in matrix if r["root"]==k and r["operator"]==op])
                          for op in OPS} for k in reg["parents"]},"chain_slots":summarize(all_chains)}
    write(OUT/"summary.json",report)
    write(OUT/"pairs.json",rows)
    print({k:(v["legal"],v["novel"]) for k,v in counts.items()},sum(c["new"] for c in chains),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["register","run","verify"])
    parser.add_argument("--workers",type=int,default=6)
    args=parser.parse_args()
    with writer_lock(OUT):
        reg=register()
        if args.mode=="run":
            with ProcessPoolExecutor(max_workers=args.workers) as pool:
                for key,_ in zip(reg["parents"],pool.map(family,reg["parents"])):
                    print(key,flush=True)
        if args.mode!="register":
            collect(reg)


if __name__=="__main__":
    main()
