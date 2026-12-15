"""Regional changes to an explicit V2 shell. The other side of the neck is inherited."""
from copy import deepcopy
from functools import lru_cache
from math import dist
from random import Random

from shapely import set_precision
from shapely.affinity import affine_transform, scale
from shapely.geometry import Polygon, box
from shapely.ops import polylabel, unary_union
from math import ceil
import networkx as nx
from .shell_openings import inherited_openings

from .common import ROOT, digest, read
from .mixed_shell import propose as small_edit
from .multiscale_audit import static_package
from .multiscale_operators import shell_and_cells
from .multiscale_verify import east_clearance_loop
from .shell_genome import graph, serialize
from .shell_genome_v2 import PORTAL_FIELDS, initialize, macro_region, pack_tactics, pairs, realize
from .shell_layout import corner_l, corner_room, divide, seeded_openings, portal_graph

OPS = ("wing_reorientation", "macro_resampling", "wing_regeneration")
GRID = .000001


def immigrant(seed):
    genome, packet = initialize(seed)
    return genome, packet, {"origin":"random_immigrant","parent_id":None,"seed":seed}


def region_mask(pivot, wing):
    pivot = round(pivot,6)
    return box(-100,-100,pivot,100) if wing == "west" else box(pivot,-100,100,100)


def piece(poly, mask):
    return set_precision(poly.intersection(mask).buffer(0), GRID)


def splice(cells, selected, mask):
    result = {}
    for name in dict.fromkeys([*cells, *selected]):
        kept = cells[name].difference(mask).buffer(0) if name in cells else Polygon()
        inside = selected.get(name, Polygon())
        if inside.is_empty and name in cells and cells[name].intersection(mask).area < GRID:
            result[name] = cells[name]
            continue
        merged = set_precision(kept,GRID).union(set_precision(inside,GRID)).buffer(0)
        if not merged.is_empty:
            if merged.geom_type != "Polygon" or merged.interiors:
                raise ValueError("disconnected_room:"+name)
            result[name] = merged
    return result


@lru_cache(maxsize=1)
def source():
    return read(ROOT/"data/shell_source_v2.json")


def resampled_wing(cells, initial, wing, rng):
    # Only this regional sample's half, aligned by the two neck endpoints, is inherited.
    # Explicit parent rooms on the opposite side never come from the sample.
    sample_key = rng.randrange(2**31)
    trace = {}
    _, donor, _ = divide(sample_key,source(),trace=trace)
    pivot, mid = initial["pivot_x"], initial["pivot_y"]
    donor_mask = region_mask(trace["pivot_x"],wing)
    ratio = initial["depth_scale"]/trace["depth_scale"]
    transform = [1,0,0,ratio,pivot-trace["pivot_x"],mid-ratio*trace["pivot_y"]]
    selected = {n:set_precision(affine_transform(piece(p,donor_mask), transform),GRID)
                for n,p in donor.items()}
    return splice(cells,selected,region_mask(pivot,wing)), {"sample_key":sample_key,"sample_draw":trace,
                        "neck_transform":transform}


def regenerate_east(cells,rng):
    # The folded bay and terminal share the wing. Move the principal return-wall
    # corner and independently repartition the terminal wherever its dimensions allow.
    after = {k:v for k,v in cells.items() if macro_region(k)!="east"}
    for host, pocket, mandatory in (("east_high","east_low",True),("east_end","east_end_side",False)):
        members = [k for k in cells if k in (host,pocket,host+"_side")]
        mother = unary_union([cells[k] for k in members])
        split = corner_room(mother,host,pocket,rng) if mandatory or pocket not in cells else None
        if split:
            after[host],after[pocket] = split
        elif mandatory:
            raise ValueError("east_return_cannot_fit_L")
        else:
            after[host] = mother
    return after


def regenerate_west(cells,rng):
    # Redraw the primary divider between the core and its return before carving a
    # rectangular south bay and a new L-pocket. North bay can split independently.
    after = {k:v for k,v in cells.items() if macro_region(k)!="west"}
    belt = unary_union([v for k,v in cells.items() if k.startswith("left")])
    x0,y0,x1,y1 = belt.bounds
    upper = cells["north"].centroid.y > belt.centroid.y
    prior_bay = cells["left_inner"].union(cells.get("left_low",Polygon()))
    old_cut = prior_bay.bounds[3 if upper else 1]
    split_y = old_cut+rng.choice((-1,1))*rng.uniform(.25,.85)
    if not y0+2.8<split_y<y1-2.5:
        split_y = (y0+rng.uniform(3.75,5.15)) if upper else (y1-rng.uniform(3.75,5.15))
    mask = box(x0-1,y0-1,x1+1,split_y) if upper else box(x0-1,split_y,x1+1,y1+1)
    bay = belt.intersection(mask)
    core = belt.difference(mask)
    split = corner_room(bay,"left_inner","left_low",rng)
    if not split or not corner_l(*split):
        raise ValueError("west_return_cannot_fit_L")
    after.update(left_core=core,left_inner=split[0],left_low=split[1])
    top = unary_union([v for k,v in cells.items() if k.startswith("north")])
    extra = corner_room(top,"north","north_side",rng) if "north_side" not in cells else None
    after["north"] = extra[0] if extra else top
    if extra:
        after["north_side"] = extra[1]
    return after


