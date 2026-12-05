"""Rebuild shared walls around inherited openings at their declared coordinates."""

from collections import defaultdict
from itertools import combinations
from math import dist

import networkx as nx
from shapely.geometry import LineString, Point
from shapely.ops import linemerge, substring


TOLERANCE = 3e-6
PIER = .09


def spans(cells):
    """Return straight shared boundary runs with collinear fragments joined."""
    result = {}
    for (a, first), (b, second) in combinations(cells.items(), 2):
        contact = first.boundary.intersection(second.boundary)
        lines = [line for line in getattr(contact, "geoms", [contact])
                 if line.geom_type == "LineString" and line.length > TOLERANCE]
        if not lines:
            continue
        merged = linemerge(lines)
        runs = []
        for part in getattr(merged, "geoms", [merged]):
            points = list(part.simplify(TOLERANCE).coords)
            runs.extend(LineString([p, q]) for p, q in zip(points, points[1:]) if dist(p, q) > TOLERANCE)
        result[tuple(sorted((a, b)))] = runs
    return result


def fit_opening(portal, wall_runs):
    center = Point(portal["center"])
    width = portal["width"]
    for index, line in enumerate(wall_runs):
        if line.distance(center) > TOLERANCE:
            continue
        lo = line.project(center) - width/2
        hi = lo + width
        if lo < PIER - TOLERANCE or hi > line.length - PIER + TOLERANCE:
            continue
        p, q = [list(line.interpolate(x).coords[0]) for x in (lo, hi)]
        original = portal["tangent"]
        tangent = [(q[i]-p[i])/width for i in range(2)]
        dot = sum(a*b for a, b in zip(original, tangent))
        if abs(dot) < 1 - 1e-5:
            continue
        if dot < 0:
            p, q = q, p
            tangent = [-v for v in tangent]
        realized = portal | {"segment": [p, q], "center": [(a+b)/2 for a,b in zip(p,q)],
                             "tangent": tangent, "normal": [-tangent[1], tangent[0]]}
        return index, lo, hi, realized
    raise ValueError("inherited_opening_does_not_fit:"+portal["id"])


def inherited_openings(cells, shell, planned):
    runs = spans(cells)
    openings = defaultdict(list)
    walls, portals = [shell.boundary], []
    graph = nx.Graph()
    graph.add_nodes_from(cells)
    if len({p["id"] for p in planned}) != len(planned):
        raise ValueError("duplicate_inherited_portal")
    for portal in planned:
        key = tuple(sorted((portal["a"],portal["b"])))
        if (portal["kind"] not in {"normal","through","break","window"}
                or not 1.46-TOLERANCE <= portal["width"] <= 1.52+TOLERANCE):
            raise ValueError("invalid_inherited_portal:"+portal["id"])
        index, lo, hi, realized = fit_opening(portal, runs.get(key, ()))
        openings[key,index].append((lo,hi))
        portals.append(realized)
        graph.add_edge(*key)
    for key, lines in runs.items():
        for index, line in enumerate(lines):
            end = 0.
            for lo,hi in sorted(openings[key,index]):
                if lo-end < PIER-TOLERANCE:
                    raise ValueError("inherited_opening_pier_too_small:"+"/".join(key))
                walls.append(substring(line,end,lo))
                end = hi
            walls.append(substring(line,end,line.length))
    return walls, portals, graph


def inherited_supplies(tactics, cells, free, rows, core):
    result = []
    positions = {r["id"]:r["center"] for r in rows}
    for supply in tactics["supplies"]:
        room, pos = supply["room_id"], Point(supply["position"])
        if room in cells and room != core and cells[room].covers(pos) and free.covers(pos):
            result.append(supply)
            continue
        if room not in tactics["changed_rooms"]:
            raise ValueError("unaffected_supply_would_move:"+supply["id"])
        options = [k for k in tactics["changed_rooms"] if k in cells and k != core]
        if not options:
            raise ValueError("inherited_supply_no_room:"+supply["id"])
        if free.covers(pos):
            mapped = next((k for k in options if cells[k].covers(pos)),None)
            if mapped:
                result.append(supply | {"room_id":mapped})
                continue
        mapped = min(options,key=lambda k:(pos.distance(Point(positions[k])),k))
        result.append(supply | {"room_id":mapped,"position":positions[mapped]})
    return result
