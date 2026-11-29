"""Replay one exploratory slot per archived generation with a topology-aware parent draw."""

import argparse
from collections import Counter
from pathlib import Path
from random import Random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from full_pcg.common import read, write
from full_pcg.single_parent.operators import archive_reference_slots, edit
from full_pcg.single_parent.sampling import focused_pool
from full_pcg.single_parent.topology import Topologies, check_edits, sample_novel
from full_pcg.viewer.archive import Archive


def find_novel_edit(parent, packet, finder, previous_classes, rng, limit):
    child, result, attempts = check_edits(parent, packet, finder, previous_classes, rng, limit)
    return {"layout_hash":result["layout"]["layout_hash"] if result else None,
            "genome":child, "attempts":attempts} if result else {"layout_hash":None,"attempts":attempts}


def probe(root):
    archive = Archive(root)
    spec = archive.config
    if spec.get("sampling") != "focused" or spec.get("operator_credit") or spec.get("targeting"):
        raise ValueError("the probe requires an unmodified B archive")
    generations, all_rows = archive.arms["genetic"]
    finder = Topologies()
    history, classes, usage, attempts = {}, {}, Counter(), []
    for n, generation in generations.items():
        raw = read(root / "genetic" / f"generation_{n:02}.json")
        cohort = [all_rows[key] for key in generation.requests]
        if n:
            pool = raw["parent_pool"]
            prior_survivors = [history[key] for key in generations[n - 1].survivors]
            focus = {entry["id"] for entry in focused_pool(history, prior_survivors, pool)}
            explore = [entry for entry in pool if entry["id"] not in focus]
            current = {classes[row["id"]] for row in prior_survivors if row["id"] in classes}
            references = archive_reference_slots(spec, n)
            index = [i for i, row in enumerate(cohort) if row["parent_sample"]["source"] == "explore"
                     and i not in references]
            if index and explore:
                scheduler = Random(f"{spec['optimizer_seed']}:topology-explore/1:{n}")
                slot = scheduler.choice(index)
                measured = cohort[slot]
                rng = Random(measured["random_key"])
                reused = rng.choices(explore, [entry["weight"] for entry in explore], k=1)[0]
                if reused["id"] != measured["parents"][0]:
                    raise ValueError(f"archived standard parent draw differs in G{n}")
                rng = Random(measured["random_key"])
                new = sample_novel(explore, current, usage, classes, rng)
                attempt = {"generation":n, "occurrence":measured["id"], "original_parent":reused["id"],
                           "suggested_parent":new["id"] if new else None}
                if new and new["id"] != reused["id"]:
                    parent = history[new["id"]]
                    original_valid = measured.get("layout_hash") and measured["status"] in {"COMPLETE_DRAFT", "UNCERTAIN"}
                    attempt["original_new_topology"] = bool(original_valid and
                        finder.find(archive.layout(measured)) not in classes.values())
                    row, packet = edit(parent, archive.packet(parent["layout_hash"]), rng, spec)
                    if packet:
                        layout = packet["layout"]
                        child = finder.find(layout)
                        attempt.update(layout_hash=layout["layout_hash"], legal=True, operation=row["operations"],
                                       new_layout=all(item["layout_hash"] != layout["layout_hash"]
                                                      for item in history.values()),
                                       new_topology=child not in classes.values())
                    else:
                        attempt.update(legal=False, failures=row["failures"])
                target = history[(new or reused)["id"]]
                guarded = Random(f"{measured['random_key']}:topology-edit/1")
                attempt["bounded_novel_edit"] = find_novel_edit(
                    target, archive.packet(target["layout_hash"]), finder, set(classes.values()),
                    guarded, spec["max_repairs"] // 2,
                )
                attempts.append(attempt)
        for row in cohort:
            if n:
                usage[classes[row["parents"][0]]] += 1
            if row.get("layout_hash") and row["status"] in {"COMPLETE_DRAFT", "UNCERTAIN"}:
                classes[row["id"]] = finder.find(archive.layout(row))
            history[row["id"]] = row
    return {"run": archive.config["run_id"], "generation_count":len(generations), "attempts":attempts,
            "changed_parents":sum(a["suggested_parent"] not in (None, a["original_parent"]) for a in attempts),
            "valid_new_layouts":sum(a.get("legal", False) and a["new_layout"] for a in attempts),
            "original_new_topologies":sum(a.get("original_new_topology", False) for a in attempts),
            "new_topologies":sum(a.get("new_topology", False) for a in attempts),
            "bounded_novel_edits":sum(bool(a["bounded_novel_edit"]["layout_hash"]) for a in attempts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = {"schema":"topology-explore-shadow/1", "godot_episodes":0, "depthmap_commands":0,
              "runs":[probe(root.resolve()) for root in args.run]}
    write(args.output, result)
    for run in result["runs"]:
        print(run["run"], len(run["attempts"]), run["changed_parents"], run["valid_new_layouts"],
              run["new_topologies"], run["bounded_novel_edits"], flush=True)


if __name__ == "__main__":
    main()
