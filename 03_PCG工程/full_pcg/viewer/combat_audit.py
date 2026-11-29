"""Display Phase 6.8.2b light evidence without requiring a simulator."""

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from full_pcg.common import read
from full_pcg.viewer.figures import styled
from full_pcg.viewer.phase68 import maps


FAILURES = {
    'early_phase1_death': '一阶段 ≤10 秒死亡',
    'later_phase1_death': '一阶段 >10 秒死亡',
    'phase2_death': '二阶段死亡',
    'timeout_no_tail_damage': '超时 · 最后 30 秒无 Boss 伤害',
    'timeout_with_tail_damage': '超时 · 最后 30 秒仍有伤害',
    'victory': '击杀',
}
SIGNALS = {
    'geometry_proxy': 'V1 几何代理',
    'win_rate': '胜率（对照）',
    'damage': '终局 Boss 伤害',
    'timely_two_phase': '两阶段与时效',
    'pickup_followthrough': '两阶段与取弹接战',
}
NODE_FIELDS = {'node': '节点', 'status': '档案状态', 'victory': '胜', 'death': '死', 'timeout': '超时',
               'split': '分裂局', 'phase2_hit': '二阶段命中局', 'median_boss_hp_end': '终局 Boss HP 中位数',
               'opening_stall_1s_cases': '开局位移停滞局', 'missing': '原评分缺项'}


def matrix(nodes):
    labels = list('SFPDQ')
    present = nodes[labels].notna().to_numpy()
    fig = go.Figure(go.Heatmap(x=labels, y=nodes['node'], z=present.astype(int),
                               text=nodes[labels].map(lambda v: f'{v:.2f}' if pd.notna(v) else '缺证').to_numpy(),
                               texttemplate='%{text}', hovertemplate='%{y} · %{x}<br>%{text}<extra></extra>',
                               colorscale=[[0, '#eed8d2'], [1, '#badcd5']], zmin=0, zmax=1, showscale=False))
    styled(fig, max(290, 22*len(nodes))).update_yaxes(autorange='reversed').update_xaxes(side='top')
    return fig


def by_root(nodes, battles):
    rows = []
    for root, group in nodes.groupby('root', sort=False):
        missing = group[group['status'] == 'UNCERTAIN']
        reasons = missing['route_evidence_status'].value_counts()
        episode_count = battles[battles['root'] == root]['failure_pattern'].value_counts()
        rows.append({'亲代': root, '缺证节点': len(missing), '零胜缺证': reasons.get('no_victory', 0),
                     '仅一胜缺证': reasons.get('one_victory', 0), '其他缺证': reasons.get('other_route_gap', 0),
                     **{label: episode_count.get(k, 0) for k,label in FAILURES.items()}})
    st.dataframe(rows, hide_index=True, width='stretch')
    counts = battles.groupby(['root', 'failure_pattern']).size().unstack(fill_value=0)
    fig = go.Figure()
    for key, color in zip(FAILURES, ['#b84942', '#df806a', '#edaa7b', '#71849c', '#adbfce', '#238274'], strict=True):
        fig.add_bar(x=counts.index, y=counts[key] if key in counts else [0]*len(counts), name=FAILURES[key],
                    marker_color=color, hovertemplate='%{x} · %{y} 局')
    styled(fig, 330).update_layout(barmode='stack').update_yaxes(title='局数')
    st.plotly_chart(fig, width='stretch')


