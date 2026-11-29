"""Build or verify the Phase 6.1 dataset from the local PCG run archives."""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, read

from .dataset import isolate, layout_features, load_catalog, occurrence_id, operation_grain, split_for
from .evidence import AXES


OUTPUT = ROOT.parent / "04_PCG实验输出"
TARGETS = (*AXES, "Q", "win_rate")


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def csv_text(rows):
    require(rows, "unexpected empty CSV table")
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: json_text(value) if isinstance(value, (dict, list, bool)) else value
                         for key, value in row.items()})
    return stream.getvalue()


def build_tables(layouts, occurrences, salt, anchors):
    splits, blocked = isolate(layouts, occurrences, salt, anchors)
    maps, requests, edits, transitions = [], [], [], []
    features = {key: layout_features(record["layout"]) for key, record in layouts.items()}
    root_groups, summary = defaultdict(set), defaultdict(Counter)
    statuses = Counter()
    origins = Counter()
    excluded_edits, excluded_transitions = Counter(), Counter()
    action_coverage, action_roots = defaultdict(Counter), defaultdict(set)
    for key, record in sorted(layouts.items()):
        labels = record["labels"]
        split = "excluded" if key in blocked else splits[key]
        root_groups[split].add(record["seed"])
        summary[split]["unique_layouts"] += 1
        summary[split]["complete_draft"] += labels["archive_status"] == "COMPLETE_DRAFT"
        for axis in TARGETS:
            summary[split][f"available_{axis}"] += labels[axis] is not None
        maps.append({"layout_hash": key, "root_seed": record["seed"], "split": split,
                     "split_exclusion": blocked.get(key), "source_request": f"{record['run']}/{record['id']}",
                     "source_generation": record["generation_path"], **record["evidence"], **labels, **features[key]})
    for occurrence in occurrences:
        row, parent = occurrence["row"], occurrence["parent"]
        key, identity = row.get("layout_hash"), occurrence_id(occurrence)
        split = "excluded" if key in blocked else split_for(occurrence["root_seed"], salt, anchors)
        if parent and parent["row"]["layout_hash"] in blocked:
            split = "excluded"
        observed = {"request_id": identity, "run": occurrence["run"], "generation": occurrence["generation"],
                    "generation_path": occurrence["generation_path"], "root_seed": occurrence["root_seed"],
                    "split": split, "layout_hash": key, "genome_hash": row["genome_hash"],
                    "parent_request": occurrence_id(parent) if parent else None,
                    "archive_status": row["status"], "geometry_realized": key is not None,
                    "evidence_origin": row.get("evidence_origin"), "duplicate_in_run": row.get("duplicate_layout"),
                    "requested_edit": row["edit"], "realized_operation": row["operation"],
                    "checks": row["checks"], "failures": row["failures"],
                    "certificate": occurrence.get("evidence", {}).get("certificate"),
                    "certificate_sha256": occurrence.get("evidence", {}).get("certificate_sha256")}
        requests.append(observed)
        statuses[row["status"]] += 1
        origins[str(row.get("evidence_origin"))] += 1
        if not parent:
            continue
        grain = operation_grain(row)
        parent_row = parent["row"]
        parent_key = parent_row["layout_hash"]
        parent_labels = layouts[parent_key]["labels"]
        child_labels = layouts[key]["labels"] if key else {}
        deltas = {f"delta_{axis}": child_labels[axis] - parent_labels[axis]
                  if child_labels.get(axis) is not None and parent_labels[axis] is not None else None
                  for axis in (*AXES, "Q")}
        donor = row.get("archive_reference")
        if donor and split_for(occurrence["donor_seed"], salt, anchors) != split_for(occurrence["root_seed"], salt, anchors):
            split = "excluded"
        if split == "excluded":
            excluded_edits[grain] += 1
        edits.append({**observed, "split": split, "parent_layout_hash": parent_key,
                      "action_grain": grain, "donor": donor, "operations": row["operations"],
                      "edit_realized": bool(key and row["operations"]), "topology_changed": row.get("topology_changed"),
                      "in_current_pareto_at_commit": occurrence["in_current_pareto"],
                      "in_cumulative_pareto_at_commit": occurrence["in_cumulative_pareto"],
                      **{f"parent_{axis}": parent_labels[axis] for axis in (*AXES, "Q")},
                      **{f"child_{axis}": child_labels.get(axis) for axis in (*AXES, "Q")}, **deltas})
        summary[split][f"edit_{grain}"] += 1
        action_name = row["operations"][0]["kind"] if grain in {"single", "macro"} else grain
        action_key = (split, grain, action_name)
        action_coverage[action_key]["requests"] += 1
        action_coverage[action_key]["complete_delta"] += all(deltas[f"delta_{axis}"] is not None for axis in AXES)
        action_roots[action_key].add(occurrence["root_seed"])
        if grain not in {"single", "macro"} or key is None:
            excluded_transitions[grain] += 1
            continue
        action = row["operations"][0]
        if action.get("before_genome") != parent_row["genome_hash"] or action.get("after_genome") != row["genome_hash"]:
            excluded_transitions["endpoint_hashes_differ"] += 1
            continue
        transitions.append({"request_id": identity, "root_seed": occurrence["root_seed"], "split": split,
                            "state": {"request_id": occurrence_id(parent), "layout_hash": parent_key,
                                      "genome_hash": parent_row["genome_hash"], "generation_path": parent["generation_path"]},
                            "action": {"grain": grain, "observed": action, "donor": donor},
                            "next_state": {"request_id": identity, "layout_hash": key,
                                           "genome_hash": row["genome_hash"], "generation_path": occurrence["generation_path"]},
                            "reward": {axis: deltas[f"delta_{axis}"] for axis in AXES},
                            "reward_source": "archived_draft_endpoint_scores", "legal_actions": None,
                            "terminated": None, "truncated": None})
        summary[split]["observed_single_transitions"] += 1
    for name, groups in root_groups.items():
        summary[name]["root_seeds"] = len(groups)
    data = {"layout_features": list(next(iter(features.values()))), "label_columns": list(TARGETS),
            "eligible_layout_statuses": ["COMPLETE_DRAFT", "UNCERTAIN"], "request_statuses": dict(statuses),
            "evidence_origins": dict(origins), "layout_occurrences_with_geometry": sum(bool(r["layout_hash"]) for r in requests),
            "unique_layouts": len(maps), "requests": len(requests), "edits": len(edits), "transitions": len(transitions),
            "unique_layout_episode_counts": sum(row["episode_count"] for row in maps),
            "layout_exclusions": dict(Counter(blocked.values())), "edit_exclusions_by_grain": dict(excluded_edits),
            "transition_omissions": dict(excluded_transitions),
            "splits": {name: dict(counts) for name, counts in sorted(summary.items())},
            "action_coverage": [{"split": split, "grain": grain, "action": action, **dict(counts),
                                 "root_seeds": len(action_roots[split, grain, action])}
                                for (split, grain, action), counts in sorted(action_coverage.items())],
            "feature_missing": dict(Counter(key for row in features.values() for key, value in row.items() if value is None))}
    return maps, requests, edits, transitions, data


