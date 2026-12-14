"""Bounded single-parent edits to explicit shell, partition and opening genes."""

from copy import deepcopy
from math import dist
from random import Random

from shapely import set_precision
from shapely.affinity import scale
from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.ops import unary_union

from .common import digest
from .shell_genome import SIBLINGS, graph, polygons, serialize
from .shell_genome_v2 import macro_region, pack_tactics, realize
from .shell_layout import corner_l, corner_room, unequal_pair
from .shell_openings import fit_opening, spans


OPERATORS = ("wing_resize", "envelope_reshape", "region_repartition")
EXTRA_MOTHERS = ("north", "east_end", "left_core")
EPSILON = 1e-6


def shell_and_cells(genome):
    return Polygon(genome["macro"]["envelope"]), polygons(genome["meso"]["partitions"])


def local_cells(cells, shell, update, expected):
    changed = {}
    after = {}
    for name, cell in cells.items():
        proposal = update(cell)
        if not cell.equals(proposal):
            changed[name] = cell.symmetric_difference(proposal).area
            if changed[name] <= EPSILON:
                proposal = cell
            elif macro_region(name) != expected:
                raise ValueError("morph_changed_unrelated_region:"+name)
        after[name] = proposal
    return shell,after


def resize_length(shell,cells,wing,amount):
    west = wing == "west"
    edge = shell.bounds[0 if west else 2]
    territory = [p.bounds for name,p in cells.items() if macro_region(name) == wing]
    outer = min(p[0] for p in territory) if west else max(p[2] for p in territory)
    if abs(outer-edge)>EPSILON:
        raise ValueError("wing_lacks_selected_facade")
    cut = edge + (1 if west else -1)*2.7
    x0,y0,x1,y1 = shell.bounds
    band = box(x0-2,y0-2,cut,y1+2) if west else box(cut,y0-2,x1+2,y1+2)
    factor = 1+amount/2.7
    def update(poly):
        if poly.intersection(band).area < EPSILON:
            return poly
        part = scale(poly.intersection(band),xfact=factor,yfact=1,origin=(cut,0))
        return set_precision(unary_union([poly.difference(band),part]),EPSILON)
    def point(pos):
        x,y = pos
        return [cut+(x-cut)*factor if (x<cut if west else x>cut) else x,y]
    outer,after = local_cells(cells,update(shell),update,wing)
    return outer,after,point,{"wing":wing,"axis":"length","amount_m":amount,"anchor_x":cut,"factor":factor}


def horizontal_facades(shell,cells,wing):
    ring = list(shell.simplify(EPSILON).exterior.coords)
    for a,b in zip(ring,ring[1:]):
        if abs(a[1]-b[1]) > EPSILON or abs(a[0]-b[0]) < 2.0:
            continue
        x0,x1 = sorted((a[0],b[0]))
        y = a[1]
        midpoint = (x0+x1)/2
        sign = -1 if shell.covers(Point(midpoint,y+.01)) else 1
        probe = box(x0+EPSILON,min(y,y-sign*.03),x1-EPSILON,max(y,y-sign*.03))
        owner = next((k for k,p in cells.items() if macro_region(k)==wing and p.buffer(EPSILON).covers(probe)),None)
        if owner:
            yield owner,x0,x1,y,sign


def resize_depth(shell,cells,wing,amount,face):
    owner,x0,x1,y,sign = face
    new_y = y+amount*sign
    strip = box(x0,min(y,new_y),x1,max(y,new_y))
    if amount>0:
        if shell.intersection(strip).area>EPSILON:
            raise ValueError("depth_extension_overlaps_shell")
        outer, cell = shell.union(strip),cells[owner].union(strip)
    else:
        if not cells[owner].buffer(EPSILON).covers(strip):
            raise ValueError("depth_trim_crosses_partition")
        outer, cell = shell.difference(strip),cells[owner].difference(strip)
    return outer,cells | {owner:cell},list,{"wing":wing,"axis":"depth","amount_m":amount,
                                          "facade":[x0,x1,y],"room":owner}


def corners(shell,cells):
    ring = list(shell.simplify(EPSILON).exterior.coords)[:-1]
    for i,point in enumerate(ring):
        a,b = ring[i-1],ring[(i+1)%len(ring)]
        u,v = [(p[0]-point[0],p[1]-point[1]) for p in (a,b)]
        if (min(dist(a,point),dist(b,point)) < 1.35 or abs(u[0]*v[0]+u[1]*v[1]) > EPSILON
                or all(abs(x)>EPSILON for x in u)):
            continue
        probe = Polygon([point,*[[point[0]+x*.13,point[1]+y*.13] for x,y in (u,v)]])
        owner = next((k for k,p in cells.items() if macro_region(k)!="hall" and p.buffer(EPSILON).covers(probe)),None)
        if owner:
            yield owner,point,u,v