def paired_cases(root, summary, nodes, battles, edges):
    left, right = st.columns(2)
    family = left.selectbox('亲代范围', ['全部', *edges['root'].unique()])
    change = right.selectbox('结果变化', ['全部', '胜局增加', '胜局减少', '评分从缺失转为完整'])
    shown = edges if family == '全部' else edges[edges['root'] == family]
    if change == '胜局增加':
        shown = shown[shown['delta_victory'] > 0]
    elif change == '胜局减少':
        shown = shown[shown['delta_victory'] < 0]
    elif change == '评分从缺失转为完整':
        shown = shown[(shown['before_status'] == 'UNCERTAIN') & (shown['after_status'] == 'COMPLETE_DRAFT')]
    if shown.empty:
        st.info('此筛选范围无匹配转移。')
        return
    st.dataframe(shown[['parent','child','operation','targets','delta_victory','delta_split',
                        'delta_boss_hp_end','delta_proxy','delta_root_marginal_hv']].rename(columns={
                            'parent':'父节点','child':'子节点','operation':'操作','targets':'目标区域',
                            'delta_victory':'胜局变化','delta_split':'分裂局变化','delta_boss_hp_end':'终局 Boss HP 中位数变化',
                            'delta_proxy':'V1 代理变化','delta_root_marginal_hv':'同根边际 HV 变化'}),
                 hide_index=True, width='stretch')
    indexed = shown.set_index('child')
    default = 'root-07.1.2'
    if change != '全部':
        default = shown.sort_values('delta_victory', ascending=change != '胜局增加').iloc[0]['child']
    ids = list(indexed.index)
    selected = st.selectbox('父子对照', ids, index=ids.index(default) if default in ids else 0,
                            format_func=lambda i: f"{indexed.at[i,'parent']} → {i} · {indexed.at[i,'operation']}")
    row = indexed.loc[selected]
    a, b = (nodes.set_index('node').loc[key] for key in (row['parent'], selected))
    st.caption(f"胜 {a['victory']} → {b['victory']} / 12 · 分裂 {a['split']} → {b['split']} / 12 · "
               f"二阶段命中 {a['phase2_hit']} → {b['phase2_hit']} / 12")
    archive = root.parent/summary['source']
    paths = [archive/'packages'/n['layout_hash']/f"{n['seed']}.json" for n in (a,b)]
    if all(p.is_file() for p in paths):
        maps(*(read(p)['layout'] for p in paths), summary['map_scale'], [f"父代 {row['parent']}", f"子代 {selected}"])
    else:
        st.caption('本地实测布局包未安装。以下仍可展开已认证的父子指标与战斗摘录。')
    pair = json.loads(row['matched_case_changes'])
    st.dataframe([{'同一场景': item['case'], '父代': item['from'], '子代': item['to'], '终局 Boss HP 变化': item['hp_delta'],
                   '离开走廊时间（秒）': item['off_hall'], '首个补给区域': item['pickup_room'],
                   '首个补给时间（秒）': item['pickup'], '取弹到命中（秒）': item['hit_after_pickup']}
                  for item in pair], hide_index=True, width='stretch')
    with st.expander('空间与机制记录'):
        st.json({k:json.loads(row[k]) for k in ('rooms_removed','rooms_added','rooms_reshaped','adjacency_removed',
                                               'adjacency_added','target_portals_before','target_portals_after','by_policy')})
        st.dataframe(battles[battles['node'].isin([row['parent'], selected])][
            ['node','case','result','death_attacker','death_room_by_polygon','max_move_stall_s','ammo_end','phase2_hits']],
            hide_index=True, width='stretch')


def rewards(nodes, edges, content):
    records = content['validation']['results']
    st.caption('第一层只诊断战斗进展。第二层只使用已有完整四轴和 Pareto HV。下面的相关来自同批病例的离线回算。')
    st.dataframe([{'反馈': SIGNALS[k], '缺证组不同取值': r['distinct_incomplete_values'],
                   '四轴完整性 AUC': r['complete_auc'],
                   '扰动两半 Spearman': (r['scenario_half_stability'] or {}).get('spearman'),
                   '转移 ΔHV Spearman': r['edge_relation_signed_root_hv']['spearman'],
                   '可比转移数': r['edge_relation_signed_root_hv']['n'],
                   '去掉策略后方向反转': {p:v['sign_reversals'] for p,v in r['leave_one_policy_out'].items()}}
                  for k,r in records.items()], hide_index=True, width='stretch')
    signal = st.selectbox('反馈信号', list(SIGNALS), index=3, format_func=SIGNALS.get)
    target = st.selectbox('对照指标', ['父子 ΔHV', 'S', 'F', 'P', 'D', 'Q'])
    if target == '父子 ΔHV':
        view = edges.dropna(subset=['delta_root_marginal_hv'])
        x, y, label = [json.loads(v)[signal] for v in view['delta_feedback']], view['delta_root_marginal_hv'], view['child']
    else:
        view = nodes.dropna(subset=[target])
        key = signal if signal == 'geometry_proxy' else 'feedback_'+signal
        x, y, label = view[key], view[target], view['node']
    st.plotly_chart(styled(go.Figure(go.Scatter(x=x, y=y, mode='markers', text=label,
        marker={'color':'#177b72','size':8}, hovertemplate='%{text}<br>%{x:.4f} · %{y:.4f}<extra></extra>')), 340)
        .update_xaxes(title=('父子差值 · ' if target == '父子 ΔHV' else '')+SIGNALS[signal]).update_yaxes(title=target), width='stretch')


def render(root):
    summary = read(root/'audit_summary.json')
    nodes, battles, edges = (pd.read_csv(root/name) for name in
        ('node_evidence_audit.csv','battle_failure_analysis.csv','parent_child_analysis.csv'))
    st.caption(f"{len(nodes)} 张实测布局 · {len(battles)} 局 Godot · {len(edges)} 条配对编辑")
    evidence, pairs, feedback = st.tabs(['评分完整性与失败', '父子战斗变化', '离线反馈'])
    with evidence:
        family = st.selectbox('完整性范围', ['全部节点', *nodes['root'].unique()])
        shown = nodes if family == '全部节点' else nodes[nodes['root'] == family]
        st.plotly_chart(matrix(shown), width='stretch', key='phase68-audit-completeness')
        by_root(nodes, battles)
        st.dataframe(shown[shown['status'] == 'UNCERTAIN'][list(NODE_FIELDS)].rename(columns=NODE_FIELDS),
                     hide_index=True, width='stretch')
    with pairs:
        paired_cases(root, summary, nodes, battles, edges)
    with feedback:
        rewards(nodes, edges, read(root/'reward_candidates.json'))
