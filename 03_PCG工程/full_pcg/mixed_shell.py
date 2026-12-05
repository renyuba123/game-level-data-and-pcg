"""Run old local edits on the current explicit V2 shell without rerolling it."""

from copy import deepcopy
from itertools import islice
from math import dist
from random import Random

from . import shell_genome as legacy
from .common import digest
from .multiscale_operators import EPSILON, mutate_geometry, region_portals, shell_and_cells, tactical_delta
from .shell_genome_v2 import macro_region, pack_tactics, realize
from .shell_openings import spans


LOCAL = ("merge","split","move_partition","shift_opening","seal_connection","restore_connection")


def pair(p):
    return tuple(sorted((p["a"],p["b"])))


def projection(genome):
    return {"partitions":genome["meso"]["partitions"],
            "closed_pairs":genome["micro"]["closed_pair_intents"],
            "opening_shifts":genome["micro"]["opening_shift_intents"]}


def restored_portal(cells,key,used):
    """A legacy seal without a door receipt needs a new normal opening on its wall."""
    runs = spans(cells).get(key,())
    line = max(runs,key=lambda segment:segment.length,default=None)
    if line is None or line.length < 1.85:
        raise ValueError("restore_without_usable_wall")
    start,end = line.coords
    identity = next(f"restore_{i}" for i in range(len(used)+1) if f"restore_{i}" not in used)
    return {"id":identity,"kind":"normal","a":key[0],"b":key[1],"width":1.48,
            "center":list(line.interpolate(.5,normalized=True).coords[0]),
            "tangent":[(b-a)/line.length for a,b in zip(start,end)]}


def remap_merge(portals, host, removed):
    return [{k:(host if k in ("a","b") and v==removed else v) for k,v in p.items()}
            for p in portals if pair(p)!=tuple(sorted((host,removed)))]


