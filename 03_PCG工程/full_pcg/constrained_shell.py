"""Constraint-driven variants of the three 7.2b operators. Geometry only."""
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from math import ceil, dist
from random import Random

import networkx as nx
from shapely.affinity import scale
from shapely.ops import unary_union,polylabel

from .coarse_audit import measure
from .coarse_shell import (OPS,difference_ids,piece,region_mask,regional,resampled_wing,
                           shell_and_cells,source,splice)
from .common import ROOT,digest,read
from .constrained_regions import partition,region_programs
from .mixed_shell import propose as local
from .multiscale_audit import layout_signature,static_package
from .multiscale_verify import east_clearance_loop
from .room_limits import measure as clear_size
from .shell_genome import serialize
from .shell_genome_v2 import PORTAL_FIELDS,macro_region,pack_tactics,pairs,realize
from .shell_layout import corner_l,divide,portal_graph,seeded_openings,shell_reference,unequal_pair
from .shell_openings import inherited_openings

WINGS = ("west","east")


@lru_cache(maxsize=1)
def reference_area():
    return shell_reference(source()).area


def wing_limits(shell,layout,pivot,wing):
    mask = region_mask(pivot,wing)
    wing_area = shell.intersection(mask).area
    fixed = shell.area-wing_area
    gross = reference_area()
    net = layout["metrics"]["reference_net_area"]
    # For mapped partitions the existing wall/block footprint gives an estimate;
    # changed partitions must also satisfy their exact post-assembly net area.
    deduction = shell.area-layout["metrics"]["net_area"]
    limits = [max(.75*gross-fixed,.75*net+deduction-fixed),
              min(1.25*gross-fixed,1.25*net+deduction-fixed)]
    return {"fixed_m2":fixed,"wing_m2":wing_area,"gross_interval":[.75*gross-fixed,1.25*gross-fixed],
            "estimated_net_compatible_m2":limits,"factor":[max(.75,limits[0]/wing_area),min(1.25,limits[1]/wing_area)]}


def signature(layout):
    return layout_signature(layout,.02)


def applicability(parent,layout,op,used_directions):
    shell,cells = shell_and_cells(parent)
    if op==OPS[0]:
        return {w:{} for w in WINGS if w not in used_directions}
    if op==OPS[1]:
        pivot = parent["macro"]["initial_draw"]["pivot_x"]
        bounds = {w:wing_limits(shell,layout,pivot,w) for w in WINGS}
        return {w:v for w,v in bounds.items() if v["factor"][1]>v["factor"][0] and
                max(abs(f-1) for f in v["factor"])*abs(shell.bounds[0 if w=="west" else 2]-pivot)>.25}
    menu = region_programs(tuple(cells.items()))
    result = {}
    if menu["west"]:
        result["west"] = {"divider_depths":sorted({v[3] for v in menu["west"]})}
    if menu["east"] and menu["east_pockets"]:
        result["east"] = {"terminal_modes":dict(Counter(v[0] for v in menu["east"])),
                          "corner_intervals":len(menu["east_pockets"])}
    return result


def mapped_cells(shell,cells,initial,wing,rng,bounds):
    pivot,mid = initial["pivot_x"],initial["pivot_y"]
    donor_key = rng.randrange(2**31)
    trace = {}
    donor,_,_ = divide(donor_key,source(),trace=trace)
    index = 0 if wing=="west" else 2
    span = abs(shell.bounds[index]-pivot)
    raw = abs(donor.bounds[index]-trace["pivot_x"])/span
    lo,hi = bounds["factor"]
    # Draw inside the feasible interval in the donor's stretch/contract direction.
    # Leave some clearance from a limiting net-area boundary.
    gap = .25/span
    intervals = [(lo+.08*(1-lo),1-gap),(1+gap,hi-.08*(hi-1))]
    choices = [(a,b) for a,b in intervals if lo<=a<b<=hi]
    if not choices:
        raise ValueError("empty_feasible_span")
    lower,upper = min(choices,key=lambda ab:max(ab[0]-raw,raw-ab[1],0))
    factor = rng.uniform(lower,upper)
    mask = region_mask(pivot,wing)
    after = splice(cells,{k:scale(piece(v,mask),xfact=factor,yfact=-1,origin=(pivot,mid))
                         for k,v in cells.items()},mask)
    def point(pos):
        x,y = pos
        inside = x<pivot if wing=="west" else x>pivot
        return [pivot+factor*(x-pivot),2*mid-y] if inside else [x,y]
    return after,point,{"wing":wing,"method":"mapped_span","factor":factor,"donor_key":donor_key,
                         "raw_target_factor":raw,"sample_interval":[lower,upper]}


