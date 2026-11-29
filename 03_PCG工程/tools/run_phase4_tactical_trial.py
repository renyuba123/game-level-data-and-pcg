"""Run the versioned tactical-parent engineering screen, with a G8 confirmation gate."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read, write
from full_pcg.single_parent.experiment import implementation
from full_pcg.single_parent.operators import archive_reference_slots
from full_pcg.single_parent.sampling import focused_slots
from full_pcg.single_parent.tactical_sampling import MODE
from full_pcg.viewer.targeted_comparison import compare, replication_gate
from tools.run_phase4_replication import finish_arm


OUTPUT = ROOT.parent / "04_PCG实验输出"
CONTROLS = {177: ("shell_targeted_g4_b0_v1r", "shell_targeted_g4_c_v1")}
for seed in (913, 1643, 2339):
    CONTROLS[seed] = (f"shell_credit_repl_{seed}_b0_v1", f"shell_credit_repl_{seed}_c_v1")


def run(seeds, checkpoint, directory, workers, fresh=False):
    runs = OUTPUT / "runs"
    template = read(ROOT / "configs/shell_topology_explore_g4_v1.json")
    template.pop("topology_explore")
    field, mode = ("fresh_front", "fresh-front/1") if fresh else ("tactical_explore", MODE)
    comparisons = []
    for seed in seeds:
        b0, c = (runs / run_id for run_id in CONTROLS[seed])
        identity = f"shell_{'fresh_front' if fresh else 'tactical'}_{seed}_v1"
        b1 = runs / identity
        base = read(b0 / "config_snapshot.json")
        config = template | {"run_id": identity, "optimizer_seed": seed, "reproductions": base["reproductions"],
                             "initial_seeds": base["initial_seeds"], "initial_archive": str(b0),
                             field: mode}
        path = directory / f"{identity}.json"
        if path.exists():
            require(read(path) == config, f"trial configuration changed: {path}")
        else:
            write(path, config)
        preregistration = directory / f"registration_{seed}_g{checkpoint:02}.json"
        record = {"config_sha256": file_hash(path), "method": mode, "optimizer_seed": seed,
                  "implementation": implementation(), "driver_sha256": file_hash(Path(__file__)),
                  "baseline_registrations": {root.name: file_hash(root / "registration.json") for root in (b0, c)},
                  "checkpoint": checkpoint, "per_arm_requests": 8 * (checkpoint + 1), "official_requests": 0,
                  "gate": {"g4_delta_over_b0": .003, "g4_delta_over_g0": .005, "g4_full_score_allowance": 2,
                           "g8_median_delta_over_b0": .005, "g8_min_seed_wins": 2}}
        if preregistration.exists():
            require(read(preregistration) == record, "trial preregistration changed")
        else:
            write(preregistration, record)
        for end in (2, checkpoint):
            path_generation = b1 / "genetic" / f"generation_{end:02}.json"
            finish_arm(path, b1, path_generation, end, workers)
            for number in range(1, end + 1):
                generation = read(b1 / "genetic" / f"generation_{number:02}.json")
                tactical = [i for i, row in enumerate(generation["requests"]) if field in row]
                require(generation["scored_count"] and all(len(row["parents"]) == 1 for row in generation["requests"])
                        and len(tactical) <= 1 and not (set(tactical) & (focused_slots(config, number)
                                                                         | archive_reference_slots(config, number))),
                        f"invalid tactical allocation at G{number}")
            cmd = [sys.executable, "-X", "utf8", "-B", "-m", "full_pcg", "verify", "--run", str(b1), "--workers", "2"]
            result = subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, encoding="utf-8")
            write(directory / f"verify_{seed}_g{end:02}.json", json.loads(result.stdout[result.stdout.rfind('\n{') + 1:]))
        comparison = compare((b0, b1, c), checkpoint, tactical=not fresh, fresh=fresh)
        write(directory / f"pair_{seed}_g{checkpoint:02}.json", comparison)
        print(seed, f"G{checkpoint}", f"HV gap {comparison['b1_minus_b0_final_hv']:+.6f}",
              f"G4 gate {comparison['g4_gate']['pass']}", flush=True)
        comparisons.append(comparison)
    if checkpoint == 8:
        write(directory / "gate_g08.json", replication_gate(comparisons, 8))
    return comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=8)
    parser.add_argument("--fresh-front", action="store_true")
    args = parser.parse_args()
    directory = OUTPUT / "diagnostics" / ("phase4_fresh_front_trial_v1" if args.fresh_front else "phase4_tactical_trial_v1")
    result = run((177,), 4, directory, args.workers, args.fresh_front)[0]
    if result["g4_gate"]["pass"]:
        run((913, 1643, 2339), 8, directory, args.workers, args.fresh_front)


if __name__ == "__main__":
    main()
