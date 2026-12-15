"""Read-only paired G8 archive. One selection always belongs to one seed and arm."""
import plotly.graph_objects as go
import streamlit as st

from full_pcg.phase81_bundle import check
from .evolution73 import GROUP, COLORS, OPS, SCALE, inspect, styled

PATTERNS={"":"全部谱系","LS":"大 → 小","LMS":"大 → 中 → 小","LLS":"大 → 大 → 小",
          "LMMS":"大 → 中 → 中 → 小","MS":"中 → 小","SS":"小 → 小"}


@st.cache_data(max_entries=1,show_spinner="正在核对代档与前沿…")
def load(path,stamps):
    return check(path)


def lines(series):
    fig=go.Figure()
    for name,values,color in series:
        fig.add_scatter(x=list(range(len(values))),y=values,name=name,mode="lines+markers",
                        line=dict(color=color,width=3),marker_size=7,hovertemplate="%{y:.6f}")
    styled(fig,275).update_layout(hovermode="x unified",margin=dict(t=12,b=66))
    fig.update_xaxes(dtick=1,tickprefix="G")
    fig.update_yaxes(tickformat=".4f",zeroline=True,zerolinecolor="#8c99ac")
    return fig


def overview(summary,seed):
    pairs=summary["pairs"]
    groups=pairs[seed]["groups"]
    left,middle,right=st.columns(3)
    for col,(a,g) in zip((left,middle),groups.items()):
        final=g["generations"][-1]
        with col.container(border=True):
            st.metric(f"{a} · {GROUP[a]}　G8 累计 HV",f"{final['cumulative_hv']:.6f}",
                      f"{g['net_hv']:+.6f} 较 G0")
            st.caption(f"完整 {g['complete']}/64　·　前沿 {len(final['front'])}　·　曲线面积 {g['auc']:.4f}")
    with right.container(border=True):
        st.metric("配对差值 · C − B",f"{pairs[seed]['deltas'][-1]:+.6f}",f"{pairs[seed]['relative']:+.2%} 相对 B")
        st.caption(f"两对平均 {summary['mean_delta']:+.6f}　·　C 领先 {summary['wins']}/2")
    left,right=st.columns(2)
    with left:
        st.markdown(f"**累计四轴覆盖 · {seed}**")
        st.plotly_chart(lines([(a+" "+GROUP[a],[j["cumulative_hv"] for j in g["generations"]],COLORS[a])
                               for a,g in groups.items()]),key="p81-hv")
    with right:
        st.markdown("**两个种子的差值 · 正值表示 C 领先**")
        st.plotly_chart(lines([(s,p["deltas"],col) for (s,p),col in zip(pairs.items(),("#3863a6","#934c86"))]),
                        key="p81-delta")
    st.caption("两次 C 都命中 initial-00 的同一翻转布局。移走整条支线后，C 的覆盖均低于原 B。仅两个初始家族。")
    return groups


