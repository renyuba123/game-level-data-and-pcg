"""Pack existing receipts and verify the paired archive without proposing any edits."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from .common import digest, read, write
from .constrained_audit import BASE, METRICS, OPS, OUT, distribution, parent_file
from .constrained_shell import signature
from .multiscale_audit import static_package
from .multiscale_verify import east_clearance_loop
from .shell_genome_v2 import realize


def pack():
    reg = read(OUT / "registration.json")
    records = {p.stem: read(p) for p in sorted((OUT / "requests").glob("*.json"))}
    if len(records) != 356 or any((OUT / "requests").glob("*.pending")):
        raise ValueError("incomplete receipt ledger")
    archive = {"parents": {k: read(parent_file(k))["genome"] for k in reg["parents"]},
               "records": records}
    dest = OUT / "receipts.json.gz"
    tmp = dest.with_suffix(".tmp")
    raw = json.dumps(archive, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    tmp.write_bytes(gzip.compress(raw.encode(), mtime=0))
    tmp.replace(dest)


def replay(archive, pairs, registration):
    known = set(registration["historical_signatures"])
    genomes = dict(archive["parents"])
    ancestors = {k: {signature(realize(g)["layout"])} for k, g in genomes.items()}
    checked = Counter()
    records = archive["records"]
    if len(pairs) != 356 or {r["id"] for r in pairs} != set(records):
        raise ValueError("request IDs do not match the paired ledger")
    for row in pairs:
        key = row["id"]
        rec = records[key]
        if rec["combat_requests"] or not 0 <= row["attempts"] <= 8:
            raise ValueError(f"{key}: budget")
        if row["status"] == "blocked_dependency":
            if rec.get("genome") or row["attempts"]:
                raise ValueError(f"{key}: blocked slot produced geometry")
            continue
        parent = rec["parent_id"]
        if digest(genomes[parent]) != rec["parent_genome"]:
            raise ValueError(f"{key}: parent lineage")
        if row["legal"] != ("genome" in rec):
            raise ValueError(f"{key}: missing legal receipt")
        if not row["legal"]:
            continue
        child = rec["genome"]
        packet = realize(child)
        sig = signature(packet["layout"])
        if (digest(child), packet["package_hash"], packet["layout_hash"], sig) != (
            row["child_genome"], row["package_hash"], rec["layout_hash"], row["signature"]
        ):
            raise ValueError(f"{key}: reconstruction mismatch")
        if sig in ancestors[parent] or (sig in known) != (row["status"] == "duplicate"):
            raise ValueError(f"{key}: cyclic lineage or incorrect novelty")
        static_package(packet)
        if not east_clearance_loop(packet["layout"]):
            raise ValueError(f"{key}: east loop clearance")
        known.add(sig)
        ancestors[key] = ancestors[parent] | {sig}
        genomes[key] = child
        checked["chain" if "_chain" in key else "matrix"] += 1
    return dict(checked)


def comparisons(pairs):
    old = {r["id"]: r for r in read(BASE / "summary.json")["entries"]}
    result = {}
    for op in OPS:
        rows = [r for r in pairs if "_chain" not in r["id"] and r["operator"] == op]
        previous = [old[r["id"]] for r in rows]
        result[op] = {}
        for label, group in (("previous", previous), ("current", rows)):
            success = [r for r in group if r["status"] in ("valid", "duplicate")]
            result[op][label] = {
                "valid": len(success),
                "distinct": len({r.get("signature", r.get("signature_2cm")) for r in success}),
                "non_isomorphic_to_parent": sum(not r["isomorphic"] for r in success),
                "attempts": sum(r["attempts"] for r in group),
                "worker_seconds": sum(r["seconds"] for r in group),
                "geometry": {k: distribution([r[k] for r in success]) for k in METRICS},
            }
        result[op]["paired_outcomes"] = dict(Counter(
            f"{a['status']} -> {b['status']}" for a, b in zip(previous, rows, strict=True)
        ))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", action="store_true", help="bundle the completed local receipts first")
    args = parser.parse_args()
    if args.pack:
        pack()
    with gzip.open(OUT / "receipts.json.gz", "rt", encoding="utf8") as stream:
        archive = json.load(stream)
    rows = read(OUT / "pairs.json")
    reg = read(OUT / "registration.json")
    verified = replay(archive, rows, reg)
    write(OUT / "comparison.json", {"registered_inputs": digest(reg), "replayed": verified,
                                    "operators": comparisons(rows)})
    print("Rebuilt and statically checked", verified, flush=True)


if __name__ == "__main__":
    main()
