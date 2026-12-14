"""Paired plans and geometric overlays in the original common coordinate frame."""

from dataclasses import dataclass

import plotly.graph_objects as go
import streamlit as st
from shapely import set_precision
from shapely.geometry import Polygon, shape

from full_pcg.viewer.figures import draw_layout, lines, styled


PLOT_CONFIG = {"scrollZoom": True, "doubleClick": "reset"}
LAYERS = {
    "new_floor": ("新增地面", "#168474", "rgba(38,169,143,.36)"),
    "old_floor": ("缩减地面", "#bd533f", "rgba(223,104,72,.36)"),
    "new_wall": ("子代隔墙差异", "#8752ad", "rgba(135,82,173,.63)"),
    "old_wall": ("亲代隔墙差异", "#b1771f", "rgba(221,158,54,.68)"),
    "old_portal": ("原门洞位置／门型", "#ba4c65", "dash"),
    "new_portal": ("新门洞位置／门型", "#08718d", "solid"),
}


def polygons(geometry):
    if geometry.geom_type == "Polygon":
        if not geometry.is_empty:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for member in geometry.geoms:
            yield from polygons(member)


def portal_signature(portal):
    return (tuple(sorted(tuple(round(v, 5) for v in p) for p in portal["segment"])),
            portal["kind"], tuple(sorted((portal["a"], portal["b"]))))


@dataclass
class PlanDiff:
    patches: dict
    doors: dict
    unchanged: list
    updated: list
    added: list
    removed: list


def plan_diff(parent, child):
    before, after = (set_precision(shape(p["floor"]), .00001) for p in (parent, child))
    old_walls, new_walls = (set_precision(shape(p["walls"]), .00001).difference(floor.boundary.buffer(.095))
                           for p, floor in ((parent, before), (child, after)))
    patches = {"new_floor": after.difference(before), "old_floor": before.difference(after),
               "new_wall": new_walls.difference(old_walls), "old_wall": old_walls.difference(new_walls)}
    old, new = ({portal_signature(p): p for p in layout["portals"]} for layout in (parent, child))
    doors = {"old_portal": [old[k] for k in sorted(old.keys()-new.keys())],
             "new_portal": [new[k] for k in sorted(new.keys()-old.keys())]}
    a, b = ({r["id"]: set_precision(Polygon(r["polygon"]), .00001) for r in layout["rooms"]}
            for layout in (parent, child))
    stable = {k for k in a.keys() & b.keys() if a[k].symmetric_difference(b[k]).area < 1e-5}
    return PlanDiff(patches, doors, sorted(stable), sorted((a.keys() & b.keys())-stable),
                    sorted(b.keys()-a.keys()), sorted(a.keys()-b.keys()))


def common_extent(parent, child, scale):
    a, b = parent["bounds"], child["bounds"]
    return (min(a[0], b[0])*scale-1, min(a[1], b[1])*scale-1,
            max(a[2], b[2])*scale+1, max(a[3], b[3])*scale+1)


def overlay(parent, child, change, scale, extent):
    fig = draw_layout(child, scale, extent)
    # The overlay uses a single legend for the physical differences.
    fig.update_traces(showlegend=False)
    stable = [r["polygon"] for r in child["rooms"] if r["id"] in change.unchanged]
    lines(fig, stable, scale, fill="toself", fillcolor="rgba(135,151,165,.17)",
          name="保持不变的空间", line={"color":"#667887","width":1}, hoverinfo="skip")
    for key, geometry in change.patches.items():
        name, line, fill = LAYERS[key]
        first = True
        for polygon in polygons(geometry):
            if polygon.area < 1e-5:
                continue
            rings = [polygon.exterior, *polygon.interiors]
            # Plotly shapes support true holes via even-odd fill.
            path = " ".join("M " + " L ".join(f"{x*scale:.6f},{y*scale:.6f}" for x, y in ring.coords) + " Z"
                            for ring in rings)
            fig.add_shape(type="path", path=path, fillrule="evenodd", fillcolor=fill,
                          line={"color":line, "width":1}, name=name, legendgroup=key, showlegend=first)
            first = False
    for key, doors in change.doors.items():
        name, color, dash = LAYERS[key]
        for i, portal in enumerate(doors):
            label = f"{portal['id']} · {portal['kind']} · {portal['a']} ↔ {portal['b']}"
            lines(fig, [portal["segment"]], scale, name=name, text=[label]*3, legendgroup=key, showlegend=i==0,
                  hovertemplate="%{text}<extra></extra>", line={"color":color, "width":4, "dash":dash})
    return fig


