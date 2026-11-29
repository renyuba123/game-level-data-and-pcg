"""Explore parent layouts with repeatably different post-pickup behavior."""

from collections import Counter
from itertools import product
from math import dist

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read


MODE = "tactical-explore/1"
CLASSES = ("high_transfer", "low_transfer")


def transfer_time(episode):
    events = episode["events"]
    pickup = next((item for item in events if item["kind"] == "pickup_end"), None)
    if pickup is None:
        return None
    hit = next((item for item in events if item["sequence"] > pickup["sequence"]
                and item["kind"] == "hit" and item["data"]["target"] == "large_boss"), None)
    if hit is None or hit["t"] - pickup["t"] > 12.0:
        return None
    start, end = pickup["step"] - 1, hit["step"] - 1
    frames = episode["frames"]
    require(0 <= start <= end < len(frames), "tactical event lies outside the episode frames")
    origin = frames[start]["p"]
    if any(dist(origin, frame["p"]) >= 2.0 for frame in frames[start:end + 1]):
        return hit["t"] - pickup["t"]
    return None


def classify(subsets):
    require(len(subsets) == 2 and all(len(group) == 6 for group in subsets), "two balanced six-episode groups required")
    fast = [sum(value is not None and value <= 4 for value in group) for group in subsets]
    generous = [sum(value is not None and value <= 12 for value in group) for group in subsets]
    label = CLASSES[0] if min(fast) >= 5 else CLASSES[1] if max(generous) <= 2 else None
    return {"class": label, "within_4s": fast, "within_12s": generous}


def archived_profile(output, parent, packet, spec):
    evidence = output / "evaluation" / str(parent["seed"]) / parent["layout_hash"] / "episodes"
    manifest_path = evidence / "manifest.json"
    manifest = read(manifest_path)
    recipe = manifest["recipe"]
    require(manifest["complete"] and recipe["package_hash"] == packet["package_hash"]
            and recipe["layout_scale"] == spec["layout_scale"]
            and recipe["scenario_seeds"] == spec["scenario_seeds"]
            and recipe["policies"] == spec["policies"], "tactical evidence uses another experiment protocol")
    seeds = recipe["scenario_seeds"]
    expected = {f"{policy}_{seed}" for policy, seed in product(recipe["policies"], seeds)}
    require(len(expected) == 12 and expected == set(manifest["episode_hashes"]), "incomplete tactical evidence")
    subsets = []
    for offset in (0, 1):
        values = []
        for policy, seed in product(recipe["policies"], seeds[offset::2]):
            identity = f"{policy}_{seed}"
            path = evidence / f"{identity}.json"
            require(file_hash(path) == manifest["episode_hashes"][identity], "tactical episode hash differs")
            episode = read(path)
            require(episode["case_id"] == identity and episode["layout_hash"] == parent["layout_hash"],
                    "wrong tactical episode identity")
            values.append(transfer_time(episode))
        subsets.append(values)
    return classify(subsets) | {"episode_manifest_sha256": file_hash(manifest_path)}


def sample_parent(routine, candidates, find_profile, records, rng):
    by_class = {name: [] for name in CLASSES}
    profiles = {}
    for candidate in candidates:
        identity = candidate["id"]
        profile = find_profile(records[identity])
        profiles[identity] = profile
        if profile["class"]:
            by_class[profile["class"]].append(candidate)
    previous = Counter(row["tactical_explore"]["chosen_class"] for row in records.values()
                       if row.get("tactical_explore", {}).get("chosen_class"))
    available = [name for name in CLASSES if by_class[name]]
    detail = {"method": MODE, "original_parent": routine["id"], "chosen_class": None,
              "pool_counts": {name: len(rows) for name, rows in by_class.items()},
              "prior_class_requests": {name: previous[name] for name in CLASSES}}
    if not available:
        return routine, detail | {"fallback": "no_stable_class"}
    name = min(available, key=lambda label: (previous[label], len(by_class[label]), label))
    pool = by_class[name]
    selected = rng.choices(pool, weights=[candidate["weight"] for candidate in pool], k=1)[0]
    detail.update(chosen_class=name, profile=profiles[selected["id"]], fallback=None)
    return selected | {"source": "tactical_explore", "fallback": False}, detail