def bevel_corner(shell,cells,entry,size):
    owner,point,u,v = entry
    cut = Polygon([point,*[[point[0]+size*x/dist((0,0),(x,y)),point[1]+size*y/dist((0,0),(x,y))]
                           for x,y in (u,v)]])
    if not cells[owner].buffer(EPSILON).covers(cut):
        raise ValueError("bevel_intersects_partition")
    return shell.difference(cut),cells | {owner:cells[owner].difference(cut)},list,{
        "wing":macro_region(owner),"room":owner,"corner":point,"chamfer_m":size,"profile":"chamfer"}


def region_candidates(cells):
    return [(a,b) for a,b in (*((k,k+"_side") for k in EXTRA_MOTHERS),*SIBLINGS) if a in cells]


def region_portals(portals, cells, members, intents):
    runs = spans(cells)
    host,pocket = members
    updated, interior = [], []
    for portal in portals:
        pair = {portal["a"],portal["b"]}
        if pair.isdisjoint(members):
            updated.append(portal)
        elif pair == set(members):
            if pair in intents:
                raise ValueError("explicit_internal_opening_edit_protected")
            interior.append(portal)
        else:
            outside, = pair.difference(members)
            for room in (portal["a"] if portal["a"] in members else portal["b"],host,pocket):
                key = tuple(sorted((outside,room)))
                try:
                    fit_opening(portal,runs.get(key,()))
                except ValueError:
                    continue
                old, = pair.intersection(members)
                if room != old and pair in intents:
                    raise ValueError("explicit_boundary_opening_edit_protected")
                updated.append(portal | {side:room if portal[side]==old else outside for side in ("a","b")})
                break
            else:
                raise ValueError("region_boundary_opening_lost:"+portal["id"])
    shared = sorted((line for line in runs.get(tuple(sorted(members)),()) if line.length>=1.85),
                    key=lambda line:(-line.length,line.bounds))
    slots = [(line,line.length/2) for line in shared]
    if len(slots)==1 and slots[0][0].length>=3.70:
        line,_ = slots[0]
        slots = [(line,line.length*f) for f in (.25,.75)]
    if len(slots) < max(1,len(interior)):
        raise ValueError("region_has_too_few_interior_openings")
    used = {p["id"] for p in portals}
    for index,(line,at) in enumerate(slots):
        a,b = line.coords
        center = list(line.interpolate(at).coords[0])
        tangent = [(b[i]-a[i])/line.length for i in range(2)]
        if index<len(interior):
            key,kind,width = (interior[index][k] for k in ("id","kind","width"))
        else:
            key = next(f"v2_{host}_{i}" for i in range(len(used)+1) if f"v2_{host}_{i}" not in used)
            used.add(key)
            kind,width = "normal",1.48
        updated.append(dict(id=key,a=host,b=pocket,kind=kind,width=width,center=center,tangent=tangent))
    return updated


def repartition(shell,cells,members,mode,placement,rng):
    host,pocket = members
    mother = cells[host].union(cells[pocket]) if pocket in cells else cells[host]
    if mother.geom_type!="Polygon" or mother.interiors:
        raise ValueError("unsupported_mother_cell")
    if mode == "corner":
        revised = corner_room(mother,host,pocket,rng,preferred_corner=placement)
    else:
        axis, high = placement
        x0,y0,x1,y1 = mother.bounds
        lo,hi = (x0,x1) if axis=="x" else (y0,y1)
        thickness = rng.uniform(1.98,2.75)
        threshold = hi-thickness if high else lo+thickness
        if axis=="x":
            strip = box(threshold if high else x0-1,y0-1,x1+1 if high else threshold,y1+1)
        else:
            strip = box(x0-1,threshold if high else y0-1,x1+1,y1+1 if high else threshold)
        small, large = mother.intersection(strip), mother.difference(strip)
        revised = (large,small) if unequal_pair(host,large,pocket,small) else None
    if not revised:
        raise ValueError("no_legal_corner_partition")
    after = cells | dict(zip(members,revised))
    return shell,after,list,{"mother":host,"pocket":pocket,"method":mode,"placement":list(placement)}