def map_comparison(parent, child, left, right, key, *, scale=1, grids=None, metric=None):
    extent = common_extent(parent, child, scale)
    change = plan_diff(parent, child)
    overlaid = st.radio("平面对照方式", ("并排", "叠加"), horizontal=True, key=f"{key}-mode") == "叠加"
    if overlaid:
        st.caption("新增／缩减地面来自外壳差集，隔墙与门洞单独标出。面积为归档模型平方米。")
        st.plotly_chart(overlay(parent, child, change, scale, extent), key=f"{key}-overlay",
                        width="stretch", config=PLOT_CONFIG)
    else:
        values = [v for grid in (grids or ()) if grid for v in grid.values[metric]]
        limits = None if not values else (min(values), max(values))
        if limits and limits[0] == limits[1]:
            limits = (max(0, limits[0]-.5), limits[1]+.5)
        for col, i, layout, title in zip(st.columns(2), range(2), (parent, child), (left, right), strict=True):
            with col:
                st.markdown(f"**{title}**")
                grid = grids[i] if grids else None
                fig = draw_layout(layout, scale, extent, spatial_grid=grid, spatial_metric=metric,
                                  spatial_limits=limits)
                st.plotly_chart(fig, key=f"{key}-map-{i}", width="stretch", config=PLOT_CONFIG)
                if grid:
                    st.caption(f"{len(grid.positions_m):,} 点 · 原分析网格 {grid.spacing_m:g} 模型米")
    added, removed = (change.patches[k].area for k in ("new_floor", "old_floor"))
    st.caption(f"新增地面 {added:.3f} m² · 缩减地面 {removed:.3f} m² · "
               f"{len(change.unchanged)} 房保持不变 · {len(change.updated)} 房边界变化 · "
               f"新增／移除房间 {len(change.added)}／{len(change.removed)} · "
               f"旧／新差异门洞 {len(change.doors['old_portal'])}／{len(change.doors['new_portal'])}")
    with st.expander("房间与门洞差异明细"):
        st.dataframe([{"状态": label, "房间": "、".join(entries) or "—"} for label, entries in
                      (("保持不变", change.unchanged), ("边界变化", change.updated),
                       ("新增", change.added), ("移除", change.removed))], hide_index=True, width="stretch")
        records = [{"状态": LAYERS[key][0], "门洞": p["id"], "类型": p["kind"], "邻室": f"{p['a']} ↔ {p['b']}"}
                   for key, portals in change.doors.items() for p in portals]
        if records:
            st.dataframe(records, hide_index=True, width="stretch")


def radar(parent, child):
    axes = ["S · 空间", "F · 公平", "P · 压力", "D · 多样性"]
    fig = go.Figure()
    for n, color in zip((parent, child), ("#718494", "#146d74"), strict=True):
        values = [n["scores"][k] for k in "SFPD"]
        fig.add_scatterpolar(r=[*values, values[0]], theta=[*axes, axes[0]], name=n["id"],
                            mode="lines+markers", fill="toself", line={"color":color,"width":2},
                            hovertemplate="%{theta} · %{r:.2f}<extra>%{fullData.name}</extra>")
    return styled(fig, 345).update_layout(polar={"radialaxis":{"range":[0,100],"tickvals":[20,40,60,80,100]}})