def checked_doors(genome,cells,outer,wing,rng,changed,point,params):
    micro = genome["micro"]
    pivot = genome["macro"]["initial_draw"]["pivot_x"]
    def touched(p):
        in_half = p["center"][0]<pivot if wing=="west" else p["center"][0]>pivot
        return any(macro_region(k)==wing for k in (p["a"],p["b"])) or (
            params["method"]=="graft" and in_half and (p["a"] in changed or p["b"] in changed))
    if point:
        factor = params["factor"]
        for p in [*micro["portals"],*micro.get("sealed_portals",[])]:
            inside = p["center"][0]<pivot if wing=="west" else p["center"][0]>pivot
            if inside:
                p["center"] = point(p["center"])
                dx,dy = p["tangent"]
                n = dist((0,0),(factor*dx,dy))
                p["tangent"] = [factor*dx/n,-dy/n]
        return
    kept = [p for p in micro["portals"] if not touched(p)]
    _,candidate,_ = seeded_openings(genome["origin"]["seed"],cells,outer,rng,(),{})
    new = [{k:p[k] for k in PORTAL_FIELDS} for p in candidate if touched(p)]
    for p in new:
        p["id"] = f"c72_{params['nonce']}_{p['id']}"
    gates = kept+new
    # Reassign only newly placed openings. Preserve the physical portal backbone and east cycle.
    def safe():
        east = portal_graph(cells,gates,{"break"}).subgraph(k for k in cells if k.startswith("east") or k=="hall")
        return nx.is_connected(portal_graph(cells,gates,{"break","window"})) and bool(nx.cycle_basis(east))
    desired = {p["id"]:p["kind"] for p in new}
    for p in new:
        p["kind"] = "normal"
    for kind in ("window","break","through"):
        order = sorted(new,key=lambda p:desired[p["id"]]!=kind)
        for p in order:
            if p["kind"]!="normal":
                continue
            if any(q["kind"]==kind for q in gates) and desired[p["id"]]!=kind:
                continue
            p["kind"] = kind
            if not safe() or any(not any(z in (q["a"],q["b"]) and q["kind"] in ("normal","through")
                                         for q in gates) for z in (p["a"],p["b"])):
                p["kind"] = "normal"
    if not safe() or {"window","break","through","normal"}!={p["kind"] for p in gates}:
        raise ValueError("portal_backbone_or_semantics")
    micro["portals"] = gates
    micro["sealed_portals"] = [p for p in micro.get("sealed_portals",[]) if not touched(p)]
    for field in ("closed_pair_intents","opening_shift_intents"):
        micro[field] = [v for v in micro[field] if not any(macro_region(n)==wing or n not in cells
                        for n in (v if field=="closed_pair_intents" else v[0]))]


def assemble(parent,base,op,wing,rng,limits,graft):
    shell,cells = shell_and_cells(parent)
    initial = parent["macro"]["initial_draw"]
    point = None
    if op==OPS[2]:
        after,params = partition(cells,wing,region_programs(tuple(cells.items())),rng)
        params["method"]="repartition"
    elif graft:
        after,draw = resampled_wing(cells,initial,wing,rng)
        params = {"wing":wing,"method":"graft",**draw}
    else:
        after,point,params = mapped_cells(shell,cells,initial,wing,rng,limits)
    outer = unary_union(list(after.values()))
    if outer.geom_type!="Polygon" or not outer.is_valid or outer.interiors:
        raise ValueError("invalid_outer_shell")
    if op==OPS[1] and not .75*reference_area()<=outer.area<=1.25*reference_area():
        raise ValueError("shell_shape_or_area")
    changed = difference_ids(cells,after)
    opposite = "west" if wing=="east" else "east"
    if not changed or any(macro_region(k)==opposite for k in changed):
        raise ValueError("inheritance_scope")
    if op==OPS[2]:
        if (outer.symmetric_difference(shell).area>1e-5 or not (
            {"left_core","left_inner"}<=set(changed) if wing=="west" else
            "east_high" in changed and any(n.startswith("east_end") for n in changed))):
            raise ValueError("whole_wing_scope")
    for name in changed:
        if name in after and macro_region(name)!="hall" and not clear_size(name,after[name]):
            raise ValueError("dxf_clearance:"+name)
    for a,b in pairs(after):
        if b in after and not unequal_pair(a,after[a],b,after[b]):
            raise ValueError("v2_sibling_clearance_or_ratio:"+a)
    g = deepcopy(parent)
    g.pop("legacy_receipt",None)
    params["nonce"] = rng.getrandbits(48)
    checked_doors(g,after,outer,wing,rng,set(changed),point,params)
    walls,_,_ = inherited_openings(after,outer,g["micro"]["portals"])
    solids = unary_union(walls).buffer(.09,cap_style="flat",join_style="mitre").intersection(outer)
    tactics = pack_tactics(base["layout"])
    if point:
        for obj in [*tactics["supplies"],*tactics["obstacles"],tactics["spawn"],tactics["boss"]]:
            old = obj["position"]
            obj["position"] = point(old)
            if "offset_m" in obj and dist(old,obj["position"])>1e-6:
                dx,dy = obj["offset_m"]
                obj["offset_m"] = [dx*params["factor"],-dy]
    ranked = sorted(after,key=lambda n:-after[n].difference(solids).area)[:ceil(len(after)/4)]
    centers = {n:polylabel(after[n],tolerance=.025) for n in ranked}
    for block in tactics["obstacles"]:
        name = block["room"]
        occupied = {b["room"] for b in tactics["obstacles"] if b is not block}
        need = block["radius"]+.09+2*(read(ROOT/"configs/full_pcg_v2.json")["player_radius"]+.04)
        eligible = [n for n,c in centers.items() if n not in occupied and c.distance(after[n].boundary)>need]
        if name not in eligible:
            options = [n for n in eligible if macro_region(n)==wing]
            if macro_region(name)!=wing or not options:
                raise ValueError("inherited_block_room_not_eligible:"+name)
            block.update(room=options[0],position=list(centers[options[0]].coords[0]),offset_m=[0,0])
    g["micro"]["tactics"] = tactics
    if op==OPS[1]:
        g["macro"]["envelope"] = list(outer.exterior.coords)
    g["macro"].setdefault("regional_history",[]).append({"operator":op,"policy":"constrained/1",**params})
    g["meso"].update(partitions=serialize(after),regions={n:macro_region(n) for n in after},
                    mother_cells={n:next((a for a,b in pairs(after) if b==n),n) for n in after},
                    corner_pockets=sorted(b for a,b in pairs(after) if b in after and corner_l(after[a],after[b])))
    g["rebuild"]={"affected_rooms":changed}
    packet = realize(g)
    # Opening or supply remapping must not silently relocate an opposite-wing object.
    for field in ("supplies","obstacles","spawn","boss"):
        before,now = base["layout"][field],packet["layout"][field]
        for a,b in zip(before if isinstance(before,list) else [before],now if isinstance(now,list) else [now],strict=True):
            room = a.get("room",a.get("room_id"))
            if macro_region(room)==opposite and (room!=b.get("room",b.get("room_id")) or dist(a["position"],b["position"])>1e-5):
                raise ValueError("opposite_tactic_moved")
    return g,packet,{"parameters":params,"changed_rooms":changed,"inherited_rooms":sorted(cells.keys()-set(changed))}


