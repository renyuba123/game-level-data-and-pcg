"""Views for the archived V1 diagnostic and bounded two-step edit trial."""

import plotly.graph_objects as go
import streamlit as st

from full_pcg.common import read
from full_pcg.viewer.figures import draw_layout, styled


V1 = 'phase6_pcgrl_two_step_v1'


def maps(left, right, scale, labels):
    a, b = left['bounds'], right['bounds']
    extent = [scale*min(a[0], b[0])-1, scale*min(a[1], b[1])-1,
              scale*max(a[2], b[2])+1, scale*max(a[3], b[3])+1]
    for i, (column, layout, label) in enumerate(zip(st.columns(2), (left, right), labels, strict=True)):
        column.markdown(f'**{label}**')
        column.plotly_chart(draw_layout(layout, scale, extent, reference=left, highlight=i == 1),
                            width='stretch', key=f'phase68-map-{i}', config={'scrollZoom': True})


def diagnostic(root):
    data = read(root/'reward_correlation.json')
    states = read(root/'state_coverage.json')
    actions = read(root/'action_coverage.json')
    stop = read(root/'termination_analysis.json')['paths']
    st.image(str(root/'reward_diagnostic.png'))
    cohorts = [('V1 测试终点（势差）', data['v1_terminals']), ('V1 测试终点（净回报）', data['v1_terminals_net_reward']),
               ('6.3 同亲代编辑（势差）', data['secondary']['phase6_paired_edits_measured_v1']),
               ('6.4 Bandit 实测（势差）', data['secondary']['phase6_contextual_bandit_v1'])]
    st.dataframe([{'样本': label, '有效 HV 样本': row['delta_hv']['n'],
                   'Pearson': row['delta_hv']['pearson'], 'Spearman': row['delta_hv']['spearman']}
                  for label, row in cohorts], hide_index=True, width='stretch')
    st.caption(f"{states['aliased_states']}/{states['unique_states']} 个 V1 状态合并了多个布局。"
               f"测试的 {states['test_states']} 个状态中有 {states['test_states_seen']} 个见于训练。")
    st.dataframe([{'划分': split, '可用': stats['statuses'].get('OFFERED', 0),
                   '几何无效': stats['statuses'].get('INVALID', 0), '操作目标对': stats['distinct_targets'],
                   '重复布局': stats['repeat_layout_offers']} for split, stats in actions.items()],
                 hide_index=True, width='stretch')
    st.dataframe([{'Seed': row['seed'], '停止决策': row['decision'], '仍可合法编辑': len(row['candidates']),
                   '已有真实证据': sum(c['measured_increment'] is not None for c in row['candidates'])}
                  for row in stop], hide_index=True, width='stretch')
    cases = [row for row in data['counterexamples'] if row['hv_difference'] < 0]
    if cases:
        key = st.selectbox('代理排序反例', range(len(cases)), format_func=lambda i: f"Seed {cases[i]['seed']} · 案例 {i+1}")
        a, b = (cases[key][name] for name in ('lower_proxy', 'higher_proxy'))
        layouts = [read(root.parent/V1/'layouts'/f"{item['after']}.json") for item in (a, b)]
        maps(*layouts, 1.5, [f"{row['action']} · 真实 HV {row['delta_hv']:+.5f}" for row in (a, b)])


def tree_figure(nodes, selected):
    pos = {}
    for node in nodes:
        idx = [int(i)-1 for i in node['id'].split('.')[1:]]
        if len(idx) == 2:
            x = 2*idx[0]+idx[1]
        elif len(idx) == 1:
            x = .5+2*idx[0]
        else:
            x = 1.5
        pos[node['id']] = (x, -node['depth'])
    x, y = [], []
    for row in nodes:
        parent = row['parent_id']
        if parent:
            a, b = pos[parent], pos[row['id']]
            x.extend((a[0], b[0], None))
            y.extend((a[1], b[1], None))
    fig = go.Figure(go.Scatter(x=x, y=y, mode='lines', line={'color': '#a5b4bf'}, hoverinfo='skip', showlegend=False))
    msg = [(f"{row['marginal_hv']:.5f}" if row['marginal_hv'] is not None else '无可比 HV') for row in nodes]
    fig.add_scatter(x=[pos[r['id']][0] for r in nodes], y=[pos[r['id']][1] for r in nodes], mode='markers+text',
                    text=[f"{r['id']}<br>{v}" for r, v in zip(nodes, msg)], textposition='top center',
                    marker={'size':[21 if r['id']==selected else 15 for r in nodes],
                            'color':['#22717f' if r['status']=='COMPLETE_DRAFT' else '#8795a1' for r in nodes]},
                    customdata=[[r['status'], (r.get('action') or ['初始亲代'])[0]] for r in nodes],
                    hovertemplate='%{text}<br>%{customdata[1]}<br>%{customdata[0]}<extra></extra>', showlegend=False)
    return styled(fig, 345).update_xaxes(visible=False, range=[-.6, 3.6]).update_yaxes(visible=False, range=[-2.25, .65])


def edit_tree(root):
    result = read(root/'edit_tree.json')
    data = result['root_summary']
    st.caption(f"{data['improved_roots']}/8 个亲代的最佳两步超过最佳单步。"
               f"按全部亲代计算的额外实测 HV 为 {data['mean_extra_hv_per_enrolled_root']:+.5f}。"
               '这些结果是该有限树上全部节点实测后的上界。')
    st.caption('多步价值初筛通过。' if data['passed'] else '多步价值初筛未通过。')
    st.dataframe([{'亲代': row['root'], '最佳单步 HV': row['best_single_hv'], '最佳两步 HV': row['best_two_hv'],
                   '实测额外 HV': row['signed_extra_hv'], '非贪心组合有效': row['meaningful_non_greedy']}
                  for row in data['roots']], hide_index=True, width='stretch')
    parents = {n['id']: n['seed'] for n in result['nodes'] if n['depth'] == 0}
    known = next((r['root'] for r in data['roots'] if r['signed_extra_hv'] is not None), next(iter(parents)))
    root_id = st.selectbox('两步树亲代', list(parents), index=list(parents).index(known),
                           format_func=lambda key: f'{key} · Seed {parents[key]}')
    nodes = [n for n in result['nodes'] if n['root_id'] == root_id]
    by_id = {n['id']: n for n in nodes}
    active = st.selectbox('实测节点', list(by_id), format_func=lambda n:n+' · '+(by_id[n].get('action') or ['初始亲代'])[0])
    st.plotly_chart(tree_figure(nodes, active), width='stretch')
    row = by_id[active]
    start = by_id[row['parent_id'] or root_id]
    labels = ('上一节点 '+start['id'], '当前节点 '+active)
    layouts = [read(root/'packages'/n['layout_hash']/f"{n['seed']}.json")['layout'] for n in (start, row)]
    maps(*layouts, read(root/'config_snapshot.json')['layout_scale'], labels)
    st.dataframe([{'S': row['scores']['S'], 'F': row['scores']['F'], 'P': row['scores']['P'], 'D': row['scores']['D'],
                   'Q': row['Q'], '实测状态': row['status'], '胜': row['outcomes'].get('victory', 0),
                   '死': row['outcomes'].get('death', 0), '超时': row['outcomes'].get('timeout', 0)}],
                 hide_index=True, width='stretch')
