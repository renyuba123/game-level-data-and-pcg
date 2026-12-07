"""Isolated G0–G3 engineering smoke run. Scores are synthetic fixtures."""
from collections import Counter
from random import Random

from .coarse_audit import parent
from .common import ROOT, digest, read, write
from .constrained_audit import OUT as CONSTRAINT_ARCHIVE
from .multiscale_audit import WORKSPACE
from .multiscale_audit import layout_signature
from .phase73_dispatch import dispatch
from .phase73_schedule import schedules
from .shell_genome_v2 import realize
from .shell_pilot import eligible, pareto, select
from .single_parent.operators import sampling_pool
from .single_parent.sampling import focused_pool, focused_slots

OUT = WORKSPACE / "geometry/phase73_smoke_v3"
ROOTS = ("root-01.1", "root-07.1", "root-00.2", "root-01.2",
         "root-02", "root-03", "root-04.1", "root-05")


def fixture_scores(genome):
    """Stable synthetic values for plumbing tests only."""
    h = digest(genome)
    return {k: int(h[i:i+4], 16) / 65535 * 100 for k, i in zip("SFPD", (0, 4, 8, 12))}


def run():
    cfg = read(ROOT / "configs/phase73_search.json")
    schedule = schedules(cfg)
    registration = read(CONSTRAINT_ARCHIVE / "registration.json")
    cohort = []
    for index, root in enumerate(ROOTS):
        genome, packet = parent(root)
        cohort.append({"id": f"initial-{index:02}", "root": root, "parents": [],
                       "genome": genome, "layout_hash": packet["layout_hash"],
                       "package_hash": packet["package_hash"], "status": "COMPLETE_DRAFT",
                       "scores": fixture_scores(genome)})
    initial_hash = digest(cohort)
    write(OUT / "registration.json", {"synthetic": True, "config_hash": digest(cfg),
                                      "initial_hash": initial_hash, "roots": ROOTS,
                                      "schedule": schedule, "real_evaluation_requests": 0})
    for arm in ("A", "B", "C"):
        records = {r["id"]: dict(r) for r in cohort}
        survivors = list(records)
        seen = {layout_signature(realize(r["genome"])["layout"], .02) for r in cohort}
        direction_history = {}
        lineage = {r["id"]: {layout_signature(realize(r["genome"])["layout"], .02)} for r in cohort}
        write(OUT / arm / "generation_00.json", {"generation": 0, "requests": cohort,
              "survivors": survivors, "current_pareto": pareto(cohort), "synthetic": True})
        for generation, scales in enumerate(schedule[arm], 1):
            rows = []
            spec = {"optimizer_seed": cfg["optimizer_seed"], "population": cfg["population"]}
            focus_slots = focused_slots(spec, generation)
            for slot, scale in enumerate(scales):
                pool = sampling_pool(records.values())
                focused = focused_pool(records, [records[i] for i in survivors], pool)
                focus_ids = {p["id"] for p in focused}
                choices = focused if slot in focus_slots else [p for p in pool if p["id"] not in focus_ids]
                choices = choices or pool
                key = f'{cfg["optimizer_seed"]}:{generation}:{slot}'
                rng = Random(key)
                chosen = rng.choices(choices, weights=[p["weight"] for p in choices], k=1)[0]
                source = records[chosen["id"]]
                genome = source["genome"]
                packet = realize(genome)
                used = direction_history.setdefault(source["layout_hash"], set())
                operator = "local" if arm == "A" else rng.choice(cfg["operator_pools"][scale])
                request = {"operator": operator, "scale": scale, "key": key}
                child, new, detail = dispatch(request, genome, packet, registration, seen, used,
                                              lineage[source["id"]])
                used.update(detail.get("used_directions", []))
                identity = f"{arm}-{generation}-{slot:02}"
                row = {"id": identity, "parents": [source["id"]],
                       "parent_layout_hash": source["layout_hash"], "detail": detail,
                       "status": "INVALID", "layout_hash": None}
                if new and detail["status"] == "valid":
                    if realize(child)["package_hash"] != new["package_hash"]:
                        raise ValueError("child reconstruction differs")
                    signature = layout_signature(new["layout"], .02)
                    seen.add(signature)
                    lineage[identity] = lineage[source["id"]] | {signature}
                    row.update(genome=child, layout_hash=new["layout_hash"],
                               package_hash=new["package_hash"], status="COMPLETE_DRAFT",
                               scores=fixture_scores(child))
                rows.append(row)
            records.update({r["id"]: r for r in rows})
            combined = [records[i] for i in survivors] + rows
            survivors = [r["id"] for r in select(combined, cfg["population"])]
            write(OUT / arm / f"generation_{generation:02}.json",
                  {"generation": generation, "requests": rows, "survivors": survivors,
                   "current_pareto": pareto([records[i] for i in survivors]),
                   "cumulative_pareto": pareto(records.values()), "synthetic": True})
            print(arm, generation, Counter(r["detail"]["status"] for r in rows), flush=True)
    print("Synthetic smoke only; no Godot, DepthmapX, or actual scores.", flush=True)


if __name__ == "__main__":
    run()