def report_text(manifest):
    data = manifest["coverage"]
    compiled = ["# Phase 6.1 鼠王关训练数据审计", "",
                f"基线为 `{manifest['baseline']}`，保留 {data['requests']} 条评价请求、{data['unique_layouts']} 张唯一 Layout、"
                f"{data['edits']} 条父子编辑记录和 {data['transitions']} 条可定位两端状态的单动作记录。",
                f"去重后 Layout 对应 {data['unique_layout_episode_counts']} 个战斗证据条目。全部来自既有工程归档。", "",
                "## 谱系划分与标签覆盖", "",
                "| 集合 | 根种子 | 唯一 Layout | 完整草案 | S | F | P | D | 单步编辑请求 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for split, stats in data["splits"].items():
        values = [stats.get(key, 0) for key in ("root_seeds", "unique_layouts", "complete_draft",
                  "available_S", "available_F", "available_P", "available_D", "edit_single")]
        compiled.append("| " + " | ".join(map(str, [split, *values])) + " |")
    compiled.extend(["", "按根种子划分，跨集合借用档案参考的布局及其后代从训练用途隔离。已有正式独立布局与扰动排除。",
                     f"B0 根种子锚定比例为 5/1/2。战斗原记录逐份核对文件存在和清单关联，"
                     f"本次按 `{manifest['episode_file_audit']}` 模式核验 {manifest['physical_episode_hashes']} 份原记录的文件哈希。",
                     "空白标签表示缺证据。草案终局及分数只能训练同协议草案模型。",
                     "动作记录区分一次局部操作、宏操作与多步序列。动作掩码及 RL 终止信号在历史记录中未知，保留为空。",
                     "", "## 单步操作覆盖", "", "| 集合 | 动作 | 请求 | 四项分差齐全 | 独立根种子 |",
                     "| --- | --- | ---: | ---: | ---: |"])
    for row in data["action_coverage"]:
        if row["grain"] == "single":
            compiled.append(f"| {row['split']} | `{row['action']}` | {row['requests']} | {row['complete_delta']} | {row['root_seeds']} |")
    compiled.extend(["", "## 归档兼容性", "", "| 归档 | 处理 | 原因或已核验请求 |", "| --- | --- | --- |"])
    for source in manifest["sources"]:
        note = f"{source['requests']} 次" if source["status"] == "INCLUDED" else ", ".join(source["differences"])
        compiled.append(f"| `{source['run']}` | {source['status']} | {note} |")
    compiled.extend(["", "本次只读取既有证据。Godot、DepthmapX 和遗传评价新增请求均为 0。", ""])
    return "\n".join(compiled)


def write_dataset(output, files):
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {name: text.encode("utf-8") for name, text in files.items()}
    if output.exists():
        require({p.name for p in output.iterdir()} == set(payload)
                and all((output / name).read_bytes() == body for name, body in payload.items()),
                f"existing dataset differs, use a new version directory: {output}")
        return
    with TemporaryDirectory(prefix=".dataset-", dir=output.parent) as temporary:
        staged = Path(temporary) / "dataset"
        staged.mkdir()
        for name, body in payload.items():
            (staged / name).write_bytes(body)
        staged.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=OUTPUT / "runs")
    parser.add_argument("--config", type=Path, default=ROOT / "configs/phase6_dataset_v1.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify-all-episodes", action="store_true", help="re-read and hash every episode file")
    args = parser.parse_args()
    config = read(args.config)
    runs = args.runs.resolve()
    output = (args.output or OUTPUT / "learning" / config["dataset_id"]).resolve()
    require(not output.is_relative_to(runs) and not runs.is_relative_to(output), "dataset output must be separate from runs")
    implementation = {path.name: file_hash(path) for path in sorted(Path(__file__).parent.glob("*.py"))
                      if not path.name.startswith("test_")}
    layouts, occurrences, inventory, reference, excluded, heldout, anchors = load_catalog(
        runs, config, full_episodes=args.verify_all_episodes)
    maps, requests, edits, transitions, coverage = build_tables(layouts, occurrences, config["split_salt"], anchors)
    files = {"dataset_layouts.csv": csv_text(maps), "dataset_requests.csv": csv_text(requests),
             "dataset_edits.csv": csv_text(edits),
             "dataset_transitions.jsonl": "".join(json_text(value) + "\n" for value in transitions)}
    manifest = {"schema": "phase6-archived-dataset/1", "dataset_id": config["dataset_id"], "baseline": config["baseline"],
                "config_sha256": file_hash(args.config), "split_salt": config["split_salt"],
                "source_identity": reference, "sources": inventory, "coverage": coverage,
                "excluded_layout_seeds": sorted(excluded), "heldout_scenario_seeds": sorted(heldout),
                "implementation": implementation, "baseline_root_splits": anchors,
                "episode_file_audit": "all" if args.verify_all_episodes else "one_per_layout_per_run",
                "physical_episode_hashes": sum(source.get("physical_episode_hashes", 0) for source in inventory),
                "split_assignment_sha256": sha256(json_text([(r["layout_hash"], r["split"]) for r in maps]).encode()).hexdigest(),
                "evidence_status": "DRAFT", "new_godot_battles": 0, "new_depthmap_calls": 0, "new_evaluation_requests": 0}
    files["DATASET_REPORT.md"] = report_text(manifest)
    manifest["output_sha256"] = {name: sha256(text.encode()).hexdigest() for name, text in files.items()}
    files["dataset_manifest.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    write_dataset(output, files)
    print(f"Wrote or verified {len(files)} files under {output}")


if __name__ == "__main__":
    main()
