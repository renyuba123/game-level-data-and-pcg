"""Rank a bounded set of legal edits using repeated spatial evidence from the parent."""

from collections import defaultdict
from itertools import combinations
from math import dist, inf
from random import Random
from statistics import median

import networkx as nx
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import unary_union
from shapely.prepared import prep

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.shell_depthmap import aperture
from full_pcg.common import digest, read
from full_pcg.shell_genome import SIBLINGS, apply_edit, proposals, realize
from full_pcg.single_parent.operators import describe_edit, edit, rewrite_region


def modes(spec, generation, focus):
    rng = Random(f"{spec['optimizer_seed']}:targeted-slots:{generation}")
    slots = sorted(focus)
    rng.shuffle(slots)
    count = spec["population"] // 4
    return {slot: "local" if i < count else "regional" for i, slot in enumerate(slots[:count * 2])}


def _rooms(layout):
    return {r["id"]: prep(Polygon(r["polygon"])) for r in layout["rooms"]}


def _room_at(rooms, xy):
    point = Point(xy)
    return next((name for name, region in rooms.items() if region.covers(point)), None)


def _pair(portal):
    return tuple(sorted((portal["a"], portal["b"])))


def _openings(layout, ids):
    # A portal ID is local to the parent Layout. A child matches physical
    # openings by semantic room pair, type and old location.
    return [(list(_pair(p)), p["kind"], p["center"]) for p in layout["portals"] if p["id"] in ids]


def _state(layout, witness):
    available = {p["id"]: p for p in layout["portals"] if p["kind"] in ("through", "break")}
    opened = set()
    for pair, kind, center in witness["opened"]:
        options = [(dist(center, p["center"]), id) for id, p in available.items()
                   if _pair(p) == tuple(pair) and p["kind"] == kind]
        if options:
            gap, id = min(options)
            if gap <= 0.7:
                opened.add(id)
                del available[id]
    return frozenset(opened)


