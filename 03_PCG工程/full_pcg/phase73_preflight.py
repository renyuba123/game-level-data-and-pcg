"""Verify the eight preselected historical Nav4 cases without modifying them."""
from .common import ROOT, digest, read
from .shell_genome_v2 import realize
from .viewer.multiscale_archive import MultiscaleArchive, read_battle, file_hash


def verify():
    from learning_pcg.pcgrl.v2 import nav3_full_score as scoring

    config = read(ROOT / "configs/phase73_search.json")
    archive = MultiscaleArchive()
    comparison, protocol = archive.comparison()
    nodes = {node["id"]: node for node in comparison["nodes"]}
    battle_index = archive.battle_index()
    identifiers = config["initial_nodes"]
    if len(identifiers) != 8 or len(set(identifiers)) != 8:
        raise ValueError("initial cohort must contain eight distinct nodes")
    for identity in identifiers:
        node = nodes[identity]
        if not node["research_comparable"] or len(node["episodes"]) != 12:
            raise ValueError(f"{identity}: incomplete research evidence")
        layout = archive.trial_layout(node)
        if node["arm"] == "parent":
            genome = read(archive.geometry / "parents" / f"{identity}.json")["genome"]
        else:
            request = read(archive.geometry / "requests" / f"{node['geometry_request']}.json")
            genome = request["child_genome"]
        reconstructed = realize(genome)
        if reconstructed["layout_hash"] != node["layout_hash"] or digest(reconstructed["layout"]) != digest(layout):
            raise ValueError(f"{identity}: Genome V2 does not reproduce certified layout")
        if node.get("package_hash") and reconstructed["package_hash"] != node["package_hash"]:
            raise ValueError(f"{identity}: package hash changed")
        raw = []
        for episode in node["episodes"]:
            receipt = battle_index[episode["id"]]
            if receipt[2] != episode["sha256"]:
                raise ValueError(f"{episode['id']}: comparison receipt mismatch")
            read_battle(*receipt, node["layout_hash"])
            raw.append(read(receipt[0]))
        for state in ("initial", "all_open"):
            archive.space(protocol, node, state)
        if node["arm"] == "parent":
            base_protocol = read(archive.history / "evaluation_protocol.json")
            cases = {p["case"]["id"]: p["case"] for p in base_protocol["pairs"] if p["node"] == identity}
            space_path = archive.baseline / protocol["parent_space"][identity]["path"]
            protocol_path = archive.history / "evaluation_protocol.json"
        else:
            cases = {p["case"]["id"]: p["case"] for p in protocol["pairs"] if p["node"] == identity}
            space_path = archive.trial / "space" / identity / "comparison.json"
            protocol_path = archive.trial / "evaluation_protocol.json"
        if len(cases) != 12:
            raise ValueError(f"{identity}: case definitions incomplete")
        episodes_by_id = {episode["case_id"]: episode for episode in raw}
        raw = [episodes_by_id[case_id] | {"case": case} for case_id, case in cases.items()]
        recipe = {"backend": protocol["backend"], "layout_scale": protocol["case_parameters"]["layout_scale"],
                  "layout_hash": node["layout_hash"], "package_hash": reconstructed["package_hash"],
                  "combat": raw[0]["combat"],
                  "cases": {case["case_id"]: file_hash(battle_index[identity + "/" + case["case_id"]][0])
                            for case in raw}}
        score = scoring.calculate(reconstructed, space_path, raw, recipe, file_hash(protocol_path))
        summary = scoring.score_view(score, raw, protocol["case_parameters"]["minimum_winning_routes"])
        for axis in "SFPD":
            if summary["axes"][axis] != node["scores"][axis]:
                raise ValueError(f"{identity}: recomputed {axis} differs: {summary['axes'][axis]!r} vs {node['scores'][axis]!r}")
        print(identity, reconstructed["layout_hash"], "12 battles, space and four scores verified", flush=True)
    return True


if __name__ == "__main__":
    verify()