def difference_ids(before,after):
    return sorted(n for n in before.keys() | after.keys()
                  if n not in before or n not in after or before[n].symmetric_difference(after[n]).area>1e-5)


def regional(parent,base,op,wing,rng,affine_sample=False):
    shell,cells = shell_and_cells(parent)
    initial = parent["macro"]["initial_draw"]
    pivot,mid = initial["pivot_x"],initial["pivot_y"]
    mask = region_mask(pivot,wing)
    child = deepcopy(parent)
    child.pop("legacy_receipt",None)
    micro = child["micro"]
    tactics = pack_tactics(base["layout"])
    params = {"wing":wing}
    def inside(x):
        return x < pivot if wing=="west" else x > pivot
    mapped = op=="wing_reorientation" or affine_sample
    if mapped:
        xf,yf = 1.,-1.
        if affine_sample:
            sample_key = rng.randrange(2**31)
            trace = {}
            donor,_,_ = divide(sample_key,source(),trace=trace)
            side = 0 if wing=="west" else 2
            xf = abs((donor.bounds[side]-trace["pivot_x"])/(shell.bounds[side]-pivot))
            yf = -1. if trace[wing+"_flip"] else 1.
            params.update(sample_key=sample_key,sample_draw=trace,method="inherit_partition_fit_sampled_span",
                          length_factor=xf,reflected=yf<0)
        selected = {k:scale(piece(p,mask),xfact=xf,yfact=yf,origin=(pivot,mid)) for k,p in cells.items()}
        after = splice(cells,selected,mask)
        for door in [*micro["portals"], *micro.get("sealed_portals",[])]:
            if inside(door["center"][0]):
                x,y = door["center"]
                door["center"] = [pivot+xf*(x-pivot),mid+yf*(y-mid)]
                dx,dy = door["tangent"]
                length = dist((0,0),(xf*dx,yf*dy))
                door["tangent"] = [xf*dx/length,yf*dy/length]
        for obj in [*tactics["supplies"], *tactics["obstacles"], tactics["spawn"], tactics["boss"]]:
            if inside(obj["position"][0]):
                x,y = obj["position"]
                obj["position"] = [pivot+xf*(x-pivot),mid+yf*(y-mid)]
                if "offset_m" in obj:
                    obj["offset_m"] = [xf*obj["offset_m"][0],yf*obj["offset_m"][1]]
        params["neck_y"] = mid
    elif op=="macro_resampling":
        after,sample = resampled_wing(cells,initial,wing,rng)
        params.update(sample)
    else:
        after = regenerate_east(cells,rng) if wing=="east" else regenerate_west(cells,rng)
    outer = unary_union(list(after.values()))
    if outer.geom_type!="Polygon" or outer.interiors or not outer.is_valid:
        raise ValueError("invalid_regional_envelope")
    changed = difference_ids(cells,after)
    if not changed:
        raise ValueError("unchanged_rooms")
    if op=="wing_regeneration":
        if shell.symmetric_difference(outer).area>1e-5:
            raise ValueError("internal_edit_changed_shell")
        if not ((wing=="east" and any(k.startswith("east_end") for k in changed)
                 and "east_high" in changed) or (wing=="west" and "left_core" in changed and "left_inner" in changed)):
            raise ValueError("only_one_mother_changed")
    old_doors = micro["portals"]
    discarded_intents = {}
    if not mapped:
        def touched(p):
            return any(macro_region(k)==wing for k in (p["a"],p["b"])) or (
                all(macro_region(k)=="hall" for k in (p["a"],p["b"])) and inside(p["center"][0])
                and op=="macro_resampling")
        kept = [p for p in old_doors if not touched(p)]
        _, proposed, _ = seeded_openings(parent["origin"]["seed"],after,outer,rng,(),{})
        new = [{k:p[k] for k in PORTAL_FIELDS} for p in proposed if touched(p)]
        prefix = "regional_"+digest(params | {"token":rng.getrandbits(48)})[:10]+"_"
        for p in new:
            p["id"] = prefix+p["id"]
        micro["portals"] = kept+new
        for key in ("sealed_portals","closed_pair_intents","opening_shift_intents"):
            values = micro.get(key,[])
            def reset(item):
                if key=="sealed_portals":
                    return touched(item)
                pair = item[0] if key=="opening_shift_intents" else item
                return any(macro_region(k)==wing or k not in after for k in pair)
            discarded_intents[key] = [v for v in values if reset(v)]
            micro[key] = [v for v in values if not reset(v)]
    if not mapped:
        # Recover a lost door type only on newly generated, physically present gates.
        gates = micro["portals"]
        for kind in ("window","break","through"):
            if any(p["kind"]==kind for p in gates):
                continue
            for gate in new:
                if gate["kind"]!="normal":
                    continue
                gate["kind"] = kind
                network = portal_graph(after,gates,{"window","break"})
                eastern = portal_graph(after,gates,{"break"}).subgraph(k for k in after if k.startswith("east") or k=="hall")
                if nx.is_connected(network) and nx.cycle_basis(eastern):
                    break
                gate["kind"] = "normal"
        # A rebuilt region may lose its former large block room. Reassign only inside
        # the selected wing, following the existing top-quartile and clearance rules.
        walls,_,_ = inherited_openings(after,outer,gates)
        solids = unary_union(walls).buffer(.09,cap_style="flat",join_style="mitre").intersection(outer)
        ranked = sorted(after,key=lambda n:-after[n].difference(solids).area)[:ceil(len(after)/4)]
        for block in tactics["obstacles"]:
            if macro_region(block["room"])!=wing:
                continue
            needed = block["radius"]+.09+2*(read(ROOT/"configs/full_pcg_v2.json")["player_radius"]+.04)
            occupied = {b["room"] for b in tactics["obstacles"] if b is not block}
            eligible = {n:polylabel(after[n],tolerance=.025) for n in ranked if macro_region(n)==wing and n not in occupied}
            eligible = {n:p for n,p in eligible.items() if p.distance(after[n].boundary)>needed}
            if block["room"] not in eligible and eligible:
                block["room"] = next(iter(eligible))
                block["position"] = list(eligible[block["room"]].coords[0])
                block["offset_m"] = [0.,0.]
    if not {"normal","through","window","break"} <= {p["kind"] for p in micro["portals"]}:
        raise ValueError("lost_special_portal_type")
    mesh = child["meso"]
    mesh.update(partitions=serialize(after),regions={k:macro_region(k) for k in after},
                mother_cells={k:next((a for a,b in pairs(after) if b==k and a in after),k) for k in after},
                corner_pockets=sorted(b for a,b in pairs(after) if a in after and b in after and corner_l(after[a],after[b])))
    # Keep the exact envelope representation for internal edits and subsequent local edits.
    if op!="wing_regeneration":
        child["macro"]["envelope"] = list(outer.exterior.coords)
    child["macro"].setdefault("regional_history",[]).append({"operator":op,**params})
    micro["tactics"] = tactics
    child["rebuild"] = {"affected_rooms":changed}
    packet = realize(child)
    layout = packet["layout"]
    opposite = "east" if wing=="west" else "west"
    if any(macro_region(k)==opposite for k in changed):
        raise ValueError("opposite_wing_changed")
    prior = base["layout"]
    previous_edges,current_edges = ({tuple(sorted(e)) for e in graph(l).edges} for l in (prior,layout))
    def change(left,right):
        return {"kept":sorted(left & right),"removed":sorted(left-right),"added":sorted(right-left)}
    moved = []
    for field in ("spawn","boss","supplies","obstacles"):
        a,b = prior[field],layout[field]
        for left,right in zip(a if isinstance(a,list) else [a],b if isinstance(b,list) else [b],strict=True):
            if dist(left["position"],right["position"])>1e-5 or left.get("room_id")!=right.get("room_id"):
                moved.append({"id":left.get("id",field),"from":left["position"],"to":right["position"],
                              "reason":"wing_transform" if mapped else "regional_clearance"})
                if macro_region(left.get("room",left.get("room_id")))==opposite:
                    raise ValueError("opposite_tactic_changed")
    return child,packet,{"parameters":params,"scope":wing,"changed_rooms":changed,"inherited_rooms":sorted(cells.keys()-set(changed)),
                         "room_ids":change(cells.keys(),after.keys()),"edges":change(previous_edges,current_edges),
                         "door_ids":change({p["id"] for p in prior["portals"]},{p["id"] for p in layout["portals"]}),
                         "tactics":moved,"reset_intents":discarded_intents}


