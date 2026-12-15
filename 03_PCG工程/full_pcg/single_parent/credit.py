"""Allocate a bounded part of the focused pool using measured archive gains."""

from random import Random

import numpy as np
from pymoo.indicators.hv import HV

from full_pcg.common import digest
from full_pcg.shell_genome import SIBLINGS, polygons
from full_pcg.shell_pilot import OBJECTIVES, eligible, pareto
from full_pcg.single_parent.operators import corner_position, describe_edit, edit, rewrite_region


CAP = .006
PREFIX = "regional-credit/1"


def slots(spec, generation, focused, references):
    candidates = sorted(focused - references)
    rng = Random(f"{spec['optimizer_seed']}:{PREFIX}:slots:{generation}")
    return set(rng.sample(candidates, min(len(candidates), spec["population"] // 4)))


def _point(row):
    return [1 - row["scores"][m] / 100 for m in OBJECTIVES]


def workspace_gain(front, row):
    if not eligible(row):
        return 0.0
    volume = HV(ref_point=np.ones(len(OBJECTIVES)))
    old = volume(np.asarray(front)) if front else 0.0
    new = volume(np.asarray([*front, _point(row)]))
    return max(0.0, float(new - old))


def assign_gain(history, cohort):
    front = [_point(history[id]) for id in pareto(history.values())]
    for row in cohort:
        if data := row.get("operator_credit"):
            data["gain"] = workspace_gain(front, row) if data["fallback"] is None else 0.0


def weights(spec, history):
    prior = spec["operator_credit"]["regions"]
    sites = {host: [6 * prior[host]["bounded_mean"], 6] for host, _ in SIBLINGS}
    for row in history.values():
        feedback = row.get("operator_credit")
        if feedback is None or "gain" not in feedback or not feedback["ordered_regions"]:
            continue
        host = feedback["chosen_region"] or feedback["ordered_regions"][0]
        sites[host][0] += min(CAP, feedback["gain"])
        sites[host][1] += 1
    return {host: gain / requests for host, (gain, requests) in sites.items()}


def propose(parent, base, rng, spec, key, weights):
    previous = parent["genome"]
    cells = polygons(previous["partitions"])
    actions = [(host, pocket) for host, pocket in SIBLINGS
               if host in cells and host in spec["full_edit_regions"]]
    actions.sort(key=lambda pair: (-weights[pair[0]], pair))
    ranked = [host for host, _ in actions]
    trial_rng = Random(f"{key}:{PREFIX}:corners")
    attempts = []
    # Keep at least half the original budget for ordinary edits when an
    # entire region cannot be rewritten without changing its interfaces.
    maximum = min(4, spec["max_repairs"] // 2)
    for host, pocket in actions:
        current = corner_position(cells, host, pocket)
        corners = [(right, top) for right in (False, True) for top in (False, True)
                   if (right, top) != current]
        trial_rng.shuffle(corners)
        # Preserve two tries for the alternate region when both exist.
        for corner in corners[:max(1, maximum // len(actions))]:
            action = ("rewrite_region", host, pocket)
            attempt = {"region":host, "corner":list(corner)}
            attempts.append(attempt)
            try:
                genome, packet = rewrite_region(previous, base, action, trial_rng, preferred_corner=corner)
                if packet["layout"]["layout_hash"] == parent["layout_hash"]:
                    raise ValueError("layout_unchanged")
            except ValueError as exc:
                attempt["issue"] = str(exc)
                continue
            delta = describe_edit(previous, genome, base["layout"], packet["layout"], action)
            credit = {"ordered_regions":ranked, "weights":weights, "attempts":attempts,
                      "chosen_region":host, "fallback":None}
            return {
                "parents":[parent["id"]], "parent_layout_hash":parent["layout_hash"],
                "genome":genome, "genome_hash":digest(genome), "edit":"full", "edit_target":1,
                "operation":list(action), "operations":[delta], "failures":[
                    {"operation":["rewrite_region", test["region"]], "issue":test["issue"]}
                    for test in attempts if "issue" in test
                ],
                "checks":len(attempts), "operator_credit":credit,
            }, packet
    row, packet = edit(parent, base, rng, spec | {"max_repairs":spec["max_repairs"] - len(attempts)})
    row["checks"] += len(attempts)
    row["operator_credit"] = {"ordered_regions":ranked, "weights":weights, "attempts":attempts,
                              "chosen_region":None, "fallback":"no_valid_regional_rewrite"}
    return row, packet


def prior(archive):
    """Extract aggregate operator statistics. No layout or case IDs are used to select a target."""
    points = {host: [] for host, _ in SIBLINGS}
    generations, rows = archive.arms["genetic"]
    for n, generation in generations.items():
        if not n:
            continue
        front = [_point(rows[id]) for id in generations[n-1].cumulative_pareto]
        for id in generation.requests:
            row = rows[id]
            action = row.get("operation")
            if not action or action[0] != "rewrite_region":
                continue
            points[action[1]].append(workspace_gain(front, row))
    return {
        "schema":PREFIX, "source_run":archive.config["run_id"],
        "source_config_hash":archive.registration["config_hash"], "source_evaluator":archive.registration["scoring_hash"],
        "regions":{host:{"n":len(values), "positive":sum(v > 1e-6 for v in values),
                          "bounded_mean":sum(min(CAP, v) for v in values) / len(values)}
                   for host, values in points.items()},
    }
