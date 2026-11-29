"""Repeat documented Phase 4 edit comparisons on registered extra battle scenarios."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from combat_pcg.contracts import require
from combat_pcg.godot_batch import SCRIPTS, file_hash
from combat_pcg.inspector_calibration import POLICIES, evaluate
from combat_pcg.scoring import default_config
from full_pcg.common import digest, read, write
from full_pcg.single_parent.experiment import RunLog, implementation, runtime_summary, writer_lock


ROLES = ("parent", "ordinary", "novel")
EXTRA_SEEDS = (2600, 2601, 2602, 2603)
MODIFIED = "shell_topology_explore_g4_v1"
CONTROL = "shell_targeted_g4_b0_v1r"


def artifact(root, key):
    packages = sorted((root / "packages" / key).glob("*.json"))
    require(len(packages) == 1, f"missing registered layout package: {key}")
    package = packages[0]
    evidence = root / "evaluation" / package.stem / key
    proof = read(evidence / "certificate.json")
    for relative, expected in proof["files"].items():
        path = (root / relative).resolve()
        require(path.is_relative_to(root) and file_hash(path) == expected, f"source evidence changed: {relative}")
    manifest = evidence / "episodes/manifest.json"
    summary = evidence / "summary.json"
    space = root / "space" / key / "comparison.json"
    for path in (package, space, summary, manifest):
        require(path.relative_to(root).as_posix() in proof["files"], f"uncertified evidence: {path}")
    require(read(package)["layout"]["layout_hash"] == key, f"package/layout differs: {key}")
    return {"layout_hash":key, "package":str(package), "space":str(space), "manifest":str(manifest),
            "summary":str(summary), "certificate_sha256":file_hash(evidence / "certificate.json")}


def groups(archive, pair_trial):
    cases = read(pair_trial / "registration.json")["cases"]
    output = []
    for case in cases:
        seed = case["optimizer_seed"]
        source = archive / f"shell_credit_repl_{seed}_b0_v1"
        output.append({"id":str(seed), "layouts":{
            "parent":artifact(source, case["parent_layout"]),
            "ordinary":artifact(pair_trial, case["ordinary"]),
            "novel":artifact(pair_trial, case["novel"]),
        }})
    source = archive / MODIFIED
    adopted = [(g, row) for g in sorted((source / "genetic").glob("generation_*.json"))
               for row in read(g)["requests"]
               if row.get("topology_explore", {}).get("decision") == "new_topology"]
    require(len(adopted) == 1, "expected the single previously measured G4 topology substitution")
    g, row = adopted[0]
    ordinary = next(item for item in read(archive / CONTROL / "genetic" / g.name)["requests"] if item["id"] == row["id"])
    require(row["topology_explore"]["ordinary_parent"] == row["parents"][0] == ordinary["parents"][0]
            and ordinary["parent_layout_hash"] == row["parent_layout_hash"]
            and ordinary["layout_hash"] == row["topology_explore"]["ordinary_layout_hash"],
            "ordinary G4 edit does not share the adopted edit's parent")
    output.append({"id":"177-g4", "layouts":{
        "parent":artifact(source, row["parent_layout_hash"]),
        "ordinary":artifact(archive / CONTROL, ordinary["layout_hash"]),
        "novel":artifact(source, row["layout_hash"]),
    }})
    return output


def register(archive, pair_trial, godot, output):
    selected = groups(archive, pair_trial)
    source = read(archive / MODIFIED / "config_snapshot.json")
    combat, scale = source["combat"], source["layout_scale"]
    godot_sha = file_hash(godot)
    scripts = {name:file_hash(ROOT / "full_pcg/godot" / name) for name in SCRIPTS}
    project = file_hash(ROOT / "project.godot")
    for group in selected:
        for member in group["layouts"].values():
            recipe = read(Path(member["manifest"]))["recipe"]
            require(not (set(recipe["scenario_seeds"]) | set(combat["sampling"]["heldout_seeds"])) & set(EXTRA_SEEDS),
                    "extra seeds overlap a source or formal holdout")
            require(recipe["combat"] == combat and recipe["layout_scale"] == scale == 1.5
                    and tuple(recipe["policies"]) == tuple(POLICIES) and recipe["decision_variant"] == "paced"
                    and recipe["godot_sha256"] == godot_sha and recipe["implementation"] == scripts
                    and recipe["project_settings_sha256"] == project, "source combat protocol mismatch")
    registry = {"schema":"phase4-extra-perturbations/1", "cohort":"previously measured development layouts",
                "combat":combat, "map_size":scale, "policies":list(POLICIES), "decision_variant":"paced",
                "scenario_seeds":list(EXTRA_SEEDS), "groups":selected,
                "source_pair_registration":file_hash(pair_trial / "registration.json"),
                "implementation":implementation(), "scoring_hash":digest(default_config()), "godot_sha256":godot_sha,
                "driver_sha256":file_hash(Path(__file__)), "battle_limit":len(selected)*len(ROLES)*len(POLICIES)*len(EXTRA_SEEDS),
                "optimization_requests":0, "official_requests":0}
    path = output / "registration.json"
    if path.exists():
        require(registry == read(path), "extra-scenario registration changed")
    else:
        write(path, registry)
    return registry


def compare(group, completed, output):
    result = {"id":group["id"], "layouts":{}, "new_scenario_win_pairs":{}}
    outcomes = {}
    for role in ROLES:
        original = read(Path(group["layouts"][role]["summary"]))
        item = completed[group["id"],role]
        path = Path(item["report"]).parent / "episodes/manifest.json"
        require(not item["violations"], f"battle rules violated: {path}")
        outcomes[role] = read(path)["outcomes"]
        result["layouts"][role] = {"original":original, "extra":item}
    for policy in POLICIES:
        counts = Counter()
        for seed in EXTRA_SEEDS:
            key = f"{policy}_{seed}"
            a, b = (outcomes[role][key]["result"] for role in ("ordinary", "novel"))
            counts[f"{a}->{b}"] += 1
        result["new_scenario_win_pairs"][policy] = dict(counts)
    write(output / "pairs" / f"{group['id']}.json", result)
    return result


def run(archive, pair_trial, godot, output, workers, prepare_only):
    with writer_lock(output):
        registry = register(archive, pair_trial, godot, output)
        if prepare_only:
            print(f"Registered {len(registry['groups'])} triplets and {registry['battle_limit']} extra battles.", flush=True)
            return
        log = RunLog(output)
        stage = "extra_scenarios"
        with log.span("invocation", workers=workers), ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = {}
            for group in registry["groups"]:
                for role, layout in group["layouts"].items():
                    ident = f"{group['id']}-{role}-{layout['layout_hash']}"
                    jobs[group["id"],role] = pool.submit(
                        evaluate, godot, output, Path(layout["package"]), Path(layout["space"]), ident,
                        registry["combat"], registry["map_size"], registry["scenario_seeds"], stage, trace=log.span)
            measured = {key:job.result() for key,job in jobs.items()}
            pairs = [compare(group, measured, output) for group in registry["groups"]]
        write(output / "summary.json", {"pairs":pairs, "runtime":runtime_summary(output),
                                        "registration_sha256":file_hash(output / "registration.json"),
                                        "optimization_requests":0, "official_requests":0})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "pair_trial", "godot", "output"):
        parser.add_argument("--" + name.replace("_", "-"),required=True,type=lambda path: Path(path).resolve())
    parser.add_argument("--workers", choices=range(1, 9), type=int, default=6)
    parser.add_argument("--prepare-only", action="store_true")
    run(**vars(parser.parse_args()))
