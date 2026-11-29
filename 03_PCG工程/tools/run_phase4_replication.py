"""Resume the preregistered Phase 4 replication after its G4 screen passes."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from full_pcg.common import digest, read, write
from full_pcg.single_parent.experiment import writer_lock
from full_pcg.viewer.targeted_comparison import compare, replication_gate


def finish_arm(config_path, archive, generation_file, through, workers):
    """If the same registered arm is already computing, wait for its commit."""
    until = monotonic() + 3600
    while True:
        try:
            with writer_lock(archive):
                if generation_file.is_file():
                    return
        except ValueError as exc:
            if "another process is writing" not in str(exc) or monotonic() >= until:
                raise
            sleep(5)
            continue
        cmd = ["-m", "full_pcg", "experiment", "--config", str(config_path), "--through", str(through),
               "--workers", str(workers)]
        if (archive / "registration.json").is_file():
            cmd.append("--resume")
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", *cmd], cwd=ROOT,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8")
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr, flush=True)
        if result.returncode and "another process is writing" in result.stderr and monotonic() < until:
            sleep(5)
            continue
        result.check_returncode()
        if not generation_file.is_file():
            raise ValueError(f"experiment exited before committing G{through}: {archive.name}")
        return


def run(geometry_path, g4_path, through, workers):
    g4 = read(g4_path)
    if not g4["g4_gate"]["pass"] or g4.get("method") != "regional_credit":
        raise ValueError("regional-credit G4 must pass before replication")
    geometry = read(geometry_path)["optimizer_seeds"]
    if set(geometry) != {"913", "1643", "2339"}:
        raise ValueError("replication requires the three preregistered optimizer seeds")
    directory = g4_path.parent / "replication"
    if through == 20 and not read(directory / "gate_g08.json")["numeric_pass"]:
        raise ValueError("G8 gate must pass before continuation to G20")
    template = read(ROOT / "configs/shell_region_credit_g4_v1.json")
    template.pop("initial_archive", None)
    template.pop("operator_credit_prior")
    template.update(reproductions=20, workers=workers)
    runs = Path(template["output_root"])
    parent = runs / g4["arms"]["B0"]["run_id"]
    proof = next(row for generation in sorted((parent / "genetic").glob("generation_*.json"))
                 for row in read(generation)["requests"] if row.get("layout_hash")
                 and (parent / "space" / row["layout_hash"] / "reference/initial/metrics.csv").is_file())
    template["reference_cache"] = {
        "archive": str(parent), "seed": proof["seed"], "layout_hash": proof["layout_hash"],
    }
    matrix = []
    for key, cohort in geometry.items():
        seeds = [row["seed"] for row in cohort["initial"]]
        count = template["population"]
        if len(set(seeds)) != count or not all(row["eligible"] for row in cohort["initial"]):
            raise ValueError(f"invalid preregistered geometry list for {key}")
        base_id = f"shell_credit_repl_{key}_b0_v1"
        paths = []
        for label in ("b0", "b1", "c"):
            identity = f"shell_credit_repl_{key}_{label}_v1"
            config = template | {"run_id":identity, "optimizer_seed":int(key), "initial_seeds":seeds,
                                 "sampling":"independent" if label == "c" else "focused"}
            if label != "b0":
                config["initial_archive"] = str(runs / base_id)
            if label == "b1":
                config["operator_credit_prior"] = str(ROOT / "configs/shell_operator_credit_prior_v1.json")
            paths.append((identity, config))
        matrix.append(paths)
    plan = {"g4":digest(g4), "initial_geometry":digest(geometry),
            "matrix":[[config for _, config in paths] for paths in matrix],
            "through_g8_requests":648, "through_g20_requests":1512, "official_requests":0}
    manifest = directory / "registration.json"
    if manifest.exists():
        existing = read(manifest)
        # Switching worker count has no effect on the run identity or sample order.
        for configs in (*existing["matrix"], *plan["matrix"]):
            for cfg in configs:
                cfg.pop("workers", None)
        if plan != existing:
            raise ValueError("replication registration differs")
    else:
        write(manifest, plan)
    comparisons = []
    for paths in matrix:
        for identity, config in paths:
            path = directory / f"{identity}.json"
            archive = runs / identity
            arm = "random" if config["sampling"] == "independent" else "genetic"
            generation_file = archive / arm / f"generation_{through:02}.json"
            if not generation_file.is_file():
                if path.exists():
                    existing_config = read(path)
                    if (existing_config | {"workers":workers}) != (config | {"workers":workers}):
                        raise ValueError(f"run configuration differs from the matrix: {identity}")
                else:
                    write(path, config | {"workers":workers})
            finish_arm(path, archive, generation_file, through, workers)
        evidence = compare([runs / identity for identity, _ in paths], through, credit=True)
        write(directory / f"pair_{evidence['optimizer_seed']}_g{through:02}.json", evidence)
        comparisons.append(evidence)
    result = replication_gate(comparisons, through)
    write(directory / f"gate_g{through:02}.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", required=True, type=Path)
    parser.add_argument("--g4", required=True, type=Path)
    parser.add_argument("--through", type=int, choices=(8, 20), default=8)
    parser.add_argument("--continue-if-passed", action="store_true")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=8)
    args = parser.parse_args()
    geometry, g4 = args.geometry.resolve(), args.g4.resolve()
    result = run(geometry, g4, args.through, args.workers)
    if args.continue_if_passed and args.through == 8 and result["numeric_pass"]:
        run(geometry, g4, 20, args.workers)
