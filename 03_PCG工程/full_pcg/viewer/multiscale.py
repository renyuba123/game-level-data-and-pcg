"""Unified geometry, mixed-lineage, and Nav4 research workspace."""

import json
from itertools import pairwise

# Complete the table import before a quick tab switch can interrupt Plotly's
# first access to pandas.Series in another Streamlit run.
from pandas import DataFrame
import plotly.graph_objects as go
import streamlit as st

from full_pcg.viewer.depthmap import DEPTHMAP_METRICS, DEPTHMAP_STATES
from full_pcg.viewer.figures import EVENTS, draw_episode, draw_layout, lines, plot_pareto, styled
from full_pcg.viewer.lineage import thumbnail
from full_pcg.viewer.multiscale_archive import (ARMS, LOCAL, OPERATORS, STATUS, MultiscaleArchive, read_battle)
from full_pcg.viewer.multiscale_maps import PLOT_CONFIG, common_extent, map_comparison, radar
from full_pcg.viewer.nav3_battle import EVENT, OUTCOME, outcome_counts


@st.cache_data(max_entries=10, show_spinner=False)
def cached_battle(path, receipt, expected, metrics_key, layout_hash):
    return read_battle(path, receipt, expected, metrics_key, layout_hash)


def geometry(archive):
    catalog = archive.catalog()
    valid = sum(row["status"] == "valid" for row in catalog)
    st.caption(f"{len(catalog)} 条原始请求 · {valid} 个有效子代 · 10 个历史亲代")
    parent_select, operator_select, request_select = st.columns((1, 1.4, 2.4))
    parent = parent_select.selectbox("历史亲代", sorted({r["parent_id"] for r in catalog}), key="ms-geo-parent")
    operator = operator_select.selectbox("变异算子", list(OPERATORS), format_func=OPERATORS.get, key="ms-geo-operator")
    options = {r["id"]:r for r in catalog if r["parent_id"] == parent and r["requested_operator"] == operator}
    names = sorted(options)
    first = next((i for i,k in enumerate(names) if options[k]["status"]=="valid"),0)
    selected = request_select.selectbox("几何请求与子代", names, index=first, key="ms-geo-request",
                                        format_func=lambda k: f"{k} · {STATUS[options[k]['status']]}")
    row = options[selected]
    result = archive.request(row)
    st.caption(f"{STATUS[row['status']]} · 尝试 {row['attempts']} 次 · 耗时 {float(row['generation_seconds']):.2f} 秒")
    failures = result["detail"]["failures"] if result else []
    if failures or row["issues"]:
        with st.expander("原始尝试与失败原因", expanded=row["status"]!="valid"):
            if failures:
                st.json(failures)
            else:
                st.write(row["issues"])
    if row["status"] != "valid":
        st.info("本请求未产生合法子代，保留原请求与失败证据。")
        return
    if result is None:
        st.warning("本机缺少该请求的原始布局文件。请保留 Phase 7.1 实验目录中的 requests 子目录。")
        return
    before = archive.parent(parent)
    map_comparison(before, result["layout"], parent, selected, "ms-geo")


def operator_name(row):
    action = row.get("operation")
    if action:
        return LOCAL.get(action[0], action[0])
    name = row["operator"]
    return OPERATORS.get(name, LOCAL.get(name, name)).split(" · ")[-1]