def propose(parent,base,op,key,limit,threshold,aligned_threshold,metrics):
    if not 1<=limit<=8:
        raise ValueError("invalid_attempt_limit")
    if op=="local":
        return small_edit(parent,base,op,key,limit)
    if op not in OPS:
        raise ValueError("unknown_coarse_operator")
    rng = Random(key)
    first = rng.choice(["west","east"])
    failures = []
    for i in range(limit if op!="wing_reorientation" else min(limit,2)):
        wing = first if i%2==0 else ("east" if first=="west" else "west")
        try:
            child,packet,info = regional(parent,base,op,wing,rng,op=="macro_resampling" and i%4>=2)
            observed = metrics(base["layout"],packet["layout"])
            if op!=OPS[2] and (not observed["rigid_shape_changed"] or (
                 observed["xor_fraction"]<threshold and observed["aligned_xor"]<aligned_threshold)):
                raise ValueError("below_preregistered_large_amplitude")
            static_package(packet)
            if not east_clearance_loop(packet["layout"]):
                raise ValueError("no_real_east_loop")
        except ValueError as exc:
            failures.append({"wing":wing,"attempt":i+1,"issue":str(exc)})
            continue
        return child,packet,info | {"attempts":i+1,"failures":failures,"parent_genome":digest(parent),
                                    "child_genome":digest(child),"metrics":observed}
    return None,None,{"attempts":len(failures),"failures":failures,"issue":"attempts_exhausted"}
