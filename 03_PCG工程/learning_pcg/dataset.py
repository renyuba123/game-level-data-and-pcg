"""Extract versioned layout and edit tables from certified Phase 4 archives."""

from collections import Counter, defaultdict, deque
from math import dist, pi
from statistics import mean, pstdev

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import digest, read
from .evidence import AXES, STATUSES, trial_header, verify_evidence


def baseline_splits(seeds, salt):
    ordered = sorted(set(seeds), key=lambda seed: digest([salt, seed]))
    require(len(ordered) >= 4, "too few independent baseline roots to split")
    tests = max(1, len(ordered) // 4)
    validation = max(1, len(ordered) // 8)
    labels = ["train"] * (len(ordered) - tests - validation) + ["validation"] * validation + ["test"] * tests
    return dict(zip(ordered, labels, strict=True))


def split_for(seed, salt, anchors=None):
    if anchors is not None and seed in anchors:
        return anchors[seed]
    bucket = int(digest([salt, seed])[:8], 16) % 100
    return "train" if bucket < 70 else "validation" if bucket < 85 else "test"


def layout_features(layout):
    rooms = layout["rooms"]
    areas = [room["area"] for room in rooms]
    portals = layout["portals"]
    types = Counter(portal["kind"] for portal in portals)
    degree = Counter(node for edge in layout["topology"]["edges"] for node in edge)
    xmin, zmin, xmax, zmax = layout["bounds"]
    metrics = layout["metrics"]
    supply_distances = [dist(layout["spawn"]["position"], item["position"]) for item in layout["supplies"]]
    features = {"room_count": len(rooms), "net_m2": metrics["net_area"], "room_area_mean_m2": mean(areas),
                "room_area_std_m2": pstdev(areas), "room_area_min_m2": min(areas), "room_area_max_m2": max(areas),
                "hall_aspect": metrics["hall_aspect"], "width_m": xmax - xmin, "depth_m": zmax - zmin,
                "fill_ratio": metrics["fill"], "left_net_m2": metrics["left_net"], "right_net_m2": metrics["right_net"],
                "edge_count": len(layout["topology"]["edges"]), "cycle_count": layout["topology"]["cycles"],
                "degree_max": max(degree.values(), default=0), "hall_degree": degree["hall"],
                "leaf_count": sum(degree[room["id"]] == 1 for room in rooms),
                "portal_count": len(portals), "portal_width_min_m": min(p["width"] for p in portals),
                "portal_width_mean_m": mean(p["width"] for p in portals),
                "obstacle_count": len(layout["obstacles"]),
                "obstacle_area_ratio": sum(pi * item["radius"]**2 for item in layout["obstacles"]) / layout["area"],
                "player_boss_spawn_distance_m": dist(layout["spawn"]["position"], layout["boss"]["position"]),
                "player_supply_nearest_m": min(supply_distances, default=None),
                "player_supply_mean_m": mean(supply_distances) if supply_distances else None,
                "supply_count": len(supply_distances),
                "initial_boss_reach_ratio": len(layout["validation"]["states"]["initial_boss"]["rooms_reached"]) / len(rooms)}
    features.update({f"portal_{kind}_count": types[kind] for kind in ("normal", "through", "break", "window")})
    return {f"f_{key}": value for key, value in features.items()}


def evidence_labels(row, evidence):
    summary, score = evidence["summary"], evidence["score"]
    require(row["scores"] == summary["scores"] and row["outcomes"] == summary["outcomes"]
            and row["missing"] == summary["missing"] and row.get("violations", {}) == summary["violations"],
            f"generation label disagrees with certificate: {row['id']}")
    available = row["status"] in {"COMPLETE_DRAFT", "UNCERTAIN"} and not summary["violations"]
    values = {axis: score["available_scores"].get(axis) if available else None for axis in AXES}
    complete = all(v is not None for v in values.values())
    quality = sum(values[k] * w for k, w in zip(AXES, (.15, .35, .30, .20))) if complete else None
    require(quality is None or abs(quality - score["display_Q"]) <= 1e-8, f"display Q differs: {row['id']}")
    return {**values, "Q": quality, "win_rate": summary["outcomes"].get("victory", 0) / evidence["episode_count"]
            if available else None, "archive_status": row["status"], "scorer_status": score["status"],
            "missing": summary["missing"], "violations": summary["violations"],
            "episode_count": evidence["episode_count"]}


def load_catalog(runs, config, *, full_episodes=False):
    baseline = config["baseline"]
    order = [baseline, *sorted(name for name in config["sources"] if name != baseline)]
    base_registration, base_config, base_identity = trial_header(runs / baseline)
    excluded_seeds = set(base_config["excluded_layout_seeds"])
    heldout_scenarios = set(base_config["combat"]["sampling"]["heldout_seeds"])
    require(not heldout_scenarios.intersection(base_config["scenario_seeds"]), "formal heldout scenarios in baseline")
    reference, layouts, occurrences, inventory = None, {}, [], []
    for name in order:
        root = runs / name
        registration, settings, signature = trial_header(root)
        info = {"run": name, "checkpoint": config["sources"][name], "source_identity_sha256": digest(signature),
                "registration_sha256": file_hash(root / "registration.json"),
                "config_sha256": file_hash(root / "config_snapshot.json")}
        differences = sorted(key for key in signature if signature[key] != base_identity[key])
        if differences:
            info.update(status="INCOMPATIBLE", differences=differences, evaluator_paths_differ=sorted(
                key for key in signature["evaluator"].keys() | base_identity["evaluator"].keys()
                if signature["evaluator"].get(key) != base_identity["evaluator"].get(key)))
            inventory.append(info)
            print(f"{name}: incompatible ({', '.join(differences)})", flush=True)
            continue
        arm = "random" if settings.get("sampling") == "independent" else "genetic"
        count, episodes_hashed, verified, earlier, generations, certificates = 0, 0, {}, {}, {}, {}
        for generation in range(info["checkpoint"] + 1):
            path = root / arm / f"generation_{generation:02}.json"
            generations[path.relative_to(root).as_posix()] = file_hash(path)
            raw = read(path)
            require(raw["generation"] == generation and raw["arm"] == arm and len(raw["requests"]) == settings["population"],
                    f"generation does not reconcile: {path}")
            for row in raw["requests"]:
                identity, key = row["id"], row.get("layout_hash")
                require(identity not in earlier and row["status"] in STATUSES and row["seed"] not in excluded_seeds,
                        f"invalid occurrence or heldout layout: {name}/{identity}")
                parents = row.get("parents") or []
                older = len(parents) == 1 and parents[0] in earlier and earlier[parents[0]]["generation"] < generation
                require((older if generation > 0 and arm == "genetic" else not parents)
                        and digest(row["genome"]) == row["genome_hash"], f"broken ancestry or genome: {name}/{identity}")
                parent = earlier[parents[0]] if parents else None
                parent_hash = parent["row"]["layout_hash"] if parent else None
                seed = parent["root_seed"] if parent else row["seed"]
                require(seed == row["seed"] and (parent is None or parent_hash == row["parent_layout_hash"]),
                        f"broken parent layout: {name}/{identity}")
                donor = row.get("archive_reference")
                if donor:
                    require(donor["id"] in earlier and earlier[donor["id"]]["generation"] < generation
                            and donor["layout_hash"] == earlier[donor["id"]]["row"]["layout_hash"],
                            f"unresolved donor: {name}/{identity}")
                    donor_seed = earlier[donor["id"]]["root_seed"]
                else:
                    donor_seed = None
                occurrence = {"run": name, "generation": generation, "generation_path": path.relative_to(root).as_posix(),
                              "row": row, "parent": parent, "root_seed": seed, "donor_seed": donor_seed,
                              "in_current_pareto": identity in raw["current_pareto"],
                              "in_cumulative_pareto": identity in raw["cumulative_pareto"]}
                earlier[identity] = occurrence
                occurrences.append(occurrence)
                count += 1
                if not key:
                    require(row["status"] in {"INVALID", "ERROR"}, f"scored row without layout: {name}/{identity}")
                    continue
                if key not in verified:
                    result = verify_evidence(root, row, registration, settings, reference, full_episodes=full_episodes)
                    episodes_hashed += result["episodes_hashed"]
                    reference = result["identity"]
                    certificates[result["certificate"]] = result["certificate_sha256"]
                    verified[key] = {"seed": seed, "layout": result["layout"], "labels": evidence_labels(row, result),
                                     "evidence": {k: result[k] for k in ("certificate", "certificate_sha256", "packet")},
                                     "run": name, "id": identity, "generation_path": occurrence["generation_path"],
                                     "episode_count": result["episode_count"]}
                record = verified[key]
                require(record["labels"]["archive_status"] == row["status"], f"repeat status differs: {name}/{identity}")
                require(all(record["labels"][axis] is None or record["labels"][axis] == row["scores"].get(axis)
                            for axis in AXES),
                        f"repeat scores differ: {name}/{identity}")
                occurrence["evidence"] = record["evidence"]
                prior = layouts.setdefault(key, record)
                require(prior["seed"] == seed and prior["labels"] == record["labels"],
                        f"same layout has conflicting certified evidence: {key}")
        if info["checkpoint"] == settings["reproductions"]:
            overview = read(root / "overview.json")
            require(count == overview["requests"] == registration["total_requests"]
                    and len(verified) == overview["evaluated_layouts"], f"run totals differ: {name}")
            info["overview_sha256"] = file_hash(root / "overview.json")
        info.update(status="INCLUDED", requests=count, verified_layouts=len(verified), generation_sha256=generations,
                    certificate_bundle_sha256=digest(certificates), physical_episode_hashes=episodes_hashed)
        inventory.append(info)
        print(f"{name}: {count} requests, {len(verified)} verified layouts", flush=True)
    require(reference is not None and base_registration["run_id"] == baseline, "baseline could not be verified")
    anchors = baseline_splits(base_config["initial_seeds"], config["split_salt"])
    return layouts, occurrences, inventory, reference, excluded_seeds, heldout_scenarios, anchors


def isolate(layouts, occurrences, salt, anchors=None):
    splits = {key: split_for(row["seed"], salt, anchors) for key, row in layouts.items()}
    descendants, blocked = defaultdict(set), {}
    for occurrence in occurrences:
        key = occurrence["row"].get("layout_hash")
        if not key:
            continue
        if parent := occurrence["parent"]:
            descendants[parent["row"]["layout_hash"]].add(key)
        donor = occurrence["donor_seed"]
        if donor is not None:
            descendants[occurrence["row"]["archive_reference"]["layout_hash"]].add(key)
            if splits[key] != split_for(donor, salt, anchors):
                blocked[key] = "cross_split_reference_donor"
    queue = deque(sorted(blocked))
    while queue:
        for child in sorted(descendants[queue.popleft()] - blocked.keys()):
            blocked[child] = "descendant_of_cross_split_reference"
            queue.append(child)
    return splits, blocked


def operation_grain(row):
    operations = row.get("operations") or []
    if not operations:
        return "none"
    if len(operations) > 1:
        return "sequence"
    if operations[0]["kind"] in {"archive_reference", "rewrite_region"}:
        return "macro"
    return "single"


def occurrence_id(occurrence):
    return f"{occurrence['run']}/{occurrence['row']['id']}"
