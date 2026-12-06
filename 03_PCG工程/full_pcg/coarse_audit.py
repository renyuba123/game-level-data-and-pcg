"""Geometry-only registration, bounded trials, chain receipts and offline verification."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from statistics import median
from time import perf_counter

import networkx as nx
import numpy as np
from shapely.affinity import rotate, translate
from shapely.geometry import Polygon, shape

from .coarse_schedule import ledger
from .coarse_shell import OPS, propose
from .common import ROOT, digest, read, write
from .multiscale_audit import WORKSPACE, geometry_metrics, sha, static_package
from .multiscale_verify import east_clearance_loop
from .shell_genome import graph
from .shell_genome_v2 import realize
from .single_parent.experiment import writer_lock

CFG = ROOT/"configs/phase72b_coarse.json"
GEOMETRY = WORKSPACE/"geometry"
OUT = GEOMETRY/"phase72b_coarse_v1"


def measure(a,b):
    data = geometry_metrics(a,b)
    p,q = (shape(l["floor"]) for l in (a,b))
    centered = [translate(poly,-poly.centroid.x,-poly.centroid.y) for poly in (p,q)]
    # All source shells have orthogonal axes. Compare proper quarter-turns, never mirror the child.
    aligned = min(1-centered[0].intersection(r).area/centered[0].union(r).area for r in
                  (rotate(centered[1],angle,origin=(0,0)) for angle in (0,90,180,270)))
    def room_map(l):
        return {r["id"]:Polygon(r["polygon"]) for r in l["rooms"]}
    aa,bb = room_map(a),room_map(b)
    old,new = ({tuple(sorted(e)) for e in graph(l).edges} for l in (a,b))
    data.update(xor_fraction=1-data["shell_iou"],aligned_xor=aligned,
                delta_aspect=b["metrics"]["aspect"]-a["metrics"]["aspect"],
                delta_turns=len(p.simplify(1e-6).exterior.coords)-len(q.simplify(1e-6).exterior.coords),
                room_delta=len(bb)-len(aa),cycle_delta=b["topology"]["cycles"]-a["topology"]["cycles"],
                edge_edits=len(old^new),isomorphic=nx.is_isomorphic(graph(a),graph(b)),
                partition_xor_m2=sum(aa.get(k,Polygon()).symmetric_difference(bb.get(k,Polygon())).area
                                      for k in aa.keys() | bb.keys())/2)
    return data


def parent_file(key):
    return GEOMETRY/read(CFG)["geometry_run"]/"parents"/f"{key}.json"


@lru_cache(maxsize=10)
def parent(key):
    data = read(parent_file(key))
    packet = realize(data["genome"])
    if packet["package_hash"]!=data["package_hash"]:
        raise ValueError("historical_parent_hash:"+key)
    return data["genome"],packet


def register():
    spec = read(CFG)
    hist = WORKSPACE/"learning"/spec["root_run"]
    roots = {}
    for row in read(hist/"edit_tree.json")["nodes"]:
        if "." not in row["id"]:
            layout = read(hist/"packages"/row["layout_hash"]/f"{row['seed']}.json")["layout"]
            if layout["layout_hash"]!=row["layout_hash"]:
                raise ValueError("reference_hash")
            roots[row["id"]] = layout
    if len({l["seed"] for l in roots.values()})!=8:
        raise ValueError("expected eight independent seeds")
    refs = [{"a":a,"b":b,**measure(roots[a],roots[b])} for a,b in combinations(sorted(roots),2)]
    reg = {"spec":spec,"parents":{p.stem:sha(p) for p in sorted(parent_file("").parent.glob("root*.json"))},
           "reference":refs,"reference_hashes":{k:l["layout_hash"] for k,l in roots.items()},
           "xor_floor":float(np.quantile([r["xor_fraction"] for r in refs],.25)),
           "aligned_floor":float(np.quantile([r["aligned_xor"] for r in refs],.25)),
           "sources":{n:sha(ROOT/"full_pcg"/n) for n in ("coarse_shell.py","coarse_audit.py","coarse_schedule.py",
                     "shell_layout.py","shell_genome_v2.py","mixed_shell.py","multiscale_verify.py")}}
    if len(reg["parents"])!=10:
        raise ValueError("expected ten historical parents")
    path = OUT/"registration.json"
    if path.exists() and reg!=read(path):
        # JSON canonicalization changes tuples to lists
        if digest(reg)!=digest(read(path)):
            if digest({k:v for k,v in reg.items() if k!="sources"})!=digest({k:v for k,v in read(path).items() if k!="sources"}):
                raise ValueError("registered_inputs_changed")
            if (OUT/"matrix_started.json").exists():
                raise ValueError("matrix_sources_changed")
            write(OUT/("smoke_registration_"+digest(read(path))[:10]+".json"),read(path))
    write(path,reg)
    return reg


def attempt(key,base_key,genome,packet,op,identity,reg):
    dest = OUT/"requests"/f"{identity}.json"
    if dest.exists():
        record = read(dest)
        if record["parent_genome"]!=digest(genome) or record["operator"]!=op or record["key"]!=key:
            raise ValueError("wrong_cached_request")
        return record
    start = perf_counter()
    # One smoke invocation for this key stopped at its first coordinate transform.
    # Charge the startup error to the original slot when resuming that smoke request.
    recovery = OUT/"smoke_errors.json"
    prior_errors = read(recovery).get(identity,[]) if recovery.exists() else []
    child,new,detail = propose(genome,packet,op,key,8-len(prior_errors),reg["xor_floor"],reg["aligned_floor"],measure)
    if prior_errors:
        detail["failures"] = prior_errors+detail["failures"]
        detail["attempts"] += len(prior_errors)
    record = {"id":identity,"key":key,"parent_id":base_key,"operator":op,"parent_genome":digest(genome),
              "status":"valid" if new else "rejected","detail":detail}
    if new:
        layout = new["layout"]
        if not east_clearance_loop(layout) or realize(child)["package_hash"]!=new["package_hash"]:
            raise ValueError("navigation_or_determinism_failure")
        if op=="local" and not shape(layout["floor"]).equals(shape(packet["layout"]["floor"])):
            raise ValueError("local_edit_lost_shell")
        record.update(genome=child,layout=layout,static=static_package(new),package_hash=new["package_hash"],
                      metrics=detail.get("metrics") or measure(packet["layout"],layout))
    record["seconds"] = perf_counter()-start
    write(dest,record)
    return record


def run_family(task):
    root,mode = task
    reg = read(OUT/"registration.json")
    genome,packet = parent(root)
    if mode=="matrix":
        for op in OPS:
            for i in range(reg["spec"]["requests_per_cell"]):
                identity = f"{root}_{op}_{i:02}"
                attempt(f"{reg['spec']['seed']}:{identity}",root,genome,packet,op,identity,reg)
    else:
        for index,steps in enumerate(reg["spec"]["chains"]):
            g,p,base_key = genome,packet,root
            for i,op in enumerate(steps):
                identity = f"{root}_chain{index}_{i}"
                if g is None:
                    write(OUT/"requests"/f"{identity}.json",{"id":identity,"parent_id":None,"operator":op,
                          "status":"blocked_dependency","detail":{"attempts":0,"failures":[]}})
                    continue
                record = attempt(f"{reg['spec']['seed']}:{identity}",base_key,g,p,op,identity,reg)
                g = record.get("genome")
                if g is not None:
                    p,base_key = realize(g),identity
    return root,mode


def collect():
    reg = read(OUT/"registration.json")
    families, topology, known = defaultdict(list),[],{}
    entries = []
    for path in sorted((OUT/"requests").glob("*.json")):
        r = read(path)
        m = dict(r.get("metrics",{}))
        for field in ("edges","nodes","unchanged_ids"):
            m.pop(field,None)
        row = {k:r[k] for k in ("id","parent_id","operator","status")}
        row.update(attempts=r["detail"]["attempts"],issues=[x["issue"] for x in r["detail"]["failures"]],
                   seconds=r.get("seconds",0),**m)
        if "layout" in r:
            h = r["layout"]["layout_hash"]
            if h not in known:
                G = graph(r["layout"])
                group = next((i for i,g in enumerate(topology) if nx.is_isomorphic(G,g)),len(topology))
                if group==len(topology):
                    topology.append(G)
                known[h] = group
            row.update(topology_class=known[h],layout_hash=h)
        entries.append(row)
        if "_chain" not in r["id"]:
            families[r["operator"]].append(row)
    if [len(families[op]) for op in OPS]!=[100]*3 or len(entries)!=356:
        raise ValueError(f"incomplete matrix or chains: {len(entries)}")
    def summarize(rows):
        ok = [r for r in rows if r["status"]=="valid"]
        return {"requests":len(rows),"valid":len(ok),"attempts":sum(r["attempts"] for r in rows),
                "seconds":sum(r["seconds"] for r in rows),"failures":dict(Counter(e for r in rows for e in r["issues"])),
                "unique_2cm":len({r["signature_2cm"] for r in ok}),"topologies":len({r["topology_class"] for r in ok}),
                "median":{k:median(r[k] for r in ok) if ok else None for k in
                    ("shell_iou","aligned_xor","partition_xor_m2","edge_edits","room_delta","cycle_delta","delta_aspect")}}
    baseline = defaultdict(list)
    with (GEOMETRY/reg["spec"]["geometry_run"]/"requests.csv").open(encoding="utf-8-sig") as stream:
        for r in csv.DictReader(stream):
            if r["status"]=="valid":
                baseline[r["requested_operator"]].append(float(r["shell_iou"]))
    write(OUT/"summary.json",{"matrix":{op:summarize(v) for op,v in families.items()},
          "by_root":{k:{op:summarize([r for r in rows if r["id"].startswith(k+"_")]) for op,rows in families.items()}
                     for k in reg["parents"]},"chains":dict(Counter(r["status"] for r in entries if "_chain" in r["id"])),
          "legacy_valid_iou_median":{k:median(v) for k,v in baseline.items()},"entries":entries,
          "scheduler":ledger(reg["spec"]["phases"],20,8,reg["spec"]["seed"])})
    print({k:summarize(v)["valid"] for k,v in families.items()},flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode",choices=("register","run","verify","smoke"))
    parser.add_argument("--workers",type=int,default=6)
    args = parser.parse_args()
    with writer_lock(OUT):
        reg = register()
        if args.mode=="smoke":
            for root in list(reg["parents"])[:2]:
                g,p = parent(root)
                for op in OPS:
                    identity = f"{root}_{op}_00"
                    r = attempt(f"{reg['spec']['seed']}:{identity}",root,g,p,op,identity,reg)
                    print(identity,r["status"],r["detail"]["failures"],flush=True)
        if args.mode=="run":
            write(OUT/"matrix_started.json",{"registration":digest(reg)})
            tasks = [(k,"matrix") for k in reg["parents"]]+[(k,"chains") for k in reg["spec"]["chain_parents"]]
            with ProcessPoolExecutor(max_workers=args.workers) as pool:
                for done in pool.map(run_family,tasks):
                    print(done,flush=True)
        if args.mode in ("run","verify"):
            collect()


if __name__=="__main__":
    main()