def failure_kind(reason):
    if any(word in reason for word in ("navigation","disconnected","smash_face","godot_link","east_loop","reachability")) and not reason.startswith("disconnected_room"):
        return "static_navigation"
    if reason in ("empty_feasible_span","below_preregistered_large_amplitude"):
        return "parameter_sampling"
    return "geometry_constraint"


def propose(parent,base,op,key,reg,seen,used,ancestors=()):
    rng = Random(key)
    before = base["layout"]
    options = applicability(parent,before,op,used) if op in OPS else {"local":{}}
    choices = list(options)
    rng.shuffle(choices)
    detail = {"applicability":options,"trials":[],"used_directions":[]}
    if not choices:
        return None,None,detail | {"status":"unavailable","issue":"directions_exhausted" if op==OPS[0] else "no_feasible_program"}
    for i in range(1 if op=="local" else len(choices) if op==OPS[0] else 8):
        wing = choices[i%len(choices)]
        trial = {"wing":wing,"attempt":i+1}
        try:
            if op=="local":
                g,p,info = local(parent,base,op,key,8)
                detail["local_attempts"]=info["attempts"]
                trial["local_failures"]=info["failures"]
                if not g:
                    raise ValueError(info.get("issue","no_local_proposal"))
            elif op==OPS[0]:
                detail["used_directions"].append(wing)
                g,p,info = regional(parent,base,op,wing,rng)
            else:
                # A joint-profile splice and a span mapping retain their separate checks.
                graft = op==OPS[1] and (i+int(digest(key)[:4],16))%4==0
                trial["method"] = "graft" if graft else "mapped_span" if op==OPS[1] else "repartition"
                g,p,info = assemble(parent,base,op,wing,rng,options[wing],graft)
            metrics = measure(before,p["layout"])
            if op in OPS[:2] and (not metrics["rigid_shape_changed"] or
                    metrics["xor_fraction"]<reg["xor_floor"] and metrics["aligned_xor"]<reg["aligned_floor"]):
                raise ValueError("below_preregistered_large_amplitude")
            static_package(p)
            if not east_clearance_loop(p["layout"]):
                raise ValueError("no_real_east_loop")
        except ValueError as exc:
            detail["trials"].append(trial | {"status":failure_kind(str(exc)),"issue":str(exc)})
            continue
        sig = metrics["signature_2cm"]
        if sig in ancestors:
            detail["trials"].append(trial | {"status":"ancestor_duplicate","signature":sig})
            continue
        status = "duplicate" if sig in seen else "valid"
        detail["trials"].append(trial | {"status":status})
        # A duplicate is charged to the logical slot, and cannot enter an evaluation queue.
        return g,p,detail | {"status":status,"signature":sig,"metrics":metrics,"mutation":info}
    return None,None,detail | {"status":detail["trials"][-1]["status"],"issue":"attempt_limit_or_options_exhausted"}
