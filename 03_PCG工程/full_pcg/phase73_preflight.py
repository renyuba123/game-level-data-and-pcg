"""Verify the eight preselected historical Nav4 cases without modifying them."""
from .common import ROOT, digest, read
from .shell_genome_v2 import realize
from .viewer.multiscale_archive import MultiscaleArchive, read_battle


def verify():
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
        for episode in node["episodes"]:
            receipt = battle_index[episode["id"]]
            if receipt[2] != episode["sha256"]:
                raise ValueError(f"{episode['id']}: comparison receipt mismatch")
            read_battle(*receipt, node["layout_hash"])
        for state in ("initial", "all_open"):
            archive.space(protocol, node, state)
        print(identity, reconstructed["layout_hash"], "12 battles, two spatial states verified", flush=True)
    return True


if __name__ == "__main__":
    verify()