def shift_divider(shell,cells,members,line,offset):
    a,b = members
    pa,pb = cells[a],cells[b]
    outline = pa.union(pb)
    if outline.geom_type!="Polygon" or outline.interiors:
        raise ValueError("unsupported_divider_mother")
    x0,y0,x1,y1 = outline.bounds
    start,end = line.coords
    if abs(start[0]-end[0])<=EPSILON:
        cut = start[0]+offset
        mask = box(x0-1,y0-1,cut,y1+1)
        first = pa.representative_point().x<start[0]
    elif abs(start[1]-end[1])<=EPSILON:
        cut = start[1]+offset
        mask = box(x0-1,y0-1,x1+1,cut)
        first = pa.representative_point().y<start[1]
    else:
        raise ValueError("unsupported_diagonal_divider")
    left,right = outline.intersection(mask),outline.difference(mask)
    moved = {a:left if first else right,b:right if first else left}
    # A cut may move the named shared divider, never replace a distant contour.
    if any(cells[k].symmetric_difference(v).area>line.length*abs(offset)+.05 for k,v in moved.items()):
        raise ValueError("divider_would_reassign_distant_area")
    return shell,cells | moved,list,{"mother":a,"pocket":b,"method":"shift_divider",
                                     "wall":list(line.coords),"offset_m":offset}


def options(genome,operator,rng):
    shell,cells = shell_and_cells(genome)
    if operator=="wing_resize":
        modes = [(wing,"length",None) for wing in ("west","east")]
        modes += [(wing,"depth",face) for wing in ("west","east") for face in horizontal_facades(shell,cells,wing)]
        rng.shuffle(modes)
        for wing,axis,face in modes:
            amount = rng.choice((-1,1))*rng.uniform(.28,.82)
            yield ((axis,wing,amount,face),
                   (lambda: resize_length(shell,cells,wing,amount)) if axis=="length"
                   else (lambda: resize_depth(shell,cells,wing,amount,face)))
        return
    if operator=="envelope_reshape":
        available = list(corners(shell,cells))
        rng.shuffle(available)
        for corner in available:
            size = rng.uniform(.55,1.02)
            yield (corner,size),lambda:bevel_corner(shell,cells,corner,size)
        return
    if operator=="region_repartition":
        corner_options = [(members,"corner",corner) for members in region_candidates(cells)
                          for corner in ((False,False),(False,True),(True,False),(True,True))]
        strip_options = [(members,"strip",(axis,high)) for members in region_candidates(cells)
                         if members[0] in EXTRA_MOTHERS and members[1] not in genome["meso"].get("corner_pockets",())
                         for axis in ("x","y") for high in (False,True)]
        dividers = [(pair,line) for pair,runs in spans(cells).items()
                    if len(runs)==1 and all(macro_region(k)==macro_region(pair[0])!="hall" for k in pair)
                    and pair not in {tuple(sorted(p)) for p in SIBLINGS}
                    for line in runs if line.length>2.2]
        rng.shuffle(corner_options)
        rng.shuffle(strip_options)
        rng.shuffle(dividers)
        # Offer each method early, including when a tight mother cell rejects a corner.
        menus = [iter(corner_options),iter(strip_options),iter(dividers)]
        for i in range(max(map(len,(corner_options,strip_options,dividers)))):
            for kind,menu in enumerate(menus):
                entry = next(menu,None)
                if entry is None:
                    continue
                if kind==2:
                    members,line = entry
                    offset = rng.choice((-1,1))*rng.uniform(.20,.48)
                    yield (members,"shift_divider",offset),lambda:shift_divider(shell,cells,members,line,offset)
                else:
                    members,mode,placement = entry
                    yield entry,lambda:repartition(shell,cells,members,mode,placement,rng)
        return
    raise ValueError("unknown_multiscale_operator:"+operator)


def mutate_geometry(parent,base,operator,random_key,attempt_limit=8):
    """Return one child and a provenance receipt, or retain all rejection reasons."""
    if not 1 <= attempt_limit <= 8:
        raise ValueError("invalid_repair_budget")
    from itertools import islice

    before = base["layout"]
    rng = Random(random_key)
    failures = []
    for params,operation in islice(options(parent,operator,rng),attempt_limit):
        try:
            child, packet, details = apply(parent,before,operator,operation)
        except ValueError as exc:
            failures.append({"parameters":params,"issue":str(exc)})
            continue
        return child,packet,details | {"operator":operator,"random_key":random_key,"attempts":len(failures)+1,
                                       "failures":failures,"parent_genome":digest(parent),"child_genome":digest(child)}
    return None,None,{"operator":operator,"random_key":random_key,"attempts":len(failures),"failures":failures,
                      "issue":"all_geometry_attempts_failed" if failures else "no_applicable_geometry"}


