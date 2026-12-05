"""Registered, resumable geometry-only comparison of V1 and V2 shell operators."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from csv import DictWriter
from functools import lru_cache
from hashlib import sha256
from math import atan2, degrees, dist
from pathlib import Path
from random import Random
from statistics import median
from time import perf_counter

import networkx as nx
import shapely
from shapely.affinity import rotate, translate
from shapely.geometry import Polygon, shape

from .common import ROOT, digest, read, write
from .multiscale_operators import OPERATORS, mutate_geometry
from .shell_genome import graph
from .shell_genome_v2 import migrate, realize
from .single_parent.experiment import writer_lock
from .single_parent.operators import edit


WORKSPACE = ROOT.parent / "04_PCG实验输出"
CONFIG = ROOT / "configs/phase71_multiscale_geometry.json"
BASELINE = WORKSPACE / "runs/shell_sampling_focused_g20_v1/config_snapshot.json"


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def register(config):
    spec = read(config)
    source = WORKSPACE / "learning" / spec["source_run"]
    tree = source / "edit_tree.json"
    archive = {row["id"]:row for row in read(tree)["nodes"]}
    parents = {}
    for key in spec["parent_ids"]:
        row = archive[key]
        name = str(row["seed"])+".json"
        path = source / "packages" / row["layout_hash"] / name
        packet = read(path)
        if packet["layout"]["layout_hash"]!=row["layout_hash"] or digest(row["genome"])!=row["genome_hash"]:
            raise ValueError("archived_parent_identity_changed:"+key)
        parents[key] = {k:row.get(k) for k in ("seed","layout_hash","genome_hash","parent_id","action")}
        parents[key].update(package_sha256=sha(path),package_hash=packet["package_hash"])
    base = read(BASELINE)
    control = {k:base[k] for k in ("max_repairs","full_edit_probability","diff_edits","full_edit_regions")}
    count = len(parents)*len(OPERATORS)*spec["requests_per_operator_and_parent"]
    budget = spec["budgets"]
    if (spec["schema"]!="phase71-multiscale-geometry/1" or len(parents)!=10 or count!=300
            or budget["A_local_requests"]!=count or budget["B_multiscale_requests"]!=count
            or any(budget[k]!=0 for k in ("godot_battles","depthmap_calls","evolution_requests","training_runs"))
            or control["max_repairs"]!=spec["attempt_limit"] or spec["macro_min_delta_m2"]!=.10):
        raise ValueError("invalid_preregistered_geometry_budget")
    modules = ["shell_layout.py","shell_genome.py","shell_genome_v2.py","shell_openings.py","room_limits.py",
               "multiscale_operators.py","multiscale_audit.py","godot_export.py","navigation.py","validation.py",
               "single_parent/operators.py","single_parent/run.py"]
    return {"spec":spec,"control":control,"parents":parents,"source_tree_sha256":sha(tree),
            "baseline_config_sha256":sha(BASELINE),"config_sha256":sha(config),"shapely_version":shapely.__version__,
            "geos_version":shapely.geos_version_string,"networkx_version":nx.__version__,
            "sources":{k:sha(ROOT/"full_pcg"/k) for k in modules},
            "inputs":{k:sha(ROOT/k) for k in ("configs/full_pcg_v2.json","data/shell_source_v2.json",
                                            "data/reviewed_shell_partitions.json","combat_pcg/window_v1.json")}}


@lru_cache(maxsize=3)
def load_parent(source_name, identity):
    source = WORKSPACE/"learning"/source_name
    row = next(n for n in read(source/"edit_tree.json")["nodes"] if n["id"]==identity)
    packet = read(source/"packages"/row["layout_hash"]/(str(row["seed"])+".json"))
    genome,rebuilt = migrate(row["genome"],packet)
    if realize(genome)["package_hash"]!=packet["package_hash"]:
        raise ValueError("migration_packet_hash_changed")
    return row,genome,rebuilt


def edge_lengths(poly):
    points = list(poly.simplify(1e-6).exterior.coords)
    return sorted([(dist(a,b),degrees(atan2(b[1]-a[1],b[0]-a[0]))) for a,b in zip(points,points[1:])],
                  reverse=True)


def same_rigid_shape(a,b):
    if abs(a.area-b.area)>1e-5 or abs(a.length-b.length)>1e-5:
        return False
    first,second = edge_lengths(a),edge_lengths(b)
    if not first or not second or abs(first[0][0]-second[0][0])>1e-5:
        return False
    a = translate(a,-a.centroid.x,-a.centroid.y)
    b = translate(b,-b.centroid.x,-b.centroid.y)
    length,bearing = second[0]
    return any(a.symmetric_difference(rotate(b,angle-bearing+flip,origin=(0,0))).area<1e-5
               for size,angle in first if abs(size-length)<1e-5 for flip in (0,180))


def layout_signature(layout, step):
    polygons = [shapely.normalize(shapely.set_precision(Polygon(room["polygon"]).simplify(1e-6),step)).wkb_hex
                for room in layout["rooms"]]
    portals = [(sorted((p["a"],p["b"])),p["kind"],[round(x/step) for x in p["center"]],round(p["width"]/step))
               for p in layout["portals"]]
    return digest({"rooms":sorted(polygons),"ports":sorted(portals)})


def geometry_metrics(before,after):
    old,new = (shape(x["floor"]) for x in (before,after))
    old_rooms = {r["id"]:Polygon(r["polygon"]) for r in before["rooms"]}
    new_rooms = {r["id"]:Polygon(r["polygon"]) for r in after["rooms"]}
    inherited = old_rooms.keys() & new_rooms.keys()
    unchanged = sorted(k for k in inherited if old_rooms[k].symmetric_difference(new_rooms[k]).area<1e-6)
    delta = old.symmetric_difference(new).area
    return {"symmetric_difference_m2":delta,"shell_iou":old.intersection(new).area/old.union(new).area,
            "shell_area":new.area,"net_area":after["metrics"]["net_area"],"aspect":after["metrics"]["aspect"],
            "hall_aspect":after["metrics"]["hall_aspect"],"turns":len(edge_lengths(new)),
            "rigid_shape_changed":delta>=.10 and not same_rigid_shape(old,new),
            "rooms":len(new_rooms),"cycles":after["topology"]["cycles"],"inherited_ids":len(inherited),
            "original_rooms":len(old_rooms),"unchanged_ids":unchanged,
            "edges":sorted(tuple(sorted(x)) for x in graph(after).edges),
            "nodes":sorted(new_rooms),"opening_count":len(after["portals"]),
            "signature_2cm":layout_signature(after,.02)}


def static_package(packet):
    layout = packet["layout"]
    links = {(link["role"],link["portal"]):link["kind"] for link in packet["links"]}
    if any(not packet["navigation"][role] for role in ("player","boss")):
        raise ValueError("empty_role_navigation")
    for p in layout["portals"]:
        if any(links.get((role,p["id"]))!=p["kind"] for role in ("player","boss")):
            raise ValueError("exported_link_type_changed:"+p["id"])
    if any(layout["validation"]["states"][state]["total"]!=len(layout["validation"]["states"][state]["rooms_reached"])
           for state in ("initial_player","all_open_player","all_open_boss")):
        raise ValueError("static_navigation_reachability")
    return {"player_triangles":len(packet["navigation"]["player"]),"boss_triangles":len(packet["navigation"]["boss"]),
            "links":len(links),"boss_smash_schedule":layout["validation"]["smash_order"],
            "portal_types":dict(Counter(p["kind"] for p in layout["portals"])),
            "left_ring_vertices":len(layout["metrics"]["left_loop"]),"east_cycles":layout["metrics"]["east_cycles"]}


def execute_parent(output, registration, identity):
    spec = registration["spec"]
    row,genome,base = load_parent(spec["source_run"],identity)
    parent = {k:row[k] for k in ("id","seed","layout_hash","genome")}
    preview = output/"parents"/f"{identity}.json"
    write(preview,{"genome":genome,"layout":base["layout"],"package_hash":base["package_hash"]})
    for label in OPERATORS:
        for trial in range(spec["requests_per_operator_and_parent"]):
            random_key = f"{spec['random_seed']}:{identity}:{label}:{trial}"
            for arm in ("A","B"):
                key = f"{identity}-{label}-{trial:02}-{arm}"
                path = output/"requests"/f"{key}.json"
                if path.is_file():
                    continue
                start = perf_counter()
                if arm=="A":
                    detail,packet = edit(parent,base,Random(random_key),registration["control"])
                    child = detail.pop("genome")
                    detail["attempts"] = detail["checks"]
                    if not detail["operations"]:
                        packet = None
                else:
                    child,packet,detail = mutate_geometry(genome,base,label,random_key,spec["attempt_limit"])
                elapsed = perf_counter()-start
                record = {"id":key,"parent_id":identity,"parent_layout_hash":row["layout_hash"],
                          "requested_operator":label if arm=="B" else "legacy_local","paired_slot":label,
                          "random_key":random_key,"arm":arm,"child_genome":child,"detail":detail,
                          "generation_seconds":elapsed}
                if packet:
                    layout = packet["layout"]
                    metrics = geometry_metrics(base["layout"],layout)
                    metrics["static"] = static_package(packet)
                    if arm=="B" and label!="region_repartition" and not metrics["rigid_shape_changed"]:
                        raise ValueError("accepted_macro_did_not_change_shape:"+key)
                    record.update(status="valid",metrics=metrics,layout=layout,package_hash=packet["package_hash"])
                else:
                    record["status"] = "invalid"
                write(path,record)
    print(f"{identity}: archived 60 paired geometry requests",flush=True)


def topology_classes(rows):
    classes = {}
    for row in rows:
        m = row["metrics"]
        graph = nx.Graph()
        graph.add_nodes_from(m["nodes"])
        graph.add_edges_from(m["edges"])
        # Weisfeiler-Lehman is only a prefilter for exact graph isomorphism.
        bucket = classes.setdefault(nx.weisfeiler_lehman_graph_hash(graph),[])
        if not any(nx.is_isomorphic(graph, known) for known in bucket):
            bucket.append(graph)
    return sum(map(len,classes.values()))


def summarize(rows):
    valid = [r for r in rows if r["status"]=="valid"]
    from_failure = [r for r in valid if r["detail"]["failures"]]
    signatures = {r["metrics"]["signature_2cm"] for r in valid}
    def limits(key):
        sample = [r["metrics"][key] for r in valid]
        return [min(sample),median(sample),max(sample)] if sample else None
    return {"requests":len(rows),"valid":len(valid),"invalid":len(rows)-len(valid),
            "valid_rate":len(valid)/len(rows),"repaired_valid":len(from_failure),
            "requests_with_failed_attempts":sum(bool(r["detail"]["failures"]) for r in rows),
            "rejected_attempts":sum(len(r["detail"]["failures"]) for r in rows),
            "mean_attempts":sum(r["detail"]["attempts"] for r in rows)/len(rows),
            "failure_reasons":dict(Counter(f["issue"] for r in rows for f in r["detail"]["failures"])),
            "seconds_total":sum(r["generation_seconds"] for r in rows),
            "seconds_median":median(r["generation_seconds"] for r in rows),
            "valid_rigid_shape_changes":sum(r["metrics"]["rigid_shape_changed"] for r in valid),
            "geometry_signatures_2cm":len(signatures),"repeat_signatures_2cm":len(valid)-len(signatures),
            "topology_classes":topology_classes(valid),
            "unchanged_rooms_fraction":sum(len(r["metrics"]["unchanged_ids"])/r["metrics"]["original_rooms"] for r in valid)/max(1,len(valid)),
            "inherited_id_fraction":sum(r["metrics"]["inherited_ids"]/r["metrics"]["original_rooms"] for r in valid)/max(1,len(valid)),
            "realized_methods":dict(Counter(r["detail"].get("parameter_edit",{}).get("method",
                                  r["detail"].get("parameter_edit",{}).get("axis",r["requested_operator"])) for r in valid)),
            "distribution":{k:limits(k) for k in ("rooms","cycles","shell_area","net_area","hall_aspect","aspect",
                                                  "turns","symmetric_difference_m2","shell_iou","opening_count")}}


def collect(output,register):
    spec = register["spec"]
    requests = output/"requests"
    rows = [read(requests/f"{parent}-{op}-{trial:02}-{arm}.json") for parent in spec["parent_ids"] for op in OPERATORS
            for trial in range(spec["requests_per_operator_and_parent"]) for arm in ("A","B")]
    arms = {a:summarize([r for r in rows if r["arm"]==a]) for a in ("A","B")}
    individual = {o:summarize([r for r in rows if r["requested_operator"]==o]) for o in OPERATORS}
    if any(r["detail"]["attempts"]>spec["attempt_limit"] for r in rows):
        raise ValueError("proposal_retry_budget_exceeded")
    sample = []
    for operator in OPERATORS:
        matching = [r for r in rows if r["requested_operator"]==operator and r["status"]=="valid"]
        if matching:
            selected = max(matching,key=lambda r:(r["metrics"]["symmetric_difference_m2"],
                           r["metrics"]["rooms"],r["id"]))
            before = read(output/"parents"/f"{selected['parent_id']}.json")
            rebuilt = realize(selected["child_genome"])
            if rebuilt["package_hash"]!=selected["package_hash"]:
                raise ValueError("selected_v2_reconstruction_failed")
            sample.append({"id":selected["id"],"parent":selected["parent_id"],"detail":selected["detail"],
                           "before":outline(before["layout"]),"after":outline(selected["layout"]),
                           "before_package_hash":before["package_hash"],"after_package_hash":selected["package_hash"]})
    write(output/"examples.json",sample)
    write(output/"summary.json",{"schema":spec["schema"],"registration_sha256":sha(output/"registration.json"),
                                "arms":arms,"operators":individual,"threshold":spec["minimum_valid_rate"],
                                "validity_gate_passed":arms["B"]["valid_rate"]>=spec["minimum_valid_rate"],
                                "representative_rebuilds":len(sample),"requests":len(rows),"budgets":spec["budgets"]})
    csv_path = output/"requests.csv"
    fields = ["id","arm","parent_id","requested_operator","status","generation_seconds","attempts","issues","package_hash",
              "shell_area","net_area","hall_aspect","rooms","cycles","shell_iou","symmetric_difference_m2",
              "rigid_shape_changed","signature_2cm"]
    with csv_path.open("w",newline="",encoding="utf-8") as stream:
        writer = DictWriter(stream,fieldnames=fields,extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row | row.get("metrics",{}) | {"attempts":row["detail"]["attempts"],
                           "issues":" | ".join(f["issue"] for f in row["detail"]["failures"])})
    print(f"Geometry acceptance: {arms['B']['valid']}/300 V2; {arms['A']['valid']}/300 V1",flush=True)


def outline(layout):
    return {"shell":layout["floor"],"rooms":[{k:r[k] for k in ("id","polygon")} for r in layout["rooms"]],
            "portals":[{k:p[k] for k in ("id","kind","a","b","segment")} for p in layout["portals"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("register","run","verify"))
    parser.add_argument("--config",type=Path,default=CONFIG)
    parser.add_argument("--workers",type=int,default=4,choices=range(1,9))
    args = parser.parse_args()
    registration = register(args.config)
    output = WORKSPACE/"geometry"/registration["spec"]["run_id"]
    with writer_lock(output):
        record = output/"registration.json"
        if record.exists():
            if digest(read(record))!=digest(registration):
                raise ValueError("registration_inputs_changed")
        elif args.mode=="verify":
            raise ValueError("geometry_registration_missing")
        else:
            write(record,registration)
        if args.mode=="register":
            print(record,flush=True)
            return
        if args.mode=="run":
            with ProcessPoolExecutor(max_workers=args.workers) as pool:
                jobs = [pool.submit(execute_parent,output,registration,key) for key in registration["parents"]]
                for job in jobs:
                    job.result()
        collect(output,registration)


if __name__ == "__main__":
    main()
