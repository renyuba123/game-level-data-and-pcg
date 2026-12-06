"""Materialize only verified Phase 7.2 layouts for the read-only Viewer."""

from gzip import compress
from hashlib import sha256
import json

from full_pcg.common import ROOT, read
from full_pcg.shell_genome_v2 import realize


FIELDS = ("layout_hash", "bounds", "floor", "walls", "rooms", "portals", "obstacles", "supplies", "spawn", "boss")


def main():
    root = ROOT.parent / "04_PCG实验输出" / "geometry" / "phase72_mixed_shell_v1"
    evidence = root / "compatibility.json"
    layouts = {}
    for row in read(evidence)["rows"]:
        if row["status"] != "valid":
            continue
        path = root / "genomes" / (row["id"].replace("/", "_") + ".json")
        packet = realize(read(path))
        if packet["package_hash"] != row["package_hash"] or packet["layout_hash"] != row["layout_hash"]:
            raise ValueError(f"Archived layout identity changed: {row['id']}")
        layouts[row["id"]] = {key: packet["layout"][key] for key in FIELDS}
    result = {"source_sha256": sha256(evidence.read_bytes()).hexdigest(), "layouts": layouts}
    target = root / "viewer_layouts.json.gz"
    temporary = target.with_suffix(".tmp")
    temporary.write_bytes(compress(json.dumps(result, separators=(",", ":")).encode(), mtime=0))
    temporary.replace(target)
    print(f"{len(layouts)} previously certified layouts, {target.stat().st_size:,} bytes", flush=True)


if __name__ == "__main__":
    main()