def apply(parent,before,operator,operation):
    shell,cells = shell_and_cells(parent)
    outer,after,map_point,details = operation()
    if outer.geom_type!="Polygon" or outer.interiors or not outer.is_valid:
        raise ValueError("invalid_outer_envelope")
    if any(p.geom_type!="Polygon" or p.interiors or not p.is_valid for p in after.values()):
        raise ValueError("invalid_inherited_partition")
    changed = sorted(k for k in cells.keys() | after.keys()
                     if k not in cells or k not in after or cells[k].symmetric_difference(after[k]).area>EPSILON)
    delta = shell.symmetric_difference(outer).area
    if not changed or (operator!="region_repartition" and delta<.10) or (operator=="region_repartition" and delta>EPSILON):
        raise ValueError("insufficient_or_wrong_scale_geometry_change")
    child = deepcopy(parent)
    child.pop("legacy_receipt",None)
    child["macro"]["envelope"] = [list(p) for p in outer.exterior.coords]
    meso = child["meso"]
    meso["partitions"] = serialize(after)
    meso["regions"] = {k:macro_region(k) for k in after}
    micro = child["micro"]
    tactics = pack_tactics(before)
    if operator=="region_repartition":
        host,pocket = details["mother"],details["pocket"]
        if details["method"]!="shift_divider":
            meso["mother_cells"][pocket] = host
            if details["method"]=="corner":
                meso["corner_pockets"] = sorted(set(meso.get("corner_pockets",())) | {pocket})
        intents = [set(pair) for pair in micro["closed_pair_intents"]]
        intents.extend(set(pair) for pair,_ in micro["opening_shift_intents"])
        micro["portals"] = region_portals(micro["portals"],after,(host,pocket),intents)
    else:
        if operator=="wing_resize":
            name = "_".join([details["wing"],details["axis"]])
            child["macro"]["wing_offsets_m"][name] += details["amount_m"]
        else:
            child["macro"]["profile_edits"].append(details)
        micro["portals"] = [p | {"center":map_point(p["center"])} for p in micro["portals"]]
        for k in ("obstacles","supplies"):
            tactics[k] = [item | {"position":map_point(item["position"])} for item in tactics[k]]
    micro["tactics"] = tactics
    child["rebuild"] = {"affected_rooms":changed}
    result = realize(child)
    layout = result["layout"]
    previous, actual = (row["portals"] for row in (before,layout))
    old_edges,new_edges = ({tuple(sorted(pair)) for pair in graph(row).edges} for row in (before,layout))
    if operator!="region_repartition" and old_edges!=new_edges:
        raise ValueError("macro_changed_adjacency")
    old_doors, new_doors = (dict((p["id"],p) for p in rows) for rows in (previous,actual))
    unchanged = sorted(cells.keys()-set(changed))
    for key in old_doors.keys() & new_doors.keys():
        a,b = old_doors[key],new_doors[key]
        if a["kind"]!=b["kind"] or (set(unchanged)>={a["a"],a["b"]} and
           (dist(a["center"],b["center"])>EPSILON or {a["a"],a["b"]}!={b["a"],b["b"]})):
            raise ValueError("inherited_opening_changed_outside_region:"+key)
    if not old_doors.keys() <= new_doors.keys():
        raise ValueError("parent_opening_lost")
    return child,result,{"parameter_edit":details,"affected_rooms":changed,"unchanged_rooms":unchanged,
                         "inherited_portals":sorted(old_doors.keys() & new_doors.keys()),
                         "new_portals":sorted(new_doors.keys()-old_doors.keys()),
                         "adjacency_added":sorted(new_edges-old_edges),"adjacency_removed":sorted(old_edges-new_edges),
                         "tactical_relocations":tactical_delta(before,layout),
                         "shell_symmetric_difference_m2":delta,"shell_iou":shell.intersection(outer).area/shell.union(outer).area}


def tactical_delta(before,after):
    original = {r["id"]:r for k in ("obstacles","supplies") for r in before[k]}
    result = []
    for k in ("obstacles","supplies"):
        for row in after[k]:
            previous = original[row["id"]]
            if (dist(row["position"],previous["position"])>EPSILON
                    or row.get("room",row.get("room_id"))!=previous.get("room",previous.get("room_id"))):
                result.append({"id":row["id"],"before":previous["position"],"after":row["position"],
                               "room_before":previous.get("room",previous.get("room_id")),
                               "room_after":row.get("room",row.get("room_id"))})
    return result
