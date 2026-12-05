"""Explicit, versioned shell Genome for single-parent geometric experiments."""

from copy import deepcopy

from shapely.geometry import Polygon, shape

from .common import ROOT, digest, read
from .godot_export import package
from .shell_genome import SIBLINGS, initial, polygons, realize as realize_v1, serialize
from .shell_layout import attempt, certify_navigation, corner_l, unequal_pair


SCHEMA = "shell-genome/2"
PORTAL_FIELDS = ("id","a","b","kind","width","center","tangent")


def macro_region(name):
    if name in ("hall","foyer"):
        return "hall"
    if name.startswith("east"):
        return "east"
    if name.startswith(("left","north","south")):
        return "west"
    raise ValueError("unknown_macro_region:"+name)


def pairs(cells):
    return (*SIBLINGS, *((name.removesuffix("_side"),name) for name in cells if name.endswith("_side")))


def material(genome):
    return {k:genome[k] for k in ("schema","origin","macro","meso","micro")}


def pack_tactics(layout):
    return {k:deepcopy(layout[k]) for k in ("obstacles","supplies","spawn","boss")}


def migrate(v1, known_packet=None):
    """Lift exact realized content, retaining a receipt for byte-identical V1 export."""
    packet = realize_v1(v1)
    if known_packet is not None and packet["package_hash"] != known_packet["package_hash"]:
        raise ValueError("legacy_package_identity_changed")
    layout = packet["layout"]
    info = {}
    traced = attempt(v1["seed"],v1["door_attempt"],trace=info)
    if not shape(traced["floor"]).equals(shape(layout["floor"])):
        raise ValueError("source_envelope_trace_does_not_match")
    cells = polygons(v1["partitions"])
    parentage = {}
    for name in cells:
        parentage[name] = next((host for host,child in pairs(cells) if child==name),name)
    result = {
        "schema":SCHEMA,
        "origin":{"seed":v1["seed"],"door_attempt":v1["door_attempt"],
                  "source_dxf_sha256":layout["source_dxf_sha256"],"v1_digest":digest(v1),
                  "origin_layout_hash":layout["layout_hash"],"kind":"migrated_v1"},
        "macro":{"initial_draw":info,"envelope":deepcopy(layout["floor"]["coordinates"][0]),
                 "wing_offsets_m":{"west_length":0.,"west_depth":0.,"east_length":0.,"east_depth":0.},
                 "profile_edits":[]},
        "meso":{"partitions":serialize(cells),"regions":{name:macro_region(name) for name in cells},
                "mother_cells":parentage,"corner_pockets":sorted(b for a,b in pairs(cells)
                                                                if b in cells and corner_l(cells[a],cells[b]))},
        "micro":{"portals":[{k:deepcopy(p[k]) for k in PORTAL_FIELDS} for p in layout["portals"]],
                 "tactics":pack_tactics(layout),"closed_pair_intents":deepcopy(v1["closed_pairs"]),
                 "opening_shift_intents":deepcopy(v1["opening_shifts"])},
    }
    if known_packet is not None and known_packet["layout"]["layout_hash"] != layout["layout_hash"]:
        raise ValueError("legacy_layout_identity_changed")
    result["legacy_receipt"] = {"genome":deepcopy(v1), "material_hash":digest(material(result)),
                                "package_hash":packet["package_hash"]}
    return result,packet


def initialize(seed):
    genome,packet = migrate(initial(seed))
    genome["origin"]["kind"] = "initialized_from_seed"
    genome["legacy_receipt"]["material_hash"] = digest(material(genome))
    return genome,packet


def realize(genome):
    if genome["schema"] != SCHEMA:
        raise ValueError("unknown_multiscale_genome_version")
    receipt = genome.get("legacy_receipt")
    if receipt:
        if receipt["material_hash"] != digest(material(genome)):
            raise ValueError("edited_v2_cannot_use_legacy_receipt")
        packet = realize_v1(receipt["genome"])
        if packet["package_hash"] != receipt["package_hash"]:
            raise ValueError("legacy_receipt_package_changed")
        return packet
    origin = genome["origin"]
    meso = genome["meso"]
    cells = polygons(meso["partitions"])
    if (len(cells) != len(meso["partitions"]) or meso["regions"] != {k:macro_region(k) for k in cells}
            or set(meso["mother_cells"]) != set(cells)
            or any(parent not in cells for parent in meso["mother_cells"].values())):
        raise ValueError("invalid_meso_identity")
    for a,b in pairs(cells):
        if b not in cells:
            continue
        if not unequal_pair(a,cells[a],b,cells[b]):
            raise ValueError("v2_sibling_clearance_or_ratio:"+a)
        if b in meso.get("corner_pockets", ()) and not corner_l(cells[a],cells[b]):
            raise ValueError("v2_invalid_corner_L:"+a)
    shell = Polygon(genome["macro"]["envelope"])
    micro = genome["micro"]
    tactics = micro["tactics"] | {"changed_rooms":genome["rebuild"]["affected_rooms"]}
    layout = attempt(origin["seed"],origin["door_attempt"],partition=meso["partitions"],
                     explicit_shell=shell,explicit_portals=micro["portals"],tactics=tactics)
    if layout["source_dxf_sha256"] != origin["source_dxf_sha256"] or len(layout["supplies"]) != 6:
        raise ValueError("source_or_supply_contract_changed")
    layout["repair_reasons"] = []
    del layout["layout_hash"]
    layout["layout_hash"] = digest(layout)
    packet = package(layout,read(ROOT/"configs/full_pcg_v2.json"))
    certify_navigation(layout,packet)
    return packet
