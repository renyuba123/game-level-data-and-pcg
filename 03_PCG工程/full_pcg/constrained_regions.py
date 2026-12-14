"""Feasible west divider bands and two-bay east programs on the actual wing boundary."""
from functools import lru_cache
from itertools import product

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from .room_limits import EAST_LOW, HALF_WALL, measure
from .shell_layout import corner_l, unequal_pair
from .shell_genome_v2 import macro_region

LONG, SHORT = [x+2*HALF_WALL for x in EAST_LOW]
EPS = 1e-5


def pocket_options(parent, host, child):
    """Reserve the required rectangle and both full-width return arms before carving."""
    x,y,X,Y = parent.bounds
    if parent.envelope.symmetric_difference(parent).area>EPS:
        return []
    options = []
    for w,h in ((LONG,SHORT),(SHORT,LONG)):
        # Leave wall/polygon rounding margin on both the pocket and its return.
        max_w = min(w+.14,X-x-SHORT-.025)
        max_h = min(h+.14,Y-y-SHORT-.025)
        if min(max_w-w,max_h-h)<.025:
            continue
        for right,top in product((False,True),repeat=2):
            if host=="east_high" and not (right or top):
                continue
            params = (w+.025,max_w,h+.025,max_h,right,top)
            # Use the largest pocket as the conservative area ratio witness.
            large,small = carve(parent,max_w,max_h,right,top)
            if corner_l(large,small) and unequal_pair(host,large,child,small):
                options.append(params)
    return options


def carve(poly,w,h,right,top):
    x,y,X,Y = poly.bounds
    a,b = X-w if right else x,Y-h if top else y
    small = poly.intersection(box(a,b,a+w,b+h))
    return poly.difference(small),small


def draw_pocket(parent, options,rng):
    lo,hi,bottom,top,right,upper = rng.choice(options)
    return carve(parent,rng.uniform(lo,hi),rng.uniform(bottom,top),right,upper)


def west_bay(belt,bounds,tip,sign,depth):
    a,A = bounds
    y = tip+sign*depth
    bay = belt.intersection(box(a,min(tip,y),A,max(tip,y)))
    return bay,belt.difference(bay)


def terminal_options(terminal,cells):
    if "east_end_side" in cells:
        return [("merge",None)]
    menu = [("corner",p) for p in pocket_options(terminal,"east_end","east_end_side")]
    x,y,X,Y = terminal.bounds
    for axis,high in product((0,1),(False,True)):
        for thickness in (SHORT+.04,SHORT+.12):
            cut = ((X,Y)[axis]-thickness) if high else ((x,y)[axis]+thickness)
            mask = (box(cut,y-1,X+1,Y+1) if high else box(x-1,y-1,cut,Y+1)) if axis==0 else (
                    box(x-1,cut,X+1,Y+1) if high else box(x-1,y-1,X+1,cut))
            small = terminal.intersection(mask)
            host = terminal.difference(mask)
            if unequal_pair("east_end",host,"east_end_side",small):
                menu.append(("strip",(host,small)))
    return menu


@lru_cache(maxsize=64)
def region_programs(parts):
    cells = dict(parts)
    belt = unary_union([p for n,p in parts if n.startswith("left")])
    x,y,X,Y = belt.bounds
    sign = 1 if cells["north"].centroid.y>belt.centroid.y else -1
    tip = y if sign==1 else Y
    face = [a for a,b in belt.simplify(EPS).exterior.coords if abs(b-tip)<EPS]
    west = []
    if len(face)>=2:
        span = (min(face),max(face))
        # The upper bound reserves a DXF-width lane in the remaining core.
        lo,hi = 2*SHORT+.055,Y-y-SHORT-.05
        # Include the exact re-entrant depth. It is a legal cut even when adjacent
        # depths leave a thin, unplayable section of wall.
        depths = sorted({*(lo+(hi-lo)*i/12 for i in range(13)),
                         *(sign*(b-tip) for _,b in belt.exterior.coords)})
        for d in depths:
            if not lo<=d<=hi:
                continue
            bay,core = west_bay(belt,span,tip,sign,d)
            if core.geom_type!="Polygon" or bay.geom_type!="Polygon" or not measure("left_core",core):
                continue
            # Require a real primary wall move as well as a new return/pocket pair.
            if core.symmetric_difference(cells["left_core"]).area<1.:
                continue
            pockets = pocket_options(bay,"left_inner","left_low")
            if pockets:
                # Where the existing upper side room still fits, carry its usable
                # portion forward instead of dropping a room and changing area ranks.
                side = core.intersection(cells["left_upper"]) if "left_upper" in cells else None
                if side is not None:
                    remainder = core.difference(side)
                    if (side.geom_type=="Polygon" and not side.is_empty and remainder.geom_type=="Polygon"
                            and measure("left_upper",side) and measure("left_core",remainder)
                            and remainder.symmetric_difference(cells["left_core"]).area>=1.):
                        west.append((remainder,bay,pockets,d,side))
                west.append((core,bay,pockets,d,None))
    folded = unary_union([p for n,p in parts if n.startswith(("east_high","east_low"))])
    terminal = unary_union([p for n,p in parts if n.startswith("east_end")])
    return {"west":west,"east":terminal_options(terminal,cells),
            "folded":folded,"terminal":terminal,"east_pockets":pocket_options(folded,"east_high","east_low")}


def partition(cells,wing,menu,rng):
    other = {k:v for k,v in cells.items() if macro_region(k)!=wing}
    if wing=="west":
        candidates = menu["west"]
        core,bay,options,d,side = rng.choice(candidates)
        if side is not None:
            other["left_upper"] = side
        large,small = draw_pocket(bay,options,rng)
        other.update({k:v for k,v in cells.items() if k.startswith("north")})
        other.update(left_core=core,left_inner=large,left_low=small)
        return other,{"wing":wing,"divider_depth":d,"allowed_depths":sorted({x[3] for x in menu["west"]})}
    a,b = draw_pocket(menu["folded"],menu["east_pockets"],rng)
    other.update(east_high=a,east_low=b)
    mode,data = rng.choice(menu["east"])
    if mode=="merge":
        other["east_end"] = menu["terminal"]
    else:
        host,small = data if mode=="strip" else draw_pocket(menu["terminal"],[data],rng)
        other.update(east_end=host,east_end_side=small)
    return other,{"wing":wing,"terminal_program":mode}
