"""Read-only 7.2b plans in the existing multiscale geometry and lineage tabs."""
import gzip
from hashlib import sha256
import json

import streamlit as st

from full_pcg.common import read
from full_pcg.viewer.multiscale_maps import map_comparison

LABEL = {"wing_reorientation":"整翼朝向重构","macro_resampling":"宏观形态重采样",
         "wing_regeneration":"整翼内部分区","local":"局部编辑"}


@st.cache_data(max_entries=2, show_spinner=False)
def load(directory, summary_hash, bundle_hash):
    raw = (directory/"plans.json.gz").read_bytes()
    if sha256(raw).hexdigest()!=bundle_hash:
        raise ValueError("建筑布局档案校验失败")
    bundle = json.loads(gzip.decompress(raw))
    summary = (directory/"summary.json").read_bytes()
    if sha256(summary).hexdigest() != summary_hash:
        raise ValueError("Summary changed during read")
    # Git can normalize the original Windows line endings on Linux.
    windows = summary.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if bundle["summary_sha256"] not in {summary_hash, sha256(windows).hexdigest()}:
        raise ValueError("布局与请求清单版本不一致")
    return bundle,json.loads(summary)


def source(archive):
    directory = archive.geometry.parent/"phase72b_coarse_v1"
    comparison = read(directory/"comparison.json")
    summary_hash = sha256((directory/"summary.json").read_bytes()).hexdigest()
    bundle,summary = load(directory,summary_hash,comparison["bundle_sha256"])
    return bundle,summary,read(directory/"registration.json"),comparison


def inspect(bundle,row):
    item = bundle["records"][row["id"]]
    detail = item["detail"]
    st.caption(f"{LABEL[row['operator']]} · {row['id']} · 几何尝试 {row['attempts']} 次")
    if row["status"]!="valid":
        if row["status"]=="rejected":
            st.warning("该请求未生成合法子代。")
            st.dataframe(detail["failures"],hide_index=True)
        else:
            st.info("前一步未产生子代，此步未执行。")
        return
    p,c = row["parent_id"],row["id"]
    st.caption(f"外壳 IoU {row['shell_iou']:.1%} · 对齐后差异 {row['aligned_xor']:.1%} · "
               f"房数变化 {row['room_delta']:+} · 增删邻接边 {row['edge_edits']} · 环路变化 {row['cycle_delta']:+}")
    map_comparison(bundle["layouts"][p],bundle["layouts"][c],p,c,"coarse-pair")
    with st.expander("本次变异的继承、重建与失败记录"):
        st.json(detail)


def geometry(archive):
    bundle,summary,reg,comparison = source(archive)
    mode = st.radio("形态对照",("大变异","中变异","小变异与历史局部重划","原始 PCG 独立布局"),horizontal=True)
    if mode.startswith("小"):
        from full_pcg.viewer.multiscale import geometry as legacy_geometry
        legacy_geometry(archive)
        return
    ref = comparison["reference_medians"]
    st.caption(f"8 个原始布局 · 28 对独立参照 · 参照外壳 IoU 中位数 {ref['shell_iou']:.1%} · "
               f"对齐后差异中位数 {ref['aligned_xor']:.1%}")
    if mode.startswith("原始"):
        pairs = {f"{r['a']} ↔ {r['b']}":r for r in reg["reference"]}
        r = pairs[st.selectbox("独立布局对照",list(pairs))]
        st.caption(f"独立生成 · 外壳 IoU {r['shell_iou']:.1%} · 对齐后差异 {r['aligned_xor']:.1%}")
        map_comparison(bundle["layouts"]["init/"+r["a"]],bundle["layouts"]["init/"+r["b"]],r["a"],r["b"],"coarse-ref")
        return
    a,b = st.columns(2)
    ops = ("wing_reorientation","macro_resampling") if mode=="大变异" else ("wing_regeneration",)
    op = a.selectbox("建筑算子",ops,format_func=LABEL.get)
    parent = b.selectbox("变异亲代",list(reg["parents"]))
    rows = [r for r in summary["entries"] if r["parent_id"]==parent and "_chain" not in r["id"] and r["operator"]==op]
    valid = [r for r in rows if r["status"]=="valid"]
    stats = summary["matrix"][op]
    st.caption(f"本亲代 {len(valid)}/{len(rows)} 个合法子代 · 全部亲代 {stats['valid']}/{stats['requests']} · "
               f"合法子代外壳 IoU 中位数 {stats['median']['shell_iou']:.1%}")
    i = st.selectbox("固定请求",range(len(rows)),index=rows.index(valid[0]) if valid else 0,
                     format_func=lambda i:f"{rows[i]['id']} · "+("合法" if rows[i]["status"]=="valid" else "拒绝"))
    inspect(bundle,rows[i])


def lineage(archive):
    from full_pcg.viewer.multiscale import mixed_tree
    bundle,summary,reg,_ = source(archive)
    a,b = st.columns(2)
    root = a.selectbox("连续链亲代",reg["spec"]["chain_parents"])
    sequences = reg["spec"]["chains"]
    idx = b.selectbox("连续尺度序列",range(len(sequences)),format_func=lambda i:" → ".join(LABEL[s] for s in sequences[i]))
    tag = f"chain{idx}"
    rows = [r for r in summary["entries"] if r["id"].startswith(f"{root}_{tag}_")]
    options = {r["id"]:r for r in rows}
    start = f"{root}/{tag}/root"
    key = f"coarse-node-{root}-{idx}"
    graph_key = f"{key}-tree"
    def selected():
        for p in reversed(st.session_state[graph_key]["selection"]["points"]):
            k = p.get("customdata")
            if k in [start,*options]:
                st.session_state[key] = k
                break
    active = st.selectbox("连续链节点",[start,*options],index=1,key=key)
    steps = [r | {"step":i,"shell_delta_m2":r.get("symmetric_difference_m2",0),
                   "failures":bundle["records"][r["id"]]["detail"]["failures"],
                   "operation":[LABEL[r["operator"]]]} for i,r in enumerate(rows)]
    fig = mixed_tree({(root,tag):steps},bundle["layouts"],{root:bundle["layouts"][root]},active,
                     omit_blocked_edges=True)
    st.plotly_chart(fig,key=graph_key,on_select=selected,selection_mode="points",width="stretch")
    if active==start:
        from full_pcg.viewer.figures import draw_layout
        from full_pcg.viewer.multiscale_maps import common_extent
        original = bundle["layouts"][root]
        st.caption(f"历史亲代 {root} · {original['layout_hash']}")
        st.plotly_chart(draw_layout(original,1,common_extent(original,original,1)),key="coarse-root-map",width="stretch")
    else:
        inspect(bundle,options[active])
