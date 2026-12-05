"""Independent archived geometry, right-wing clearance, and V2 replay checks."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import networkx as nx
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import unary_union

from .common import read, write
from .geometry import parts
from .multiscale_audit import WORKSPACE, geometry_metrics, sha
from .shell_genome import graph
from .shell_genome_v2 import realize
from .validation import barrier


def east_clearance_loop(layout):
    gates = [p for p in layout["portals"] if p["kind"]!="break"]
    blocked = [barrier(p) for p in layout["portals"] if p["kind"]!="normal"]
    solid = unary_union([shape(layout["base_obstacles"]),*blocked])
    free = shape(layout["floor"]).difference(solid.buffer(.375))
    rooms = {r["id"]:Polygon(r["polygon"]) for r in layout["rooms"]}
    components = {k:[p for p in parts(poly.intersection(free)) if p.geom_type=="Polygon"]
                  for k,poly in rooms.items()}
    for cycle in layout["metrics"]["east_cycles"]:
        sides = []
        for a,b in zip(cycle,cycle[1:]+cycle[:1]):
            choices = set()
            for p in gates:
                if {p["a"],p["b"]}!={a,b}:
                    continue
                x,y = p["center"]
                nx,ny = p["normal"]
                for d in (.55,.75,1.):
                    for sign in (-1,1):
                        v = Point(x+sign*nx*d,y+sign*ny*d)
                        w = Point(x-sign*nx*d,y-sign*ny*d)
                        if not free.covers(LineString([v,w])):
                            continue
                        choices.update((i,j,p["id"]) for i,A in enumerate(components[a]) if A.covers(v)
                                       for j,B in enumerate(components[b]) if B.covers(w))
            sides.append(choices)
        for start in sorted({i for i,_,_ in sides[0]}):
            reached = {start:[]}
            for choices in sides:
                reached = {j:[*reached[i],portal] for i,j,portal in sorted(choices) if i in reached}
            if start in reached:
                return {"rooms":cycle,"portals":reached[start]}
    return None


def verify_rebuild(row):
    rebuilt = realize(row["child_genome"])
    if rebuilt["package_hash"]!=row["package_hash"] or rebuilt["layout"]["layout_hash"]!=row["layout"]["layout_hash"]:
        raise ValueError("v2_archive_replay_mismatch:"+row["id"])
    return {"id":row["id"],"package_hash":rebuilt["package_hash"],"layout_hash":rebuilt["layout"]["layout_hash"]}


def verify(output,workers):
    registration = read(output/"registration.json")
    summary = read(output/"summary.json")
    parents = {key:read(output/"parents"/f"{key}.json") for key in registration["parents"]}
    rows = [read(p) for p in sorted((output/"requests").glob("*.json"))]
    if (len(rows)!=600 or summary["registration_sha256"]!=sha(output/"registration.json")
            or any(p["package_hash"]!=registration["parents"][k]["package_hash"] for k,p in parents.items())):
        raise ValueError("geometry_evidence_index_changed")
    witnesses,counters,selected = {},Counter(),{}
    for row in rows:
        if row["status"]!="valid":
            continue
        child = row["layout"]
        parent = parents[row["parent_id"]]["layout"]
        witness = east_clearance_loop(child)
        if witness is None:
            raise ValueError("east_cycle_without_continuous_player_clearance:"+row["id"])
        witnesses[row["id"]] = witness
        if geometry_metrics(parent,child)["signature_2cm"]!=row["metrics"]["signature_2cm"]:
            raise ValueError("geometry_signature_mismatch:"+row["id"])
        n = len(child["rooms"])-len(parent["rooms"])
        counters[row["arm"],"room_count_delta",n] += 1
        counters[row["arm"],"changes_unlabelled_graph",not nx.is_isomorphic(graph(parent),graph(child))] += 1
        if row["arm"]=="B":
            selected.setdefault((row["parent_id"],row["requested_operator"]),row)
    if len(witnesses)!=sum(group["valid"] for group in summary["arms"].values()):
        raise ValueError("audited_layout_count_mismatch")
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rebuilt = list(pool.map(verify_rebuild,selected.values()))
    result = {"schema":"phase71-geometry-verification/1","summary_sha256":sha(output/"summary.json"),
              "reconstruction_count":len(rebuilt),"bifurcation_checks":rebuilt,"east_clearance_witnesses":witnesses,
              "v1_migrations":len(parents),"deltas":[[a,k,v,n] for (a,k,v),n in sorted(counters.items())]}
    write(output/"verification.json",result)
    print(f"{len(witnesses)} clearance loops and {len(rebuilt)} V2 child rebuilds verified",flush=True)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--run",default="phase71_multiscale_geometry_v1")
    parser.add_argument("--workers",type=int,choices=range(1,9),default=4)
    args=parser.parse_args()
    verify(WORKSPACE/"geometry"/args.run,args.workers)