def mixed_tree(chains, layouts, roots, active, *, omit_blocked_edges=False):
    nodes, edges, labels = [], [], []
    for index, ((root, key), steps) in enumerate(chains.items()):
        y = -index
        labels.append((y, f"{root} · {key.removeprefix('chain')}"))
        points = [(0,y,f"{root}/{key}/root",roots[root],"初始亲代","valid","")]
        for r in steps:
            layout = layouts.get(r["id"])
            parent_id = r.get("parent_id")
            reference = layouts.get(parent_id) or roots.get(parent_id)
            if layout and reference:
                sizes = [len(layout[name])-len(reference[name]) for name in ("rooms","portals")]
                detail = (f"<br>亲代 {parent_id}<br>外壳差 {r['shell_delta_m2']:.3f} m² · "
                          f"房数 {sizes[0]:+} · 门数 {sizes[1]:+}")
            else:
                detail = "<br>" + (r.get("failures") or [{}])[-1].get("issue",r.get("issue") or STATUS[r["status"]])
            points.append((r["step"]+1,y,r["id"],layout,operator_name(r),r["status"],detail))
        for a, b in pairwise(points):
            if not omit_blocked_edges or b[5]!="blocked_dependency":
                edges.append([a[:2], b[:2]])
        nodes.extend(points)
    fig = go.Figure()
    lines(fig, edges, line={"color":"#b7c5ca", "width":1}, hoverinfo="skip", showlegend=False)
    fig.add_scatter(x=[n[0] for n in nodes], y=[n[1] for n in nodes], customdata=[n[2] for n in nodes],
                    mode="markers", marker={"size":46, "color":["#087c72" if n[2]==active else
                          "#94aaa9" if n[5]=="valid" else "#ba6249" if n[5]=="rejected" else "#a8adb1" for n in nodes],
                          "opacity":.48, "symbol":"square"}, showlegend=False,
                    text=[f"{n[2]}<br>{n[4]} · {STATUS[n[5]]}{n[6]}" for n in nodes],
                    hovertemplate="%{text}<extra></extra>")
    for x, y, _, layout, operator, state, _ in nodes:
        if layout:
            fig.add_layout_image(source=thumbnail(layout,"square"), x=x, y=y, xanchor="center", yanchor="middle",
                                 sizex=.59, sizey=.55, sizing="contain", layer="above")
        else:
            fig.add_annotation(x=x, y=y, text="×" if state=="rejected" else "—", showarrow=False)
        fig.add_annotation(x=x, y=y-.37, text=operator, showarrow=False, font={"size":10})
    fig.update_xaxes(range=[-.5,4.5], side="top", tickvals=[0,1,2,3,4],
                     ticktext=["亲代","第 1 步","第 2 步","第 3 步","第 4 步"], fixedrange=True)
    fig.update_yaxes(range=[-len(chains)+.13,.57], tickvals=[y for y,t in labels],
                     ticktext=[t for y,t in labels], fixedrange=True)
    return styled(fig, 86*len(chains)+65).update_layout(
        margin={"l":137,"r":12,"t":40,"b":4}, clickmode="event+select", dragmode=False)


def lineage(archive):
    chains, layouts, roots = archive.chains()
    st.caption(f"{len(chains)} 条已登记链 · 点击节点平面查看相对直接亲代的差异")
    parent = st.selectbox("谱系亲代范围", ["全部亲代", *roots], key="ms-lineage-scope")
    shown = {k:v for k,v in chains.items() if parent=="全部亲代" or parent==k[0]}
    rows = {r["id"]:r for steps in shown.values() for r in steps}
    originals = {f"{root}/{tag}/root":root for root,tag in shown}
    choices = [*rows, *originals]
    active_key, graph_key = "ms-lineage-current", f"ms-lineage-graph-{parent}"
    if st.session_state.get(active_key) not in choices:
        st.session_state[active_key] = next(r["id"] for r in rows.values() if r["status"]=="valid")

    def pick_node():
        points = st.session_state[graph_key].get("selection", {}).get("points", [])
        for point in reversed(points):
            selected = point.get("customdata")
            if isinstance(selected, str) and selected in choices:
                st.session_state[active_key] = selected
                break

    active = st.selectbox("谱系节点", choices, key=active_key,
                          format_func=lambda k: f"{k} · {operator_name(rows[k])}" if k in rows else f"{k} · 初始亲代")
    with st.container(height=590, border=False):
        st.plotly_chart(mixed_tree(shown, layouts, roots, active), key=graph_key,
                        on_select=pick_node, selection_mode="points", width="stretch",
                        config={"displayModeBar": False})
    st.subheader(f"节点证据 {active}")
    if active in originals:
        layout = roots[originals[active]]
        st.plotly_chart(draw_layout(layout, 1, common_extent(layout, layout, 1)), key="ms-lineage-root", width="stretch")
        return
    row = rows[active]
    direct = row.get("parent_id")
    st.caption(f"{operator_name(row)} · {STATUS[row['status']]} · 直接亲代 {direct or '前一步未生成合法布局'}")
    if row.get("failures"):
        with st.expander("原始失败与修复原因", expanded=row["status"]!="valid"):
            st.json(row["failures"])
    if row["status"] != "valid":
        st.info("归档中没有该节点的合法子代平面。")
        if direct in layouts or direct in roots:
            before = (layouts | roots)[direct]
            st.plotly_chart(draw_layout(before,1,common_extent(before,before,1)), width="stretch", key="ms-lineage-rejected-parent")
        return
    st.caption(f"外壳对称差 {row['shell_delta_m2']:.3f} m² · 尝试 {row['attempts']} 次")
    map_comparison((layouts | roots)[direct], layouts[active], direct, active, "ms-lineage-inspect")


