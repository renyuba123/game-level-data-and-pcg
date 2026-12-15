"""Use an existing exploratory request to look for an unseen room graph."""

from collections import Counter
from random import Random

import networkx as nx

from full_pcg.common import digest
from full_pcg.shell_genome import apply_edit, graph, proposals, realize
from full_pcg.single_parent.operators import describe_edit, edit


MODE = "topology-explore/1"


class Topologies:
    def __init__(self):
        self.key_by_layout = {}
        self.buckets = {}

    def find(self, layout):
        key = layout["layout_hash"]
        if key not in self.key_by_layout:
            candidate = graph(layout)
            label = nx.weisfeiler_lehman_graph_hash(candidate)
            bucket = self.buckets.setdefault(label, [])
            offset = next((i for i, exemplar in enumerate(bucket) if nx.is_isomorphic(candidate, exemplar)),
                          len(bucket))
            if offset == len(bucket):
                bucket.append(candidate)
            self.key_by_layout[key] = (label, offset)
        return self.key_by_layout[key]


def sample_novel(available, current_classes, usage, classes, rng):
    rare = [entry for entry in available if classes[entry["id"]] not in current_classes]
    if not rare:
        return None
    minimum = min(usage[classes[entry["id"]]] for entry in rare)
    shortlist = [entry for entry in rare if usage[classes[entry["id"]]] == minimum]
    return rng.choices(shortlist, [entry["weight"] for entry in shortlist], k=1)[0]


def check_edits(parent, packet, finder, previous_classes, rng, limit):
    genome = parent["genome"]
    actions = [action for action in proposals(genome, packet["layout"]) if action[0] != "shift_opening"]
    rng.shuffle(actions)
    checked = []
    for action in actions[:limit]:
        row = {"operation": list(action)}
        checked.append(row)
        try:
            child = apply_edit(genome, action, rng)
            result = realize(child)
        except ValueError as exc:
            row["reason"] = str(exc)
            continue
        if finder.find(result["layout"]) in previous_classes:
            row["reason"] = "topology_already_seen"
            continue
        return child, result, checked
    return None, None, checked


class Exploration:
    def __init__(self, spec, records, packets, survivors, exploratory, slots, generation):
        self.spec = spec
        self.records = records
        self.packets = packets
        self.finder = Topologies()
        self.classes = {key:self.finder.find(packets[row["layout_hash"]]["layout"])
                        for key,row in records.items()
                        if row["status"] in {"COMPLETE_DRAFT", "UNCERTAIN"} and row.get("layout_hash")}
        self.previous = set(self.classes.values())
        self.current = {self.classes[row["id"]] for row in survivors if row["id"] in self.classes}
        self.usage = Counter(self.classes[row["parents"][0]] for row in records.values() if row["parents"])
        self.pool = exploratory
        self.slot = (Random(f"{spec['optimizer_seed']}:{MODE}:{generation}").choice(sorted(slots))
                     if slots else None)

    def propose(self, original_sample, rng, key):
        parent = self.records[original_sample["id"]]
        base = self.packets[parent["layout_hash"]]
        ordinary, packet = edit(parent, base, rng, self.spec)
        ordinary_hash = packet["layout"]["layout_hash"] if packet else None
        record = {"ordinary_layout_hash":ordinary_hash,"ordinary_parent":parent["id"],
                  "ordinary_checks":ordinary["checks"],"attempts":[]}
        ordinary["topology_explore"] = record
        if packet is not None and self.finder.find(packet["layout"]) not in self.previous:
            record["decision"] = "ordinary_already_novel"
            return ordinary, packet, original_sample
        retries = min(4, self.spec["max_repairs"] - ordinary["checks"])
        if retries <= 0:
            record["decision"] = "ordinary_used_budget"
            return ordinary, packet, original_sample
        sample = sample_novel(self.pool, self.current, self.usage, self.classes,
                              Random(f"{key}:{MODE}:parent"))
        selected = sample or original_sample
        target = self.records[selected["id"]]
        target_packet = self.packets[target["layout_hash"]]
        child, novel, checks = check_edits(target, target_packet, self.finder, self.previous,
                                          Random(f"{key}:topology-edit/1"), retries)
        record.update(attempts=checks, examined_parent=target["id"])
        if novel is None:
            record["decision"] = "no_novel_legal_edit"
            ordinary["checks"] += len(checks)
            return ordinary, packet, original_sample
        record["decision"] = "new_topology"
        action = tuple(checks[-1]["operation"])
        details = describe_edit(target["genome"],child,target_packet["layout"],novel["layout"],action)
        proposal = {"parents":[target["id"]], "parent_layout_hash":target["layout_hash"],
                    "genome":child, "genome_hash":digest(child), "edit":"diff", "edit_target":1,
                    "operation":list(action), "operations":[details],
                    "failures":[{"operation":row["operation"],"issue":row["reason"]} for row in checks
                                if "reason" in row],
                    "checks":ordinary["checks"]+len(checks), "topology_explore":record}
        return proposal, novel, selected | {"source":"explore", "fallback":False}
