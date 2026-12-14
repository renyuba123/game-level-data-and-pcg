"""Read-only Phase 7.3 comparison, shared with the existing multiscale workspace."""
from types import SimpleNamespace

import plotly.graph_objects as go
import streamlit as st

from full_pcg.phase73_bundle import check
from .coarse import LABEL
from .figures import styled, draw_layout
from .lineage import branch_positions, lineage_route, thumbnail, ROW
from .multiscale_archive import OPERATORS
from .multiscale_maps import map_comparison, common_extent, PLOT_CONFIG

GROUP = {"A":"固定局部", "B":"固定混合", "C":"由粗到细"}
COLORS = {"A":"#52697a","B":"#b65625","C":"#00786d"}
SCALE = {"initial":"初始","large":"大","medium":"中","small":"小"}
PALETTE = dict(initial="#708196", large="#9a52a4", medium="#bc530d", small="#087b77")
SYMBOL = dict(COMPLETE_DRAFT="", INVALID="×", MECHANISM_INVALID="!", UNCERTAIN="?")
OPS = {**OPERATORS, **LABEL, "initial":"初始布局", None:"未执行"}


@st.cache_data(max_entries=2,show_spinner=False)
def load(path, stamps):
    return check(path)


def status(r):
    issue = r.get("detail",{}).get("status")
    return {"duplicate":"重复","ancestor_duplicate":"祖先重复","unavailable":"不可用"}.get(
        issue,dict(COMPLETE_DRAFT="完整",INVALID="几何失败",UNCERTAIN="缺证",MECHANISM_INVALID="机制拒绝")[r["status"]])


def amount(value):
    return "—" if value is None else f"{value:.2f}"


def curve(groups, hv):
    fig = go.Figure()
    for arm,g in groups.items():
        ys = [j['cumulative_hv'] if hv else j['complete']/8 for j in g['generations']]
        fig.add_scatter(x=list(range(4)),y=ys,name=arm+" "+GROUP[arm],mode="lines+markers",
                        line=dict(color=COLORS[arm],width=3),marker_size=8)
    styled(fig,280).update_layout(hovermode="x unified",margin=dict(t=12,b=66))
    fig.update_xaxes(tickprefix="G",dtick=1)
    fig.update_yaxes(tickformat=".4f" if hv else ".0%",range=None if hv else [0,1.06])
    return fig


def overview(summary):
    groups = summary['groups']
    for col,(arm,g) in zip(st.columns(3),groups.items()):
        last=g['generations'][-1]
        with col.container(border=True):
            st.metric(f"{arm} · {GROUP[arm]}　G3 累计 HV", f"{last['cumulative_hv']:.5f}",
                      f"{g['net_hv']:+.5f} 较 G0")
            st.caption(f"完整 {g['complete']}/24　·　前沿 {len(last['front'])}　·　最佳 Q {g['distribution']['Q']['max']:.2f}")
    for col,hv in zip(st.columns(2),(True,False)):
        with col:
            st.markdown("**累计四轴覆盖 · HV**" if hv else "**本代完整评分率 · 含 G0**")
            st.plotly_chart(curve(groups,hv),width="stretch",key=f"p74-hv-{hv}")
    st.caption("相同 8 张起点图 · 各 24 次请求 · 1 个优化器种子。Q 只作展示。C 组去掉 C-3-00 后 HV 为 0.17185，单条支线对本次结果影响较大。")
    with st.expander("四维 Pareto 前沿投影与逐代数据"):
        left,right=st.columns(2)
        x=left.selectbox("横轴",list("SFPD"),key="p74-x")
        y=right.selectbox("纵轴",[k for k in "FPSD" if k!=x],key="p74-y")
        fig=go.Figure()
        rows=[]
        for i,(a,g) in enumerate(groups.items()):
            ids=g['generations'][-1]['front']
            fig.add_scatter(x=[g['nodes'][k]['scores'][x] for k in ids],y=[g['nodes'][k]['scores'][y] for k in ids],
                            mode="markers",text=ids,name=a+" "+GROUP[a], marker=dict(color=COLORS[a],
                            symbol=["circle-open","diamond-open","cross"][i],size=16-i*3,line_width=2))
            for j in g['generations']:
                d=j['generation_diversity']
                rows.append(dict(组=a,代=j['generation'],HV=j['cumulative_hv'],新增=j['delta'],有效=j['valid'],
                                 完整=j['complete'],同构类=d['topologies'],平均外形差=d['mean_aligned_xor'],
                                 前沿同构类=j['pareto_diversity']['topologies'],前沿=" · ".join(j['front'])))
        st.plotly_chart(styled(fig,340).update_xaxes(title=x).update_yaxes(title=y),key="p74-front")
        st.dataframe(rows,hide_index=True)
    with st.expander("计算成本、算子贡献与冻结配置"):
        st.dataframe([dict(组=a,有效=g['valid'],实算=g['fresh'],缓存=g['valid']-g['fresh'],
                       Godot=g['actual']['godot'],DepthmapX=g['actual']['depthmap'],
                       战斗秒=g['actual']['godot_s'],空间秒=g['actual']['depthmap_s'],
                       每请求新增HV=g['hv_per_request']) for a,g in groups.items()],hide_index=True)
        st.caption("同代重合覆盖依请求顺序归因。未完整包括无效、机制拒绝和缺证。")
        st.dataframe([dict(组=a,算子=OPS.get(k,k),请求=v['count'],有效=v['valid'],完整=v['complete'],
                          未完整比例=round(1-v['complete']/v['count'],3),新增HV=v['hv'],前沿=v['final'])
                     for a,g in groups.items() for k,v in g['operators'].items()],hide_index=True)
        st.caption("原配置 configs/phase73_search.json · 以下为 phase73_coarse_v1 的只读登记快照")
        st.json({k:summary[k] for k in ('config','schedule','ledger','registration')},expanded=False)