def score_table(family, parent):
    items = []
    for n in family:
        scores = {k:round(v, 4) if v is not None else None for k,v in n["scores"].items()}
        items.append({"布局": n["id"], "变异": ARMS.get(n["arm"], "亲代"), **scores,
                      "Q": round(n["Q"],4) if n["Q"] is not None else None,
                      **{f"Δ{k}": round(n["scores"][k]-parent["scores"][k],3) if scores[k] is not None
                         and parent["scores"][k] is not None else None for k in "SFPD"},
                      "边际 HV": round(n["marginal_hv"],8) if n.get("marginal_hv") is not None else None,
                      "击杀／死亡／超时": outcome_counts(n["behavior"]["outcomes"])})
    return items


def replay(archive, node, layout, scale):
    st.subheader("12 局战斗和轨迹")
    episodes = {p["id"].split("/")[-1]:p for p in node["episodes"]}
    st.dataframe([{"场景":k, "终局":OUTCOME[p["result"]], "终局阶段":p["phase"], "秒":round(p["duration_s"],2),
                   "机制发现":"、".join(p["mechanism_issues"]) or "—"} for k,p in episodes.items()],
                 hide_index=True, width="stretch")
    if not st.toggle("打开战斗回放", key="ms-replay"):
        return
    case = st.selectbox("场景和扰动", list(episodes), key="ms-replay-case")
    record = episodes[case]
    source = archive.battle_index().get(record["id"])
    if not source:
        st.warning("本机缺少该场景的原始回放。")
        return
    path, receipt, checksum, field = source
    if checksum != record["sha256"]:
        raise ValueError(f"回放证书与评分摘要不一致 {record['id']}")
    raw, metrics = cached_battle(path, receipt, checksum, field, layout["layout_hash"])
    st.caption(f"{OUTCOME[raw['result']]} · 射击 {metrics['shots']} · 命中 {metrics['boss_hits']} · "
               f"拾取 {metrics['pickups']} · 玩家／Boss 过门 "
               f"{len(metrics['door_crossings']['player'])}／{len(metrics['door_crossings']['boss'])}")
    end = st.slider("回放时间（秒）", 0., raw["duration_s"], raw["duration_s"], step=.1,
                    key=f"ms-replay-time-{record['id']}")
    frames = max(1, int(end*raw["physics_hz"] + 1e-7))
    events = [e for e in raw["events"] if e["t"] <= end + 1e-7]
    view = {"frames": raw["frames"][:frames], "events": events}
    fig = draw_layout(layout, scale, common_extent(layout, layout, scale))
    draw_episode(fig, view, layout, scale, event_styles=EVENTS | {"shot":("射击","#3165b1","circle-open")})
    crossings = []
    for role, label, color in (("player","玩家","#086f5b"),("boss","Boss","#c0523f")):
        doors = [entry for entry in metrics["door_crossings"][role] if entry["t"] <= end + 1e-7]
        if doors:
            fig.add_scatter(x=[d["xz"][0] for d in doors], y=[d["xz"][1] for d in doors], mode="markers",
                            name=f"{label}过门", marker={"size":7,"symbol":"diamond-open","color":color},
                            text=[f"{d['portal']} · {d['kind']} · {d['t']:.2f} 秒" for d in doors],
                            hovertemplate="%{text}<extra></extra>")
        crossings.extend({"角色": label, "秒":round(d["t"],3), "门洞":d["portal"], "类型":d["kind"]} for d in doors)
    st.plotly_chart(fig, width="stretch", key=f"ms-track-{node['id']}", config=PLOT_CONFIG)
    actions, passages = st.columns(2)
    with actions:
        st.markdown("**战斗事件**")
        st.dataframe([{"秒": round(e["t"],3), "事件": EVENT.get(e["kind"], e["kind"]),
                       "详情": json.dumps(e["data"], ensure_ascii=False)} for e in events], hide_index=True, width="stretch")
    with passages:
        st.markdown("**门洞使用**")
        st.dataframe(sorted(crossings,key=lambda row:row["秒"]), hide_index=True, width="stretch")


