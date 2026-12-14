"""Resume the registered three-arm Phase 7.3 engineering comparison."""
import argparse
from pathlib import Path
from random import Random
from time import perf_counter
from .phase73_integrity import budget, decision, registration_check
from .phase73_engine import find_engine

from .common import ROOT, digest, read, write
from .constrained_audit import OUT as CONSTRAINT_ARCHIVE
from .multiscale_audit import WORKSPACE, layout_signature, sha
from .phase73_dispatch import dispatch
from .phase73_preflight import verify as verify_initial
from .phase73_schedule import schedules
from .shell_genome_v2 import realize
from .shell_pilot import pareto, select
from .single_parent.experiment import writer_lock
from .single_parent.operators import sampling_pool
from .single_parent.sampling import focused_pool, focused_slots
from .viewer.multiscale_archive import MultiscaleArchive

OUT = WORKSPACE / "runs/phase73_coarse_v1"
GODOT = Path("D:/steam/steamapps/common/Godot Engine/godot.windows.opt.tools.64.exe")


def cohort():
    archive = MultiscaleArchive()
    result, protocol = archive.comparison()
    nodes = {r["id"]: r for r in result["nodes"]}
    rows = []
    for index, identity in enumerate(read(ROOT / "configs/phase73_search.json")["initial_nodes"]):
        node = nodes[identity]
        if node["arm"] == "parent":
            genome = read(archive.geometry / "parents" / (identity + ".json"))["genome"]
        else:
            genome = read(archive.geometry / "requests" / (node["geometry_request"] + ".json"))["child_genome"]
        packet = realize(genome)
        rows.append({"id": f"initial-{index:02}", "source_id": identity, "parents": [],
                     "genome": genome, "layout_hash": packet["layout_hash"],
                     "package_hash": packet["package_hash"], "status": "COMPLETE_DRAFT",
                     "scores": node["scores"], "Q": node["Q"], "evidence_reused": True})
    return rows, protocol