def pedigree(g,plans,gen,active):
    nodes = g['nodes']
    batches=[SimpleNamespace(requests=[i for i,r in nodes.items() if r['gen']==j]) for j in range(gen+1)]
    coords,_=branch_positions(batches,{k:dict(born=r['gen'],parents=r['parents']) for k,r in nodes.items()},gen)
    boxes={i:(x-.55,y-.78,x+.55,y+.56) for i,(x,y) in coords.items()}
    path = nodes[active]['chain'] if active else []
    final = g['generations'][-1]['front']
    fig=go.Figure()
    for i,(x,y) in coords.items():
        if not nodes[i]['parents']:
            continue
        parent=nodes[i]['parents'][0]
        px,py=coords[parent]
        route=lineage_route((px,py-.78),(x,y+.56),[b for k,b in boxes.items() if k not in (parent,i)])
        xx,yy=zip(*route)
        fig.add_scatter(x=xx,y=yy,mode="lines",hoverinfo="skip",
                        line=dict(width=3 if i in path else 1,color="#162d46" if i in path else "#b3bdc9"))
    tooltips=[]
    for i,(x,y) in coords.items():
        r=nodes[i]
        shade=PALETTE[r['scale']]
        if r['layout_hash']:
            fig.add_layout_image(source=thumbnail(plans[r['layout_hash']],"square"),xref="x",yref="y",
                                 x=x,y=y,xanchor="center",yanchor="middle",sizex=.86,sizey=.84,layer="below")
        fig.add_shape(type="rect",x0=x-.48,y0=y-.46,x1=x+.48,y1=y+.46,layer="below",
                      line=dict(color=shade,width=4 if i==active else 1.7))
        mark=SYMBOL[r['status']]
        if r.get('detail',{}).get('status') in ('duplicate','ancestor_duplicate','unavailable'):
            mark="≡" if status(r)!="不可用" else "–"
        if mark:
            fig.add_annotation(x=x+.36 if r['layout_hash'] else x,y=y+.36 if r['layout_hash'] else y,
                               text=f"<b>{mark}</b>",font=dict(color="#b62729",size=18),showarrow=False)
        label=i.replace("initial-","G0-")
        fig.add_annotation(x=x,y=y-.63,text=("◆ " if i in final else "")+label,
                           font=dict(color=shade,size=11),showarrow=False)
        tooltips.append(f"{i} · {status(r)}<br>{OPS[r['operator']]} · Q {amount(r.get('Q'))}")
    xs,ys=zip(*coords.values())
    fig.add_scatter(x=xs,y=ys,customdata=list(coords),text=tooltips,mode="markers",
                    marker=dict(size=48,symbol="square",color="rgba(0,0,0,0.005)"),
                    hovertemplate="%{text}<extra></extra>")
    styled(fig,150+gen*118).update_layout(showlegend=False,clickmode="event+select",dragmode=False,
                                         margin=dict(l=36,r=12,t=4,b=4))
    fig.update_xaxes(visible=False,range=[min(xs)-.72,max(xs)+.72],fixedrange=True)
    fig.update_yaxes(range=[min(ys)-.98,1],tickvals=[-i*ROW for i in range(gen+1)],
                     ticktext=[f"G{i}" for i in range(gen+1)],fixedrange=True,zeroline=False)
    return fig


