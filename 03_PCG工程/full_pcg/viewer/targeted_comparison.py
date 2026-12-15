"""Audit the three targeted search arms at a common generation checkpoint."""

import argparse
from pathlib import Path
from statistics import mean, median

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import digest, read, write
from full_pcg.viewer.archive import Archive
from full_pcg.viewer.sampling_report import generation_metrics


def compare(paths, through=4, *, credit=False, topology=False, tactical=False, fresh=False):
    require(sum((credit, topology, tactical, fresh)) <= 1, "select one trial method")
    arms = {}
    initial_hash = None
    shared_contract = None
    method = "regional_credit" if credit else "topology_explore" if topology else "tactical_explore" if tactical else "targeting"
    if fresh:
        method = "fresh_front"
    version = {"regional_credit":"regional-credit/1", "topology_explore":"topology-explore/1",
               "targeting":"evidence_v1", "tactical_explore":"tactical-explore/1", "fresh_front":"fresh-front/1"}[method]
    for name, path in zip(("B0", "B1", "C"), paths, strict=True):
        archive = Archive(path)
        arm = "random" if name == "C" else "genetic"
        cfg = archive.config
        reg = archive.registration
        require(reg["config_hash"] == digest(cfg), "configuration evidence differs")
        methods = {
            "regional_credit":cfg.get("operator_credit", {}).get("schema"),
            "topology_explore":cfg.get("topology_explore"),
            "targeting":cfg.get("targeting"),
            "tactical_explore":cfg.get("tactical_explore"),
            "fresh_front":cfg.get("fresh_front"),
        }
        require(cfg["sampling"] == ("independent" if name == "C" else "focused")
                and {key:value for key,value in methods.items() if value is not None}
                == ({method:version} if name == "B1" else {}),
                f"{name}: wrong trial arm")
        common = {k: v for k, v in cfg.items()
                  if k not in {"run_id","sampling","targeting","operator_credit","initial_evidence",
                               "reference_cache","topology_explore","tactical_explore","fresh_front"}}
        identity = {k: reg[k] for k in ("combat_hash","scoring_hash","tools","implementation","official_requests")}
        if credit or topology or tactical or fresh:
            orchestration = {"full_pcg/single_parent/experiment.py", "full_pcg/single_parent/run.py",
                             "full_pcg/single_parent/targeted.py", "full_pcg/single_parent/credit.py",
                             "full_pcg/single_parent/reference_cache.py", "full_pcg/single_parent/topology.py",
                             "full_pcg/single_parent/tactical_sampling.py"}
            if fresh:
                orchestration.add("full_pcg/single_parent/sampling.py")
            identity["implementation"] = {k: v for k, v in identity["implementation"].items()
                                          if k not in orchestration}
        contract = [common, identity]
        require(shared_contract is None or contract == shared_contract, f"{name}: different evaluation contract")
        shared_contract = contract
        generations, rows = archive.arms[arm]
        generations = {number: row for number, row in generations.items() if number <= through}
        rows = {identity: rows[identity] for generation in generations.values() for identity in generation.requests}
        require(list(generations) == list(range(through + 1))
                and all(len(gen.requests) == cfg["population"] for gen in generations.values()),
                f"{name}: checkpoint requests are incomplete")
        ids = generations[0].requests
        source = [
            {"seed":row["seed"],"layout_hash":row["layout_hash"],"scores":row.get("scores"),
             "status":row["status"],"outcomes":row.get("outcomes"),
             "episodes":read(archive.evidence_folder(row)/"episodes/manifest.json")["episode_hashes"],
             "space_hash":file_hash(archive.root/"space"/row["layout_hash"]/"comparison.json")}
            for row in (rows[id] for id in ids)
        ]
        require(initial_hash is None or digest(source) == initial_hash, f"{name}: G0 evidence differs")
        initial_hash = digest(source)
        curves = generation_metrics(archive, arm, through)
        first, last = curves[0], curves[-1]
        field = "operator_credit" if credit else method
        targets = [row[field] for row in rows.values() if field in row]
        arms[name] = {
            "run_id":cfg["run_id"], "requests":len(rows), "curves":curves,
            "gain":last["cumulative_hv"]-first["cumulative_hv"],
            "mean_hv":mean(g["cumulative_hv"] for g in curves[1:]),
            "complete_scores":sum(row["status"]=="COMPLETE_DRAFT" for row in rows.values()),
            "targeted_slots":len(targets), "targeted_realized":sum(
                t["decision"] == "new_topology" if topology else t["fallback"] is None for t in targets),
            "runtime":read(archive.root/"runtime/summary.json"),
        }

    b0, b1 = arms["B0"], arms["B1"]
    measured = b1["curves"][-1]["cumulative_hv"] - b0["curves"][-1]["cumulative_hv"]
    tests = {"gain_over_baseline_hv":measured >= .003,
             "gain_over_g0_hv":b1["gain"] >= .005,
             "complete_scores_within_two_requests":b1["complete_scores"] >= b0["complete_scores"] - 2}
    mode = {"method":method} if credit or topology or tactical or fresh else {}
    return {"shared_g0_evidence_hash":initial_hash,"optimizer_seed":shared_contract[0]["optimizer_seed"],
            "arms":arms,"through":through,
            **mode, "b1_minus_b0_final_hv":measured,
            "g4_gate":{"checks":tests,"pass":through==4 and all(tests.values())}}