def apply_local(parent, base, action, rng):
    kind,a,b = action
    old = projection(parent)
    proposed = legacy.apply_edit(old,action,rng)
    child = deepcopy(parent)
    child.pop("legacy_receipt",None)
    before = base["layout"]
    meso,micro = child["meso"],child["micro"]
    tactics = pack_tactics(before)
    cells = legacy.polygons(proposed["partitions"])
    portals = micro["portals"]
    key = tuple(sorted((a,b)))
    changed_rooms = sorted((a,b)) if kind in LOCAL[:3] else []
    closed = {tuple(p) for p in proposed["closed_pairs"]}
    shifts = {tuple(p):v for p,v in proposed["opening_shifts"]}
    sealed = micro.get("sealed_portals",[])
    intent_pairs = [set(p) for p in old["closed_pairs"]]
    intent_pairs.extend(set(p) for p,_ in old["opening_shifts"])
    if kind == "merge":
        if any(b in links and links!={a,b} for links in intent_pairs):
            raise ValueError("merge_would_overwrite_prior_external_opening_edit")
        portals = remap_merge(portals,a,b)
        sealed = [p for p in sealed if pair(p)!=key]
        for block in tactics["obstacles"]:
            if block["room"]==b:
                raise ValueError("merge_would_remove_inherited_block_room")
        meso["mother_cells"].pop(b)
        for k,v in meso["mother_cells"].items():
            if v==b:
                meso["mother_cells"][k] = a
        meso["corner_pockets"] = [k for k in meso["corner_pockets"] if k!=b]
    elif kind in ("split","move_partition"):
        portals = region_portals(portals,cells,(a,b),intent_pairs)
        meso["mother_cells"][b] = a
        meso["corner_pockets"] = sorted(set(meso["corner_pockets"]) | {b})
    elif kind == "seal_connection":
        sealed = [*sealed, *(p for p in portals if pair(p)==key)]
        portals = [p for p in portals if pair(p)!=key]
    elif kind == "restore_connection":
        original = [p for p in sealed if pair(p)==key]
        used = {p["id"] for p in (*portals,*sealed)}
        portals = [*portals, *(original or [restored_portal(cells,key,used)])]
        sealed = [p for p in sealed if pair(p)!=key]
    elif kind == "shift_opening":
        matches = [p for p in portals if pair(p)==key]
        if len(matches)!=1:
            raise ValueError("local_shift_requires_single_opening")
        prior = {tuple(p):v for p,v in old["opening_shifts"]}.get(key,0)
        delta = shifts.get(key,0)-prior
        if abs(delta)<EPSILON:
            raise ValueError("local_shift_at_limit")
        gate = matches[0]
        gate["center"] = [x+delta*v for x,v in zip(gate["center"],gate["tangent"])]
    else:
        raise ValueError("unknown_local_operation:"+kind)
    for member in ("through","break","window"):
        if not any(p["kind"]==member for p in portals):
            raise ValueError("local_edit_removes_last_"+member)
    meso["partitions"] = proposed["partitions"]
    meso["regions"] = {k:macro_region(k) for k in cells}
    micro.update(portals=portals, tactics=tactics, sealed_portals=sealed,
                 opening_shift_intents=[[list(p),v] for p,v in sorted(shifts.items()) if v],
                 closed_pair_intents=[list(p) for p in sorted(closed)])
    child["rebuild"] = {"affected_rooms":changed_rooms}
    packet = realize(child)
    if packet["layout"]["layout_hash"] == before["layout_hash"]:
        raise ValueError("local_layout_unchanged")
    after = packet["layout"]
    previous = {p["id"]:p for p in before["portals"]}
    actual = {p["id"]:p for p in after["portals"]}
    edited = [k for k in sorted(previous.keys() & actual.keys())
              if pair(previous[k])!=pair(actual[k]) or dist(previous[k]["center"],actual[k]["center"])>EPSILON]
    return child,packet,{"operation":list(action),"affected_rooms":changed_rooms,
                          "moved_or_remapped_portals":edited,"removed_portals":sorted(previous.keys()-actual.keys()),
                          "added_portals":sorted(actual.keys()-previous.keys()),
                          "tactical_relocations":tactical_delta(before,after)}


def propose_local(parent,base,operator,key,limit):
    rng = Random(key)
    operations = [op for op in legacy.proposals(projection(parent),base["layout"])
                  if operator=="local" or op[0]==operator]
    rng.shuffle(operations)
    failures = []
    for action in islice(operations,limit):
        try:
            child,packet,report = apply_local(parent,base,action,rng)
            return child,packet,report | {"attempts":len(failures)+1,"failures":failures}
        except ValueError as exc:
            failures.append({"operation":list(action),"issue":str(exc)})
    return None,None,{"attempts":len(failures),"failures":failures,
                      "issue":"all_local_attempts_failed" if failures else "no_applicable_local_edit"}


def update_sealed(parent,child,report):
    template = parent["micro"].get("sealed_portals",[])
    params = report["parameter_edit"]
    if not template or params.get("axis")!="length":
        return
    cut = params["anchor_x"]
    is_west = params["wing"]=="west"
    for gate in child["micro"]["sealed_portals"]:
        x,y = gate["center"]
        if (x<cut if is_west else x>cut):
            gate["center"] = [cut+(x-cut)*params["factor"],y]


def propose(parent,base,operator,key,limit=8):
    """The mixed path accepts on the exact current V2 package."""
    if not 1<=limit<=8:
        raise ValueError("invalid_repair_budget")
    if operator in (*LOCAL,"local"):
        child,packet,report = propose_local(parent,base,operator,key,limit)
    else:
        child,packet,report = mutate_geometry(parent,base,operator,key,limit)
        if child:
            update_sealed(parent,child,report)
    return child,packet,report | {"operator":operator,"random_key":key,"parent_genome":digest(parent),
                                   "child_genome":digest(child) if child else None}