def inspect(g,plans,arm,gen,patterns=None):
    nodes=g['nodes']
    row=g['generations'][gen]
    scopes={"累计档案":[k for k,r in nodes.items() if r["gen"]<=gen],
            "本代请求":[k for k,r in nodes.items() if r["gen"]==gen],
            "当前种群":row['survivors'],"累计 Pareto":row['front'],"当代 Pareto":row['current']}
    suffix=st.selectbox("实际编辑序列 · 匹配末尾连续父边",patterns,format_func=patterns.get,
                        key="p81-pattern") if patterns else ""
    a,b,c=st.columns([2,1,2])
    scope=a.selectbox("候选范围",list(scopes),key="p74-scope")
    scale=b.selectbox("变异尺度",["全部",*SCALE.values()],key="p74-scale")
    choices=[i for i in scopes[scope] if nodes[i].get("pattern","").endswith(suffix)
             and scale in ("全部",SCALE[nodes[i]['scale']])]
    key=f"p74-{arm}-{gen}"
    graph=key+"-plot"
    def pick():
        for p in reversed(st.session_state[graph]['selection']['points']):
            k=p.get('customdata')
            if isinstance(k,str) and k in scopes["累计档案"]:
                st.session_state['p74-scope']="累计档案"
                st.session_state['p74-scale']="全部"
                if patterns:
                    st.session_state["p81-pattern"]=""
                st.session_state[key]=k
                break
    if choices and st.session_state.get(key) not in choices:
        eligible=[i for i in choices if nodes[i]['eligible']]
        st.session_state[key]=max(eligible,key=lambda i:nodes[i]['Q']) if eligible else choices[0]
    selected=c.selectbox("查看个体",choices,key=key) if choices else None
    st.markdown("点击节点查看直接亲代　:violet[■ 大尺度]　:orange[■ 中尺度]　:green[■ 小尺度]　◆ 最终前沿　× 无效　! 机制拒绝　? 缺证　≡ 重复　– 不可用")
    st.plotly_chart(pedigree(g,plans,gen,selected),key=graph,on_select=pick,selection_mode="points",
                    width="stretch",config=dict(displayModeBar=False))
    if not selected:
        st.info("当前筛选没有候选，点击上方任一节点可返回累计档案。")
        return
    r=nodes[selected]
    st.subheader(f"布局证据 · {selected}")
    st.markdown(f"**{OPS[r['operator']]}**　·　{status(r)}　·　G{gen} 累计前沿"
                +("已入选" if selected in row['front'] else "未入选"))
    st.caption("血缘　"+" → ".join(r['chain'])+"　｜　"+("G0 来源 "+r['source_id'] if not r['gen'] else
               f"出生 G{r['gen']} · {r['detail']['attempts']} 次几何尝试"))
    for col,k in zip(st.columns(5),"SFPDQ"):
        value=r.get('Q') if k=='Q' else (r.get('scores') or {}).get(k)
        delta=r.get("delta",{}).get(k)
        col.metric(k,amount(value),None if delta is None else f"{delta:+.2f}")
    if not r['eligible']:
        st.warning({"INVALID":"没有合法子代平面，保留失败槽位。","MECHANISM_INVALID":"原运动检查未通过，不计分，不参与选择。",
                    "UNCERTAIN":"证据不足，缺失指标不补零。"}[r['status']])
    layout=plans.get(r.get('layout_hash'))
    if layout and r['parents']:
        parent=r['parents'][0]
        diff=r['geometry']
        st.caption(f"对齐外形差 {diff['aligned_xor']:.2%}　·　邻接边增删 {diff['edge_edits']}　·　"
                   f"环路变化 {diff['cycle_delta']:+d}　·　"+("同构" if diff['isomorphic'] else "非同构"))
        map_comparison(plans[nodes[parent]['layout_hash']],layout,parent,selected,"p74-pair",scale=1.5)
    elif layout:
        st.plotly_chart(draw_layout(layout,1.5,common_extent(layout,layout,1.5)),key="p74-root",config=PLOT_CONFIG)
    st.dataframe([dict(节点=i,算子=OPS[nodes[i]['operator']],状态=status(nodes[i]),
                       **{k:amount((nodes[i].get("scores") or {}).get(k)) for k in "SFPD"},
                       Q=amount(nodes[i].get("Q")),**{"Δ"+k:f"{v:+.2f}" for k,v in nodes[i].get("delta",{}).items()})
                 for i in r['chain']],hide_index=True)
    if patterns and r["gen"]:
        st.caption("实际编辑 "+r["pattern"]+"　·　出生边际 HV "+f"{r['marginal_hv']:.6f}"+
                   "　·　直接后继请求 "+str(r['future']['direct'])+
                   "　·　G8 独占 HV "+f"{g['sensitivity']['exclusive'].get(selected,0.):.6f}")
    with st.expander("原始请求、失败原因与证书"):
        st.json(r,expanded=1)


def evolution(archive):
    path=archive.geometry.parents[1]/'runs/phase73_coarse_v1'
    files=['summary.json','registration.json','generations.json.gz','plans.json.gz',
           *[f"verified_{a}.json" for a in GROUP]]
    summary,plans=load(path,tuple((path/name).stat().st_mtime_ns for name in files))
    overview(summary)
    st.subheader("逐代谱系")
    left,right=st.columns([3,2])
    arm=left.radio("实验组",list(GROUP),format_func=lambda k:f"{k} · {GROUP[k]}",
                   horizontal=True,index=2,key="p74-arm")
    gen=right.radio("截止代",range(4),format_func=lambda i:f"G{i}",horizontal=True,index=3,key="p74-gen")
    inspect(summary["groups"][arm],plans,arm,gen)
