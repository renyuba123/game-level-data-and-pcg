"""Audit archived plans and publish lightweight reproducible evidence without new proposals."""
import gzip
import json
from collections import Counter, defaultdict
from statistics import median

from shapely.geometry import Polygon
from .coarse_audit import OUT, GEOMETRY, WORKSPACE, measure
from .common import digest, read, write
from .multiscale_audit import sha

FIELDS = ("layout_hash","bounds","floor","walls","rooms","portals","obstacles","supplies","spawn","boss")


def wing_side(layout):
    rooms = {r["id"]:Polygon(r["polygon"]).centroid for r in layout["rooms"]}
    west = rooms["north"].y>rooms["left_inner"].y
    east = rooms["east_high"].y>rooms["hall"].y
    return ["north" if x else "south" for x in (west,east)]


def publish():
    reg = read(OUT/"registration.json")
    summary = read(OUT/"summary.json")
    hist = WORKSPACE/"learning"/reg["spec"]["root_run"]
    plane, full, records, genomes, scopes = {}, {}, {}, {}, defaultdict(Counter)
    def add(key,layout):
        plane[key] = {f:layout[f] for f in FIELDS}
    for n in read(hist/"edit_tree.json")["nodes"]:
        if n["id"] in reg["reference_hashes"]:
            l = read(hist/"packages"/n["layout_hash"]/f"{n['seed']}.json")["layout"]
            assert l["layout_hash"]==reg["reference_hashes"][n["id"]]
            add("init/"+n["id"],l)
    for key,filehash in reg["parents"].items():
        path = GEOMETRY/reg["spec"]["geometry_run"]/"parents"/f"{key}.json"
        assert sha(path)==filehash
        original = read(path)
        genomes[key] = {k:original[k] for k in ("genome","package_hash")}
        l = original["layout"]
        full[key] = l
        add(key,l)
    for r in summary["entries"]:
        item = read(OUT/"requests"/(r["id"]+".json"))
        records[r["id"]] = {k:v for k,v in item.items() if k not in ("genome","layout","static","metrics")}
        if r["status"]=="valid":
            l = item["layout"]
            assert l["layout_hash"]==r["layout_hash"] and digest(item["genome"])==item["detail"]["child_genome"]
            genomes[r["id"]] = {k:item[k] for k in ("genome","package_hash")}
            full[r["id"]] = l
            add(r["id"],l)
    for r in summary["entries"]:
        if r["status"]!="valid":
            continue
        a,b = full[r["parent_id"]],full[r["id"]]
        detail = records[r["id"]]["detail"]
        detail.pop("metrics",None)
        detail["wing_orientation"] = [wing_side(a),wing_side(b)]
        if r["operator"]=="macro_resampling" and "_chain" not in r["id"]:
            scopes["macro_methods"][detail["parameters"].get("method","splice_sampled_half")] += 1
    legacy = defaultdict(list)
    for path in (GEOMETRY/reg["spec"]["geometry_run"]/"requests").glob("*.json"):
        row = read(path)
        if row["status"]=="valid":
            metrics = measure(full[row["parent_id"]],row["layout"])
            legacy[row["requested_operator"]].append(metrics)
    scopes["legacy"] = {k:{f:median(r[f] for r in rows) for f in
                    ("shell_iou","aligned_xor","partition_xor_m2","edge_edits")} for k,rows in legacy.items()}
    scopes["reference_medians"] = {k:median(r[k] for r in reg["reference"]) for k in
                                   ("shell_iou","aligned_xor","partition_xor_m2","edge_edits")}
    scopes["completed_chains"] = {}
    for idx,seq in enumerate(reg["spec"]["chains"]):
        scopes["completed_chains"][str(idx)] = sum(f"{root}_chain{idx}_{len(seq)-1}" in full for root in reg["spec"]["chain_parents"])
    scopes["checked_valid"] = len(full)-len(reg["parents"])
    bundle = {"summary_sha256":sha(OUT/"summary.json"),"layouts":plane,"records":records}
    path = OUT/"plans.json.gz"
    data = gzip.compress(json.dumps(bundle,separators=(",",":"),allow_nan=False).encode(),mtime=0)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    scopes["bundle_sha256"] = sha(path)
    archive = OUT/"genomes.json.gz"
    staged = archive.with_suffix(".tmp")
    staged.write_bytes(gzip.compress(json.dumps(genomes,separators=(",",":"),allow_nan=False).encode(),mtime=0))
    staged.replace(archive)
    scopes["genome_archive_sha256"] = sha(archive)
    from .coarse_dispatch import simulate
    from .common import ROOT
    simulated = simulate(reg["spec"],read(ROOT/"configs/coarse_operator_pools.json"))
    for actual,planned in zip(simulated["generations"],summary["scheduler"],strict=True):
        assert actual["dispatched"] == {k:v for k,v in planned["allocated"].items() if v}
    write(OUT/"scheduler.json",simulated)
    write(OUT/"comparison.json",dict(scopes))
    print("Validated plans",scopes["checked_valid"],"packed bytes",len(data))


if __name__=="__main__":
    publish()
