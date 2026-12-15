"""Reuse only the two fixed DXF reference point tables in local experiments."""

from hashlib import sha256
from pathlib import Path
import re

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.breeding.run import certificate
from full_pcg.common import read


STATES = ("initial", "all_open")


def bind(archive, seed, layout_hash, depthmap, grid):
    require(type(seed) is int and seed >= 0 and isinstance(layout_hash, str)
            and re.fullmatch(r"[a-f0-9]{64}", layout_hash), "invalid reference cache source identification")
    registration = read(archive / "registration.json")
    engine = file_hash(depthmap)
    require(registration["tools"]["depthmap"] == engine, "reference cache engine differs")
    proof = certificate(archive, {"seed": seed, "layout_hash": layout_hash})
    directory = Path("space") / layout_hash
    comparison = directory / "comparison.json"
    require(file_hash(archive / comparison) == read(proof)["files"][comparison.as_posix()],
            "reference cache source lacks intact certified spatial results")
    report = read(archive / comparison)
    files = {}
    for state in STATES:
        folder = directory / "reference" / state
        complete = read(archive / folder / "complete.json")
        require(complete["key"] == report[state]["reference_key"]
                and complete["recipe"]["grid"] == grid
                and complete["recipe"]["engine_sha256"] == engine
                and complete["point_count"] == report[state]["reference_count"],
                f"fixed reference recipe differs for {state}")
        for name in ("metrics.csv", "complete.json"):
            files[(Path(state) / name).as_posix()] = file_hash(archive / folder / name)
    return {"archive":str(archive), "seed":seed, "layout_hash":layout_hash, "files":files,
            "proof_sha256":file_hash(proof), "comparison_sha256":file_hash(archive / comparison)}


def load(binding):
    if not binding:
        return {}
    folder = Path(binding["archive"]) / "space" / binding["layout_hash"] / "reference"
    tables = {}
    for name, expected in binding["files"].items():
        payload = (folder / name).read_bytes()
        require(sha256(payload).hexdigest() == expected, f"fixed reference cache changed: {name}")
        tables[name] = payload
    return tables


def seed_reference(spatial, tables):
    if not tables or (spatial / "comparison.json").exists():
        return False
    for name, payload in tables.items():
        target = spatial / "reference" / name
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(target.suffix + ".prime")
        temp.write_bytes(payload)
        temp.replace(target)
    return True