def replication_gate(comparisons, through):
    """Apply the preregistered gates to exact, paired checkpoints."""
    require(len(comparisons) == 3 and through in (8, 20), "three G8 or G20 pairs are required")
    require(len({r["optimizer_seed"] for r in comparisons}) == 3
            and len({r["shared_g0_evidence_hash"] for r in comparisons}) == 3
            and all(r["through"] == through for r in comparisons), "replication checkpoints must be distinct")
    pairs = []
    for result in comparisons:
        b0, b1, c = (result["arms"][arm] for arm in ("B0", "B1", "C"))
        last0, last1, last_c = (row["curves"][-1] for row in (b0, b1, c))
        hv = [g["cumulative_hv"] for g in b1["curves"]]
        checkpoints = range(0, through, 5) if through == 20 else ()
        pairs.append({
            "optimizer_seed": result["optimizer_seed"],
            "b1_minus_b0_gain": b1["gain"] - b0["gain"],
            "b1_minus_c_final_hv": hv[-1] - last_c["cumulative_hv"],
            "b1_mean_hv_relative": b1["mean_hv"] / b0["mean_hv"] - 1 if b0["mean_hv"] else None,
            "full_score_rate_difference": (b1["complete_scores"] - b0["complete_scores"]) / b0["requests"],
            "b1_to_b0_topology_ratio": (last1["cumulative_candidate_topology_classes"] /
                                        last0["cumulative_candidate_topology_classes"]
                                        if last0["cumulative_candidate_topology_classes"] else None),
            "b1_five_generation_gains": [hv[n + 5] - hv[n] for n in checkpoints],
            "b1_second_half_gain": hv[20] - hv[10] if through == 20 else None,
            "b1_minus_b0_best_q": (last1["q_historical_max"] - last0["q_historical_max"]
                                   if last1["q_historical_max"] is not None and
                                   last0["q_historical_max"] is not None else None),
        })
    median_gain = median(p["b1_minus_b0_gain"] for p in pairs)
    checks = {"paired_median_gain": median_gain >= (.005 if through == 8 else .008)}
    if through == 8:
        checks["two_ahead_of_b0"] = sum(p["b1_minus_b0_gain"] > 0 for p in pairs) >= 2
    else:
        checks.update({
            "two_ahead_of_both": sum(p["b1_minus_b0_gain"] > 0 and p["b1_minus_c_final_hv"] > 0
                                    for p in pairs) >= 2,
            "two_improve_early_mean": sum(p["b1_mean_hv_relative"] is not None and
                                          p["b1_mean_hv_relative"] >= .03 for p in pairs) >= 2,
            "two_keep_late_gain": sum(sum(v >= .002 for v in p["b1_five_generation_gains"]) >= 3
                                      and p["b1_second_half_gain"] >= .010 for p in pairs) >= 2,
            "full_score_rate": median(p["full_score_rate_difference"] for p in pairs) >= -.05,
            "topology_coverage": (all(p["b1_to_b0_topology_ratio"] is not None for p in pairs)
                                  and median(p["b1_to_b0_topology_ratio"] for p in pairs) >= .9),
        })
    # G20 additionally requires independent lineage and playability checks.
    return {"through": through, "pairs": pairs, "checks": checks, "median_paired_gain": median_gain,
            "numeric_pass": all(checks.values()),
            "display_q_pass": (sum(p["b1_minus_b0_best_q"] is not None and
                                   p["b1_minus_b0_best_q"] >= 2 for p in pairs) >= 2
                               if through == 20 else None)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("b0","b1","c","output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--through", type=int, default=4)
    parser.add_argument("--credit", action="store_true")
    parser.add_argument("--topology", action="store_true")
    parser.add_argument("--tactical", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.through <= 4:
        parser.error("only checks a common G1–G4 checkpoint")
    result = compare((args.b0,args.b1,args.c),args.through,credit=args.credit,topology=args.topology,
                     tactical=args.tactical)
    write(args.output,result)
    for name, row in result["arms"].items():
        print(name, "requests", row["requests"], "HV", row["curves"][-1]["cumulative_hv"],
              "full scores",row["complete_scores"],"realized targets",row["targeted_realized"])
    print("G4 screen", result["g4_gate"])


if __name__ == "__main__":
    main()