def details(summary,seed,groups,gen):
    with st.expander(f"G{gen} 累计前沿与逐代多样性"):
        left,right=st.columns(2)
        x=left.selectbox("横轴",list("SFPD"),key="p81-x")
        y=right.selectbox("纵轴",[k for k in "FPSD" if k!=x],key="p81-y")
        fig=go.Figure()
        for a,g in groups.items():
            ids=g["generations"][gen]["front"]
            fig.add_scatter(x=[g["nodes"][k]["scores"][x] for k in ids],
                            y=[g["nodes"][k]["scores"][y] for k in ids],mode="markers",
                            text=ids,name=a+" "+GROUP[a],marker=dict(color=COLORS[a],
                            symbol="circle-open" if a=="B" else "diamond",size=13 if a=="B" else 8,line_width=2))
        st.plotly_chart(styled(fig,325).update_xaxes(title=x).update_yaxes(title=y),key="p81-front")
        st.caption("四维非支配集的二维投影。形差按质心对齐与正交旋转后计算。累计几何含未获完整评分的平面。")
        layer=st.radio("多样性统计范围",["live","archive","pareto"],
                       format_func={"live":"幸存种群","archive":"全部布局","pareto":"累计前沿"}.get,
                       horizontal=True,key="p81-layer")
        def diversity(j):
            return j[layer+"_diversity"]
        st.plotly_chart(lines([(a,[diversity(j)["mean_aligned_xor"] for j in g["generations"]],COLORS[a])
                               for a,g in groups.items()]),key="p81-div")
        st.dataframe([dict(组=a,代=j["generation"],本代HV=j["current_hv"],累计HV=j["cumulative_hv"],
                     新增=j["delta"],完整=j["complete"],形差=diversity(j)["mean_aligned_xor"],
                     新形态布局=diversity(j)["new_shapes_vs_start"],拓扑类=diversity(j)["topologies"],
                     平面=diversity(j)["layouts"]) for a,g in groups.items() for j in g["generations"]],hide_index=True)

    with st.expander("算子、机制拒绝与计算成本"):
        st.dataframe([dict(组=a,有效=g["valid"],完整=g["complete"],机制拒绝=g["status"]["MECHANISM_INVALID"],
                         缺证=g["status"]["UNCERTAIN"],缓存=g["valid"]-g["fresh"],Godot=g["actual"]["godot"],
                         DepthmapX=g["actual"]["depthmap"],几何秒=g["geometry_s"],
                         实际引擎秒=g["actual"]["godot_s"]+g["actual"]["depthmap_s"],
                         等价引擎秒=g["logical"]["godot_s"]+g["logical"]["depthmap_s"],
                         每千等价秒收益=g["hv_per_1000s"]) for a,g in groups.items()],hide_index=True)
        st.dataframe([dict(组=a,算子=OPS.get(k,k),计划=g["planned_operators"].get(k,0),
                           实际=v["count"],有效=v["valid"],完整=v["complete"],新增HV=v["hv"],最终前沿=v["final"])
                      for a,g in groups.items() for k,v in g["operators"].items()],hide_index=True)
        st.caption("方向耗尽时只在大尺度内替换。独立实算按首个证书归属，等价成本计入缓存。")
    with st.expander("后继价值与关键个体敏感性"):
        st.caption("G1–5 出生且完整，观察后三代。按组和尺度去重，跨尺度不可相加。晚生含全部 G6–8 请求。")
        st.dataframe([dict(组=a,尺度=SCALE[k],可观察=v["mature"],有后代=v["matched_parents"],
                           有收益后代=v["matched_positive"],后继增量=v["matched_gain"],晚生=v["late"])
                      for a,g in groups.items() for k,v in g["scales"].items()],hide_index=True)
        rows=[]
        for a,g in groups.items():
            s=g["sensitivity"]
            key=min(s["branches"],key=lambda k:s["branches"][k]["without"])
            rows.append(dict(组=a,最高Q=s["best_q"],移除后HV=s["no_best_q"],独占最大=s["largest"],
                             去独占点HV=s["no_largest"],占净增=s["share"],影响最大支线=key,
                             去整支HV=s["branches"][key]["without"]))
        st.dataframe(rows,hide_index=True)
        st.caption("只对已产生的档案做集合移除。若重新选亲，不能据此预测替代支线。")
    with st.expander("只读实验配置与实际配额"):
        cfg=summary["config"]
        st.write(f"优化器 {seed} · G0–G8 · 种群 8 · 每代 8 槽 · 6 重点 + 2 探索 · {cfg['combat_protocol']}")
        st.caption("B 固定混合。C 在 G1–2、G3–5、G6–8 依次按大中小 60/30/10、25/50/25、10/20/70 分配。两组均 18/22/24。")
        st.dataframe([dict(组=a,代=i,大=row.count("large"),中=row.count("medium"),小=row.count("small"))
                      for a,rows in summary["schedule"][seed].items() for i,row in enumerate(rows,1)],hide_index=True)
        st.json({k:summary[k] for k in ("config","ledger","registration")},expanded=1)


def render(path):
    files=["summary.json","registration.json","generations.json.gz","plans.json.gz","completed.json","bundle.json"]
    summary,plans=load(path,tuple((path/k).stat().st_mtime_ns for k in files))
    seed=st.radio("优化器种子",list(summary["pairs"]),horizontal=True,key="p81-seed")
    groups=overview(summary,seed)
    a,b=st.columns([2,3])
    arm=a.radio("实验组",list(groups),format_func=lambda k:f"{k} · {GROUP[k]}",horizontal=True,index=1,key="p81-arm")
    gen=b.radio("截止代",range(9),format_func=lambda i:f"G{i}",horizontal=True,index=8,key="p81-gen")
    details(summary,seed,groups,gen)
    st.subheader(f"真实谱系 · {seed} · {arm} · G{gen}")
    inspect(groups[arm],plans,seed+"-"+arm,gen,PATTERNS)