def scores(archive):
    data, protocol = archive.comparison()
    nodes = {n["id"]:n for n in data["nodes"]}
    st.caption(f"{len(nodes)} 张地图 · {data['new_battles'] + data['reused_battles']} 局归档战斗 · 同一 Nav4 协议")
    left, right = st.columns(2)
    root = left.selectbox("评分亲代", list(data["groups"]), index=1, key="ms-score-root")
    base = nodes[root]
    family = [n for n in nodes.values() if n["id"]==root or n.get("parent")==root]
    selected = right.selectbox("评分布局", [n["id"] for n in family], index=2, key="ms-score-node",
                               format_func=lambda k: f"{k} · {ARMS.get(nodes[k]['arm'],'亲代')}")
    node = nodes[selected]
    group = data["groups"][root]
    add = group["combined_hv"]-group["parent_plus_local_hv"]
    st.caption(f"加入 B/C/D 后的档案 HV 增量 {add:+.6f} · 四轴 Pareto 前沿 {'、'.join(group['full_front'])}")
    if selected == "root-07.1-B":
        st.info("翼部伸缩保留了邻接拓扑，提高了 S、P、D，并为亲代与原局部的档案增加 0.002726 HV。")
    elif selected == "root-07.1-C":
        st.info("外壳改变 0.209 m²。12 组对局结果、阶段及时长逐局相同，F/P/D 相同。")
    st.dataframe(DataFrame(score_table(family, base)), hide_index=True, width="stretch")
    a, b = st.columns(2)
    a.plotly_chart(radar(base, node), width="stretch", key="ms-radar")
    with b:
        x, y = st.columns(2)
        axis_x = x.selectbox("Pareto 横轴", list("SFPD"), key="ms-pareto-x")
        axis_y = y.selectbox("Pareto 纵轴", list("FPSD"), key="ms-pareto-y")
        st.plotly_chart(plot_pareto([n["id"] for n in family], nodes, group["full_front"], axis_x, axis_y, selected),
                        width="stretch", key="ms-pareto")
    dominated_by = node.get("dominated_by", [n["id"] for n in family if selected in n.get("dominates", ())])
    dominates = node.get("dominates", [n["id"] for n in family if selected in n.get("dominated_by", ())])
    if dominated_by:
        st.caption("支配当前布局 " + "、".join(dominated_by))
    if dominates:
        st.caption("当前布局支配 " + "、".join(dominates))
    st.caption("Q 为展示评分，前沿按完整 S/F/P/D 判断。当前归档为研究对照。")
    parent_layout, layout = (archive.trial_layout(n) for n in (base, node))
    scale = protocol["case_parameters"]["layout_scale"]
    grids, metric = None, None
    if st.toggle("查看归档 Depthmap 指标（并排）", key="ms-space"):
        c, d = st.columns(2)
        metric = c.selectbox("空间指标", list(DEPTHMAP_METRICS), format_func=DEPTHMAP_METRICS.get, key="ms-space-axis")
        state = d.selectbox("开口状态", list(DEPTHMAP_STATES), format_func=DEPTHMAP_STATES.get, key="ms-space-state")
        try:
            grids = [archive.space(protocol,n,state) for n in (base,node)]
        except FileNotFoundError:
            st.warning("本机缺少归档的 Depthmap 点表。")
    map_comparison(parent_layout, layout, root, selected, "ms-score-comparison", scale=scale, grids=grids, metric=metric)
    replay(archive, node, layout, scale)


def render_multiscale(archive=None):
    st.header("多尺度空间进化")
    archive = archive or MultiscaleArchive()
    def evolution(archive):
        latest=archive.geometry.parents[1]/"runs/phase81_g8_paired_v1"
        if (latest/"summary.json").is_file():
            selected=st.radio("实验档案",["Phase 8.1 · 双种子 G8","Phase 7.3 · 历史 G3"],
                              index=int(st.query_params.get("study")=="phase73"),
                              horizontal=True,key="ms-search-version")
            if selected.startswith("Phase 8"):
                from full_pcg.viewer.evolution81 import render
                return render(latest)
        from full_pcg.viewer.evolution73 import evolution as render_run
        render_run(archive)

    names = ("几何变异", "混合变异谱系", "Nav4 评分对照", "真实遗传对照")
    default = names[-1] if st.query_params.get("study") in ("phase73","phase81") else names[0]
    tabs = st.tabs(names, default=default, key="ms-tabs", on_change="rerun")
    for tab, render in zip(tabs, (geometry,lineage,scores,evolution), strict=True):
        if not tab.open:
            continue
        with tab:
            try:
                if render in (geometry,lineage) and (archive.geometry.parent/"phase72b_coarse_v1/comparison.json").is_file():
                    # A running Streamlit server may predate installation of the milestone module.
                    from importlib import import_module, invalidate_caches
                    invalidate_caches()
                    coarse = import_module("full_pcg.viewer.coarse")
                    version = st.radio("几何档案" if render==geometry else "谱系档案",
                                       ("建筑级 7.2b","历史 7.1–7.2"),horizontal=True,key=f"ms-edition-{render.__name__}")
                    if version=="建筑级 7.2b":
                        (coarse.geometry if render==geometry else coarse.lineage)(archive)
                        continue
                render(archive)
            except (OSError, ValueError, KeyError) as exc:
                st.error(f"多尺度归档读取失败 · {exc}")