def find_hotspots(packet, episodes, scale):
    layout = packet["layout"]
    rooms = _rooms(layout)
    supplies = {s["id"]: s for s in layout["supplies"]}
    groups = defaultdict(list)

    def sample(frame):
        return dict(p=[v / scale for v in frame["p"]], b=[v / scale for v in frame["b"]],
                    opened=_openings(layout, frame["opened"]))

    for episode in episodes:
        frames = episode["frames"]
        hz = episode["physics_hz"]
        end = frames[-1]
        pickups = [e for e in episode["events"] if e["kind"] == "pickup_end"]
        room = _room_at(rooms, sample(end)["p"])
        failed = episode["result"] != "victory"
        candidates = []

        # A win can still contain a repeated near-capture. Record it only
        # when the post-pickup engine observed both a close threat and no
        # clearance for a short escaping move in the pickup room.
        for event in pickups:
            step = event["step"]
            zone = supplies[event["data"]["id"]]["room_id"]
            retained = failed and room == zone and step >= len(frames) - 7 * hz
            constrained = any(
                frame.get("boss_eta_s") is not None and frame.get("escape_s") is None
                and _room_at(rooms, sample(frame)["p"]) == zone
                for frame in frames[step - 1:step + 3 * hz:max(1, hz // 4)]
            )
            if retained or constrained:
                candidates.append(("pickup_exit", zone, step, sample(frames[step - 1])))

        if failed and end["loaded"] + end["reserve"] <= 2:
            taken = {e["data"]["id"] for e in pickups}
            pos = sample(end)["p"]
            remaining = [s for id, s in supplies.items() if id not in taken]
            if remaining:
                pack = min(remaining, key=lambda s: (dist(pos, s["position"]), s["id"]))
                start = next((index for index in range(max(0, len(frames) - 5 * hz), len(frames))
                              if frames[index]["loaded"] + frames[index]["reserve"] <= 4), len(frames) - 1)
                candidates.append(("low_ammo", pack["room_id"], start + 1, sample(frames[start])))

        blocked = defaultdict(list)
        last_visible = -hz * 2
        weapon_range = episode["combat"]["weapon"]["range_m"]
        for i, frame in enumerate(frames):
            if frame.get("boss_visible"):
                last_visible = i
            if (i % max(1, hz // 4) == 0 and i - last_visible <= hz and not frame.get("muzzle_clear")
                    and frame["gap"] <= weapon_range and frame["loaded"] > 0):
                region = _room_at(rooms, sample(frame)["p"])
                if region:
                    blocked[region].append((i, frame))
        for region, series in blocked.items():
            if len(series) >= 3:
                i, frame = series[len(series) // 2]
                candidates.append(("blocked_shot", region, i + 1, sample(frame)))

        # A case contributes at most one observation to each hotspot.
        observed = set()
        for kind, region, step, witness in candidates:
            linked = [p for p in layout["portals"] if region in (p["a"], p["b"])]
            gate = min(linked, key=lambda p: (dist(witness["p"], p["center"]), p["id"]), default=None)
            key = kind, region, gate["id"] if gate else ""
            if key not in observed:
                groups[key].append(witness | {"case": episode["case_id"], "step": step, "outcome": episode["result"]})
                observed.add(key)
    return [
        {"problem": kind, "room": room, "portal": portal or None, "episode_count": len(items),
         "cases": [w["case"] for w in items], "samples": items[:3]}
        for (kind, room, portal), items in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
        if len(items) >= 2
    ]


def _winning_guards(packet, episodes, scale):
    layout = packet["layout"]
    guards = []
    policies = set()
    for episode in episodes:
        policy = episode["case_id"].rsplit("_", 1)[0]
        if episode["result"] != "victory" or policy in policies:
            continue
        policies.add(policy)
        events = episode["events"]
        pickup = next((e for e in events if e["kind"] == "pickup_end"), None)
        hit = next((e for e in reversed(events) if e["kind"] == "hit"
                    and e["data"].get("target") == "large_boss" and e["data"].get("phase") == 2), None)
        for event in (pickup, hit):
            if event is None:
                continue
            frame = episode["frames"][event["step"] - 1]
            guards.append({"p":[v / scale for v in frame["p"]], "b":[v / scale for v in frame["b"]],
                           "opened":_openings(layout, frame["opened"]), "case":episode["case_id"],
                           "step":event["step"], "supply":event["data"].get("id"),
                           "kind":event["kind"]})
    return guards


def parent_hotspots(output, parent, packet, spec):
    root = output / "evaluation" / str(parent["seed"]) / parent["layout_hash"] / "episodes"
    manifest = read(root / "manifest.json")
    recipe = manifest["recipe"]
    require(manifest["complete"] and recipe["package_hash"] == packet["package_hash"]
            and recipe["layout_scale"] == spec["layout_scale"] and recipe["combat"] == spec["combat"]
            and recipe["decision_variant"] == spec["decision_variant"], "targeted parent evidence mismatch")
    hashes = manifest["episode_hashes"]
    expected = {f"{policy}_{seed}" for policy in spec["policies"] for seed in spec["scenario_seeds"]}
    require(set(hashes) == expected, "targeted parent evidence has a different cohort")
    episodes = []
    for name, wanted in sorted(hashes.items()):
        path = root / f"{name}.json"
        require(file_hash(path) == wanted, f"targeted parent episode changed: {name}")
        episode = read(path)
        require(episode["case_id"] == name and episode["layout_hash"] == parent["layout_hash"],
                "targeted parent episode identity mismatch")
        episodes.append(episode)
    spots = find_hotspots(packet, episodes, spec["layout_scale"])
    if spec.get("targeting") != "evidence_v2":
        return spots
    return {"hotspots":[h for h in spots if h["problem"] in ("pickup_exit", "low_ammo")
                        and any(w["outcome"] != "victory" for w in h["samples"])],
            "winning_guards":_winning_guards(packet, episodes, spec["layout_scale"])}


def _portal_time(kind, role, opened, length, packet, spec):
    combat = spec["combat"]
    travel = length * spec["layout_scale"] / combat[role]["speed_mps"]
    if kind == "window":
        return packet["window"]["duration_s"] if role == "player" else None
    if opened or kind == "normal":
        return travel
    if role == "player":
        return travel + combat["portals"]["through_player_squeeze_s"] if kind == "through" else None
    return travel + combat["portals"][f"{kind}_boss_smash_s"]


class RouteProxy:
    """Bounded visibility graph on the exported clearance mesh. Missing paths stay unknown."""

    def __init__(self, packet, spec, role):
        self.packet, self.spec, self.role = packet, spec, role
        mesh = unary_union([Polygon(t) for t in packet["navigation"][role]])
        self.clearance = prep(mesh.buffer(1e-6))
        self.links = {l["portal"]: l for l in packet["links"] if l["role"] == role}
        points = {tuple(p) for l in self.links.values() for p in l["points"]}
        points.update(tuple(r["center"]) for r in packet["layout"]["rooms"]
                      if self.clearance.covers(Point(r["center"])))
        self.points = sorted(points)
        self.rate = spec["layout_scale"] / spec["combat"][role]["speed_mps"]
        self.fixed = nx.Graph()
        self.fixed.add_nodes_from(self.points)
        for a, b in combinations(self.points, 2):
            if self.clearance.covers(LineString([a, b])):
                self.fixed.add_edge(a, b, weight=dist(a, b) * self.rate)
        self.cache = {}

    def distances(self, origin, opened, target=None):
        if opened not in self.cache:
            connection = self.fixed.copy()
            for id, link in self.links.items():
                a, b = map(tuple, link["points"])
                cost = _portal_time(link["kind"], self.role, id in opened, dist(a, b), self.packet, self.spec)
                if cost is not None:
                    connection.add_edge(a, b, weight=min(cost, connection.get_edge_data(a, b, {}).get("weight", inf)))
            self.cache[opened] = connection
        connection = self.cache[opened].copy()
        for pos in (origin,) if target is None else (origin, target):
            if not self.clearance.covers(Point(pos)):
                continue
            if pos in connection:
                continue
            for x in list(connection.nodes):
                if self.clearance.covers(LineString([pos, x])):
                    connection.add_edge(pos, x, weight=dist(pos, x)*self.rate)
        return nx.single_source_dijkstra_path_length(connection, origin) if origin in connection else {}


class LayoutProxy:
    def __init__(self, packet, spec):
        self.packet, self.spec = packet, spec
        self.layout = packet["layout"]
        self.rooms = _rooms(self.layout)
        self.route = {}
        self.opaque = {}

    def _routes(self, role):
        if role not in self.route:
            self.route[role] = RouteProxy(self.packet, self.spec, role)
        return self.route[role]

    def retains_winner(self, origin, witness):
        p = Point(witness["p"])
        if origin._routes("player").clearance.covers(p) and not self._routes("player").clearance.covers(p):
            return False
        if witness["kind"] == "hit":
            shot = {"problem":"blocked_shot"}
            return origin.evaluate(shot, witness) != 1 or self.evaluate(shot, witness) == 1
        packs = [{pack["id"]: pack for pack in layout["supplies"]}
                 for layout in (origin.layout, self.layout)]
        original, current = (items.get(witness["supply"]) for items in packs)
        if original is None:
            return True
        if current is None:
            return False
        radius = self.spec["combat"]["supplies"]["pickup_radius_m"] / self.spec["layout_scale"]
        return (p.distance(Point(original["position"])) > radius
                or p.distance(Point(current["position"])) <= radius)

    def evaluate(self, hotspot, witness):
        p, b = tuple(witness["p"]), tuple(witness["b"])
        opened = _state(self.layout, witness)
        if hotspot["problem"] == "blocked_shot":
            if opened not in self.opaque:
                opaque = [shape(self.layout["base_obstacles"])]
                for gate in self.layout["portals"]:
                    if gate["kind"] != "normal" and gate["id"] not in opened:
                        opaque.append(aperture(*gate["segment"], gate["kind"]).buffer(.09, cap_style="flat"))
                self.opaque[opened] = unary_union(opaque)
            if any(self.opaque[opened].covers(Point(q)) for q in (p, b)):
                return None
            if dist(p, b) * self.spec["layout_scale"] > self.spec["combat"]["weapon"]["range_m"]:
                return None
            return float(not self.opaque[opened].intersects(LineString([p, b])))

        player = self._routes("player")
        if hotspot["problem"] == "low_ammo":
            room = hotspot["room"]
            costs = []
            for item in self.layout["supplies"]:
                if room != item["room_id"]:
                    continue
                target = tuple(item["position"])
                cost = player.distances(p, opened, target).get(target)
                if cost is not None:
                    costs.append(cost)
            return -min(costs) if costs else None

        room = _room_at(self.rooms, p)
        if room is None:
            return None
        player_eta = player.distances(p, opened)
        boss = self._routes("boss")
        boss_eta = boss.distances(b, opened)
        options = {}
        for gate in self.layout["portals"]:
            if room not in (gate["a"], gate["b"]):
                continue
            id = gate["id"]
            a, z = map(tuple, player.links[id]["points"])
            if _room_at(self.rooms, a) != room:
                a, z = z, a
            other = gate["b"] if gate["a"] == room else gate["a"]
            if _room_at(self.rooms, a) != room or _room_at(self.rooms, z) != other:
                continue
            cross = _portal_time(gate["kind"], "player", id in opened, dist(a, z), self.packet, self.spec)
            if cross is None or a not in player_eta:
                continue
            boss_link = boss.links[id]["points"]
            earliest = min((boss_eta.get(tuple(end), inf) for end in boss_link), default=inf)
            if earliest == inf:
                continue
            # Coarse arrival margin at the opening. It uses complete traversal
            # for the player and earliest reachable approach for the Boss.
            margin = max(-3.0, min(3.0, earliest - (player_eta[a] + cross)))
            options[other] = max(margin, options.get(other, -inf))
        if not options:
            return None
        return max(options.values()) + .25 * sum(value > 0 for value in options.values())


def _actions(parent, packet, spec, mode, hotspot):
    room = hotspot["room"]
    portal = next((p for p in packet["layout"]["portals"] if p["id"] == hotspot["portal"]), None)
    if mode == "regional":
        return [("rewrite_region", a, b) for a, b in SIBLINGS
                if a in spec["full_edit_regions"] and (room in (a, b) or portal and {a, b} & set(_pair(portal)))
                and a in dict(parent["genome"]["partitions"])]
    result = [action for action in proposals(parent["genome"], packet["layout"])
              if action[0] in ("shift_opening", "move_partition", "split", "restore_connection")
              and room in action[1:]]
    return sorted(result, key=lambda a: (not (portal and tuple(a[1:]) == _pair(portal)), a))


def targeted_edit(parent, base, rng, spec, mode, hotspots, key):
    tried = []
    resolved = []
    measured = set()
    targeted_rng = Random(f"{key}:evidence")
    baseline = LayoutProxy(base, spec)
    revised = spec.get("targeting") == "evidence_v2"
    guards = hotspots["winning_guards"] if revised else []
    if revised:
        hotspots = hotspots["hotspots"]
        # Preserve the exact original B proposal whenever no better local
        # option can be supported. Both use the same bounded repair budget.
        fallback, fallback_packet = edit(parent, base, rng, spec)
        fallback_proxy = LayoutProxy(fallback_packet, spec) if fallback_packet else None
    max_checks = min(4, spec["max_repairs"] - fallback["checks"]) if revised else min(4, spec["max_repairs"] // 2)
    selected = None
    for hotspot in hotspots:
        actions = _actions(parent, base, spec, mode, hotspot)
        if not actions:
            continue
        resolved.append({k: v for k, v in hotspot.items() if k != "samples"})
        old = [baseline.evaluate(hotspot, witness) for witness in hotspot["samples"]]
        if sum(value is not None for value in old) < 2:
            continue
        compare = ([fallback_proxy.evaluate(hotspot, witness) for witness in hotspot["samples"]]
                   if revised and fallback_proxy else old)
        # Cycle through the relevant actions, allowing two geometric variants
        # for a single target. Verify each proposal through the same exporter.
        for action in actions + actions:
            if len(tried) >= max_checks:
                break
            attempt = {"action": list(action), "problem": hotspot["problem"], "room": hotspot["room"]}
            tried.append(attempt)
            try:
                if mode == "regional":
                    genome, packet = rewrite_region(parent["genome"], base, action, targeted_rng)
                else:
                    genome = apply_edit(parent["genome"], action, targeted_rng)
                    packet = realize(genome)
                id = packet["layout"]["layout_hash"]
                if id == parent["layout_hash"] or id in measured:
                    raise ValueError("unchanged_or_already_checked")
            except ValueError as exc:
                attempt["issue"] = str(exc)
                continue
            measured.add(id)
            proxy = LayoutProxy(packet, spec)
            new = [proxy.evaluate(hotspot, witness) for witness in hotspot["samples"]]
            diffs = ([child - max(parent, control) for parent, control, child in zip(old, compare, new)
                      if None not in (parent, control, child)] if revised else
                     [b - a for a, b in zip(old, new) if a is not None and b is not None])
            attempt.update(layout_hash=id, before=old, after=new, paired_samples=len(diffs))
            if revised:
                attempt["original_proposal"] = compare
            if len(diffs) < 2:
                continue
            margin = median(diffs)
            attempt["proxy_gain"] = margin
            threshold = .15 if revised else 1e-4
            if margin <= threshold or (selected is not None and margin <= selected[0]):
                continue
            if revised:
                rejected = [f"{w['case']}:{w['step']}" for w in guards if not proxy.retains_winner(baseline, w)]
                attempt["protected_witnesses"] = len(guards)
                attempt["regressed_witnesses"] = rejected
                if rejected:
                    continue
            selected = margin, genome, packet, action, hotspot
        if selected is not None or len(tried) >= max_checks:
            break

    provenance = dict(mode=mode, attempted=tried, considered=resolved)
    if revised:
        provenance["original_layout"] = fallback_packet["layout"]["layout_hash"] if fallback_packet else None
        provenance["winning_guards"] = guards
    if selected is None:
        row, packet = ((fallback, fallback_packet) if revised else
                       edit(parent, base, rng, spec | {"max_repairs": spec["max_repairs"] - len(tried)}))
        row["checks"] += len(tried)
        row["targeting"] = provenance | {"fallback": "no_positive_matched_proxy" if resolved else "no_actionable_repeated_evidence"}
        return row, packet

    gain, genome, packet, action, hotspot = selected
    operation = describe_edit(parent["genome"], genome, base["layout"], packet["layout"], action)
    row = dict(parents=[parent["id"]], parent_layout_hash=parent["layout_hash"], genome=genome,
               genome_hash=digest(genome), edit="full" if mode == "regional" else "diff", edit_target=1,
               operation=operation["operation"], operations=[operation], failures=[],
               checks=len(tried) + (fallback["checks"] if revised else 0))
    row["targeting"] = provenance | {"chosen": {k: v for k, v in hotspot.items() if k != "samples"},
                                      "witnesses": hotspot["samples"], "proxy_gain": gain, "fallback": None}
    return row, packet