def run():
    from learning_pcg.pcgrl.v2.multiscale_nav4 import frozen_base
    from .phase73_nav4 import Nav4Evaluator

    cfg_path = ROOT / "configs/phase73_search.json"
    cfg = read(cfg_path)
    require_cap = cfg["generations"] * cfg["offspring_per_generation"] * 3
    if require_cap != cfg["max_new_offspring_requests"]:
        raise ValueError("offspring request budget differs")
    verify_initial()
    initial, source_protocol = cohort()
    frozen = frozen_base(read(ROOT / "configs/phase72_multiscale_nav4.json"))
    scheduler = schedules(cfg)
    registration = {"schema": cfg["schema"], "config": cfg, "initial": [r["layout_hash"] for r in initial],
                    "source_protocol_hash": sha(MultiscaleArchive().trial / "evaluation_protocol.json"),
                    "code": {name: sha(ROOT / "full_pcg" / name) for name in
                             ("phase73_run.py", "phase73_nav4.py", "phase73_dispatch.py", "phase73_schedule.py", "phase73_engine.py", "phase73_integrity.py",
                              "constrained_shell.py", "constrained_regions.py", "mixed_shell.py",
                              "shell_genome_v2.py", "shell_pilot.py")},
                    "backend_sha256": sha(ROOT / "learning_pcg/pcgrl/v2/multiscale_nav4.py"),
                    "schedule": scheduler, "formal_selection_allowed": False}
    constraints = read(CONSTRAINT_ARCHIVE / "registration.json")
    with writer_lock(OUT):
        registration_check(OUT, registration)
        print("Budget on entry", budget(OUT, cfg), flush=True)
        evaluator = Nav4Evaluator(OUT, find_engine(GODOT), frozen, source_protocol,
                                  cfg["max_depthmap_calls"], cfg["max_godot_episodes"])
        for arm in ("A", "B", "C"):
            records = {r["id"]: dict(r) for r in initial}
            survivors = list(records)
            signatures = {layout_signature(realize(r["genome"])["layout"], .02) for r in initial}
            ancestry = {r["id"]: {layout_signature(realize(r["genome"])["layout"], .02)} for r in initial}
            directions = {}
            first = {"generation": 0, "requests": initial, "survivors": survivors,
                     "current_pareto": pareto(initial), "synthetic": False}
            first_path = OUT / arm / "generation_00.json"
            if first_path.exists() and digest(read(first_path)) != digest(first):
                raise ValueError("initial generation archive differs")
            if not first_path.exists():
                write(first_path, first)
            for generation, scales in enumerate(scheduler[arm], 1):
                rows = []
                focus_slots = focused_slots(cfg, generation)
                for slot, scale in enumerate(scales):
                    path = OUT / arm / "requests" / f"{generation:02}-{slot:02}.json"
                    pool = sampling_pool(records.values())
                    focused = focused_pool(records, [records[i] for i in survivors], pool)
                    ids = {p["id"] for p in focused}
                    candidates = focused if slot in focus_slots else [p for p in pool if p["id"] not in ids]
                    candidates = candidates or pool
                    key = f'{cfg["optimizer_seed"]}:{generation}:{slot}'
                    rng = Random(key)
                    chosen = rng.choices(candidates, weights=[p["weight"] for p in candidates], k=1)[0]
                    source = records[chosen["id"]]
                    used = directions.setdefault(source["layout_hash"], set())
                    operator = "local" if arm == "A" else rng.choice(cfg["operator_pools"][scale])
                    saved = path.exists()
                    pending = path.with_suffix(".pending.json")
                    if saved:
                        row = read(path)
                        if row["parents"] != [source["id"]] or row["random_key"] != key:
                            raise ValueError("saved request differs from deterministic parent")
                    else:
                        if pending.exists():
                            row = read(pending)
                            if row["parents"] != [source["id"]] or row["random_key"] != key:
                                raise ValueError("pending request differs from deterministic parent")
                            packet = realize(row["genome"])
                            if packet["package_hash"] != row["package_hash"]:
                                raise ValueError("pending candidate changed")
                        else:
                            marker = path.with_suffix(".geometry_started")
                            if marker.exists():
                                raise ValueError("interrupted geometry slot requires audit before resuming: " + str(marker))
                            marker.parent.mkdir(parents=True, exist_ok=True)
                            marker.touch(exist_ok=False)
                            started = perf_counter()
                            child, packet, detail = dispatch({"operator": operator, "scale": scale, "key": key},
                                                            source["genome"], realize(source["genome"]),
                                                            constraints, signatures, used, ancestry[source["id"]])
                            row = {"id": f"{arm}-{generation}-{slot:02}", "parents": [source["id"]],
                                   "geometry_seconds": perf_counter()-started,
                                   "parent_layout_hash": source["layout_hash"], "random_key": key,
                                   "detail": detail, "status": "INVALID", "layout_hash": None}
                            if packet and detail["status"] == "valid":
                                row.update(genome=child, layout_hash=packet["layout_hash"],
                                           package_hash=packet["package_hash"])
                                # Persist the exact proposal before any expensive operation.
                                write(pending, row)
                            else:
                                write(path, row)
                            marker.unlink()
                    if (row["id"] != f"{arm}-{generation}-{slot:02}" or row["parent_layout_hash"] != source["layout_hash"]
                            or row["detail"]["planned_operator"] != operator
                            or row["detail"]["planned_scale"] != scale
                            or not 0 <= row["detail"]["attempts"] <= cfg["attempt_limit"]):
                        raise ValueError("request identity or budget changed")
                    used.update(row["detail"].get("used_directions", []))
                    if row.get("genome"):
                        packet = realize(row["genome"])
                        if packet["package_hash"] != row["package_hash"] or packet["layout_hash"] != row["layout_hash"]:
                            raise ValueError("descendant reconstruction differs")
                        proposal = read(pending)
                        if any(digest(row.get(k)) != digest(v) for k,v in proposal.items() if k != "status"):
                            raise ValueError("proposal differs from committed request")
                        score = evaluator.evaluate(packet, cache_only=saved)
                        fields = decision(OUT, packet["layout_hash"], score)
                        if saved and any(row.get(k) != v for k,v in fields.items()):
                            raise ValueError("committed result differs from certificate")
                        row.update(fields)
                        sig = layout_signature(packet["layout"], .02)
                        signatures.add(sig)
                        ancestry[row["id"]] = ancestry[source["id"]] | {sig}
                    if not saved:
                        write(path, row)
                        print(row["id"], row["status"], flush=True)
                    rows.append(row)
                records.update({r["id"]: r for r in rows})
                survivors = [r["id"] for r in select([records[i] for i in survivors] + rows, cfg["population"])]
                generation_row = {"generation": generation, "requests": rows, "survivors": survivors,
                                  "current_pareto": pareto([records[i] for i in survivors]),
                                  "cumulative_pareto": pareto(records.values()), "synthetic": False}
                destination = OUT / arm / f"generation_{generation:02}.json"
                if destination.exists() and digest(read(destination)) != digest(generation_row):
                    raise ValueError("generation archive differs")
                if not destination.exists():
                    write(destination, generation_row)
                print(arm, generation, "committed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.parse_args()
    run()
