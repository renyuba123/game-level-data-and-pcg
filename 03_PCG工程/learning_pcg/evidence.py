"""Read only registered artifacts and bind every label to its source evidence."""

from collections import Counter
from itertools import product
from math import isfinite

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import digest, read


AXES = ("S", "F", "P", "D")
SCHEMA = "shell-single-parent-experiment/1"
STATUSES = {"COMPLETE_DRAFT", "UNCERTAIN", "INVALID", "ERROR"}


def evaluator_identity(registration, config):
    paths = registration.get("implementation", {})
    evaluator_paths = ("combat_pcg/", "full_pcg/godot/", "project.godot", "data/shell_source_v2.json",
                       "data/reviewed_shell_partitions.json", "full_pcg/shell_genome.py", "full_pcg/shell_layout.py",
                       "configs/full_pcg_v2.json", "evolution/metrics.py")
    implementation = {key: value for key, value in paths.items() if key.startswith(evaluator_paths)}
    return {
        "schema": config.get("schema"),
        "combat": registration.get("combat_hash"),
        "scoring": registration.get("scoring_hash"),
        "tools": registration.get("tools"),
        "evaluator": implementation,
        "conditions": {key: config.get(key) for key in ("source_candidate", "source_candidate_sha256", "grid",
                       "layout_scale", "policies", "scenario_seeds", "decision_variant", "excluded_layout_seeds")},
    }


def trial_header(root):
    reg = read(root / "registration.json")
    config = read(root / "config_snapshot.json")
    if config.get("schema") == SCHEMA:
        require(reg["config_hash"] == digest(config) and reg["run_id"] == config["run_id"] == root.name,
                f"archive identity mismatch: {root.name}")
        require(reg["combat_hash"] == digest(config["combat"]) and reg["official_requests"] == 0,
                f"wrong combat or budget: {root.name}")
    return reg, config, evaluator_identity(reg, config)


def spatial_identity(space, layout):
    return {"layout_schema": layout["schema_version"], "source_dxf": space["source_dxf_sha256"],
            "source_graph": space["source_graph_sha256"], "grid": space["grid_drawing_units"],
            "initial_reference": space["initial"]["reference_key"],
            "open_reference": space["all_open"]["reference_key"]}


def verify_evidence(root, row, registration, config, reference, *, full_episodes=False):
    key, seed = row["layout_hash"], row["seed"]
    package_path = root / "packages" / key / f"{seed}.json"
    space_path = root / "space" / key / "comparison.json"
    evidence = root / "evaluation" / str(seed) / key
    summary_path, score_path = evidence / "summary.json", evidence / "score.json"
    manifest_path = evidence / "episodes" / "manifest.json"
    certificate_path = evidence / "certificate.json"
    checksums = read(certificate_path)["files"]
    # Match the certificate against this exact set of package, summary and episode files.
    cases = {f"{policy}_{seed}" for policy, seed in product(config["policies"], config["scenario_seeds"])}
    artifacts = {package_path, space_path, summary_path, score_path, manifest_path}
    episode_paths = {manifest_path.with_name(f"{case}.json").relative_to(root).as_posix() for case in cases}
    to_hash = episode_paths if full_episodes else {sorted(episode_paths)[int(key[:8], 16) % len(episode_paths)]}
    require(episode_paths <= checksums.keys()
            and all(path.relative_to(root).as_posix() in checksums for path in artifacts),
            f"incomplete certificate: {key}")
    for relative, expected in checksums.items():
        target = root / relative
        if relative in episode_paths and relative not in to_hash:
            require(target.is_file() and target.stat().st_size > 0, f"missing episode: {root.name}/{relative}")
            continue
        target = target.resolve()
        require(target.is_relative_to(root) and file_hash(target) == expected,
                f"bad evidence checksum: {root.name}/{relative}")
    packet, space, summary, score, manifest = map(read, (package_path, space_path, summary_path, score_path, manifest_path))
    layout = packet["layout"]
    require(layout["layout_hash"] == packet["layout_hash"] == space["layout_hash"] == key
            and digest({k: v for k, v in layout.items() if k != "layout_hash"}) == key and layout["seed"] == seed,
            f"layout identity differs: {key}")
    require(layout["source_dxf_sha256"] == space["source_dxf_sha256"]
            and space["grid_drawing_units"] == config["grid"], f"space/layout protocol mismatch: {key}")
    recipe = manifest["recipe"]
    recorded_engine = {path.rsplit("/", 1)[-1]: value for path, value in registration["implementation"].items()
                       if path.startswith("full_pcg/godot/")}
    require(manifest["complete"] and cases == set(manifest["outcomes"]) == set(manifest["episode_hashes"])
            and recipe["package_hash"] == packet["package_hash"]
            and recipe["package_file_sha256"] == checksums[package_path.relative_to(root).as_posix()]
            and recipe["godot_sha256"] == registration["tools"]["godot"]
            and recipe["project_settings_sha256"] == registration["implementation"]["project.godot"]
            and all(recorded_engine.get(name) == value for name, value in recipe["implementation"].items())
            and all(recipe[k] == config[k] for k in ("combat", "scenario_seeds", "policies", "layout_scale", "decision_variant")),
            f"episode protocol differs: {key}")
    require(all(checksums[manifest_path.with_name(case + ".json").relative_to(root).as_posix()] == checksum
                for case, checksum in manifest["episode_hashes"].items()), f"episode manifest hash mismatch: {key}")
    outcomes = Counter(item["result"] for item in manifest["outcomes"].values())
    require(summary["manifest_sha256"] == checksums[manifest_path.relative_to(root).as_posix()]
            and outcomes == Counter(summary["outcomes"])
            and set(outcomes) <= {"victory", "death", "timeout"}
            and score["raw"]["layout_hash"] == key and score["scoring_config_hash"] == registration["scoring_hash"]
            and score["raw"]["combat_config_hash"] == score["batch_recipe_hash"] == digest(recipe)
            and score["episode_sha256"] == manifest["episode_hashes"]
            and score["space_file_sha256"] == checksums[space_path.relative_to(root).as_posix()]
            and score["available_scores"] == summary["scores"], f"score or outcome provenance differs: {key}")
    require(all(value is None or (type(value) in (int, float) and isfinite(value) and 0 <= value <= 100)
                for value in (score["available_scores"].get(k) for k in AXES)), f"score outside domain: {key}")
    identity = {"space": spatial_identity(space, layout), "score_protocol": score["protocol_id"],
                "battle_recipe": {k: v for k, v in recipe.items() if k not in ("package_hash", "package_file_sha256")}}
    require(reference is None or identity == reference, f"different evaluation cohort: {root.name}/{key}")
    return {"layout": layout, "summary": summary, "score": score, "certificate_sha256": file_hash(certificate_path),
            "certificate": certificate_path.relative_to(root).as_posix(), "identity": identity, "episode_count": len(cases),
            "packet": package_path.relative_to(root).as_posix(), "episodes_hashed": len(to_hash)}
