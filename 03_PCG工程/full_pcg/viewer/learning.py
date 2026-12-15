"""Read only Phase 6 evidence in the existing evolution Viewer."""

import csv
from importlib import invalidate_caches
from statistics import mean

import plotly.graph_objects as go
import streamlit as st

from full_pcg.common import ROOT, read
from full_pcg.viewer.figures import SCORE_COLORS, draw_layout, styled


LEARNING = ROOT.parent / '04_PCG实验输出' / 'learning'
PAGES = {'接入结果': 'phase6_comparison_v1', '6.2 评分预测': 'phase6_surrogate_offline_v1',
         '6.3 单步编辑': 'phase6_paired_edits_measured_v1', '6.4 算子选择': 'phase6_contextual_bandit_v1',
         '6.5 多步编辑': 'phase6_pcgrl_two_step_v1', '6.8.1 V1 诊断': 'phase68_diagnosis_v1',
         '6.8.2 真实两步树': 'phase68_edit_tree_v1',
         '6.8.2b 战斗可评性审计': 'phase68_combat_feasibility_audit_v1',
         '6.8.2c 固定输入辨因': 'phase68_fixed_input_diagnosis_v1',
         '6.8.2h 新旧导航战斗配对': 'phase68_nav3_battle_pilot_v1',
         '6.8.2i Nav3 泛化与评分': 'phase68_nav3_generalization_v1'}
METHOD_NAMES = {'random': '随机', 'action_mean': '历史动作均值', 'bandit': 'Bandit',
                'random_two_step': '随机多步', 'greedy_two_step': '贪心多步',
                'historical_single_step': '历史均值单步', 'pcgrl': 'PCGRL'}
AXES = tuple('SFPD')


def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def prediction_plot(rows, actual, predicted, hover, axis):
    pair = [r for r in rows if r[actual] and r[predicted]]
    if not pair:
        st.info('此集合没有同时具备实测与预测值的记录。')
        return
    x, y = [float(r[actual]) for r in pair], [float(r[predicted]) for r in pair]
    low, high = min(*x, *y), max(*x, *y)
    fig = go.Figure()
    fig.add_scatter(x=[low, high], y=[low, high], mode='lines', name='实测与预测相等',
                    line={'dash': 'dot', 'color': '#6c7986'}, hoverinfo='skip')
    fig.add_scatter(x=x, y=y, mode='markers', text=[r[hover][:16] for r in pair], name='已实测',
                    marker={'color': SCORE_COLORS[axis], 'opacity': .8, 'size': 8},
                    hovertemplate='%{text}<br>实测 %{x:.2f}<br>预测 %{y:.2f}<extra></extra>')
    st.plotly_chart(styled(fig, 355).update_xaxes(title='实测').update_yaxes(title='模型预测', scaleanchor='x'),
                    width='stretch')


def prediction(root, edits=False):
    meta, rows = read(root / 'metrics.json'), read_rows(root / 'predictions.csv')
    split = st.selectbox('独立数据划分', ('test', 'validation'), format_func=lambda x: {'test': '测试', 'validation': '验证'}[x])
    axis = st.radio('指标', AXES, horizontal=True)
    subset = [row for row in rows if row['split'] == split]
    st.caption('图中只绘出所选目标同时具备预测和实测的记录。下表保留缺失和几何失败。')
    tag = 'delta_' if edits else ''
    prediction_plot(subset, f'{tag}{axis}', f'predicted_{tag}{axis}', 'id' if edits else 'layout_hash', axis)
    if edits:
        st.dataframe([{'提案': r['id'], '状态': r['status'], '实测分差': r[f'delta_{axis}'],
                       '预测分差': r[f'predicted_delta_{axis}'], '下界': r[f'lower_{axis}'], '上界': r[f'upper_{axis}'],
                       '失败原因': r['issue']} for r in subset], hide_index=True, width='stretch')
    else:
        st.dataframe([{'布局': r['layout_hash'][:16], '状态': r['status'], '实测': r[axis],
                       '预测': r[f'predicted_{axis}'], '下界': r[f'lower_{axis}'], '上界': r[f'upper_{axis}']}
                      for r in subset], hide_index=True, width='stretch')
    st.caption('通过接入门槛' if meta['gate']['passed'] else '本轮未通过接入门槛。')


def bandit(root):
    boards = sorted((root / 'rounds').glob('*_outcomes.json'))
    pairs = [(read(path.with_name(path.name.replace('_outcomes', '_decisions'))), read(path)) for path in boards]
    if not pairs:
        st.info('等待首轮实测归档。')
        return
    fig = go.Figure()
    for method in pairs[0][1]['batch_hv']:
        fig.add_scatter(x=[plan['round']+1 for plan, _ in pairs],
                        y=[out['batch_hv'][method] - plan['start_hv'] for plan, out in pairs],
                        mode='lines+markers', name=METHOD_NAMES[method])
    st.plotly_chart(styled(fig, 350).update_xaxes(title='轮次', dtick=1).update_yaxes(title='本轮实测前沿 HV 增量'),
                    width='stretch')
    i = st.selectbox('查看轮次', range(len(pairs)), format_func=lambda n: f'第 {n+1} 轮')
    plan, outcome = pairs[i]
    by_parent = {row['parent']: row['methods'] for row in outcome['outcomes']}
    root_id = st.selectbox('亲代', [row['parent'] for row in plan['registered_choices']])
    row = next(r for r in plan['registered_choices'] if r['parent'] == root_id)
    if row['fallback']:
        st.caption({'single_legal_offer': '预检后只有一个合法提案。', 'no_legal_offer': '当前无合法提案。',
                    'parent_has_no_complete_four_axis_score': '亲代四轴证据不完整。'}[row['fallback']])
    result = by_parent.get(root_id, {})
    if result:
        st.dataframe([{'策略': METHOD_NAMES[method], '算子': choice['arm'], '选择概率': choice['probability'],
                       '实测边际 HV': result[method]['reward'], '实测状态': result[method]['status']}
                      for method, choice in row['decisions'].items()], hide_index=True, width='stretch')
    if row['offers']:
        chosen = {r['id'] for r in result.values()}
        st.dataframe([{'动作': ' / '.join(offer['action'] or []),
                       '可用性': offer['status'], '是否送评': '已实测' if offer['id'] in chosen else '未送评',
                       '预检原因': offer['issue']} for offer in row['offers']], hide_index=True, width='stretch')


def pcgrl(root):
    training = read(root / 'training.json')['episodes']
    fig = go.Figure(go.Scatter(x=[i+1 for i in range(len(training))],
                               y=[mean(r['return'] for r in training[max(0, i-7):i+1]) for i in range(len(training))],
                               mode='lines', name='几何代理回报', line={'color': '#14636a'}))
    st.plotly_chart(styled(fig, 280).update_xaxes(title='训练回合').update_yaxes(title='几何回报 · 近 8 局均值'),
                    width='stretch')
    st.caption('训练曲线来自几何代理。终点标签来自 Godot 与 DepthmapX 认证评分。')
    data, paths = read(root / 'metrics.json'), read(root / 'decisions.json')
    st.dataframe([{'方法': METHOD_NAMES[m], '平均实测边际 HV': stat['mean_hv'],
                   '完整率': stat['complete_rate'], '两步路径数': stat['two_edit_paths']}
                  for m, stat in data['methods'].items()], hide_index=True, width='stretch')
    seeds = list(dict.fromkeys(row['seed'] for row in paths))
    seed = st.selectbox('关卡种子', seeds)
    method = st.selectbox('编辑策略', list(data['methods']), format_func=METHOD_NAMES.__getitem__)
    path = next(row for row in paths if row['seed'] == seed and row['method'] == method)
    result = next(row for row in data['outcomes'] if row['seed'] == seed and row['method'] == method)
    steps = [path['start'], *(row['after'] for row in path['steps'])]
    i = st.slider('编辑步骤', min_value=0, max_value=len(steps)-1, value=len(steps)-1) if len(steps) > 1 else 0
    start, selected = (read(root / 'layouts' / f'{key}.json') for key in (steps[0], steps[i]))
    a, b = start['bounds'], selected['bounds']
    scale = 1.5
    bounds = [scale * min(a[0], b[0])-1, scale * min(a[1], b[1])-1,
              scale * max(a[2], b[2])+1, scale * max(a[3], b[3])+1]
    left, right = st.columns(2)
    for panel, layout, label in [(left, start, '亲代原图'), (right, selected, f'步骤 {i}')]:
        panel.markdown(f'**{label}**')
        panel.plotly_chart(draw_layout(layout, scale, bounds, reference=start, highlight=layout is selected),
                           width='stretch', config={'scrollZoom': True}, key=f'learning-path-{label}')
    step = path['steps'][i-1] if i else None
    if step:
        action = ' / '.join(step['operation']['operation']) if step['operation'] else '结束编辑'
        st.caption(f"{action}  ·  几何回报 {step['proxy_reward']:+.4f}")
    if i == len(steps)-1:
        status = {'COMPLETE_DRAFT': '已实测', 'UNCERTAIN': '已实测 · 证据不足',
                  'INVALID': '已实测 · 未通过检查'}.get(result['status'], result['status'])
        st.caption(f"终点 {status}  ·  实测边际 HV {result['terminal_hv']:.6f}")
        st.dataframe([{'指标': axis, '终点实测分': result['scores'][axis]} for axis in AXES],
                     hide_index=True, width='stretch')


def admission(root):
    data = read(root / 'summary.json')
    states = {'historical_baseline': '当前基线', 'ready_for_G0_G2': '可进入短轮对照',
              'blocked_by_component_gate': '未通过组件门槛'}
    st.dataframe([{'组别': name, '状态': states[row['state']], '未通过': '、'.join(row.get('failed', []))}
                  for name, row in data['comparison_admission'].items()], hide_index=True, width='stretch')
    st.dataframe([{'阶段': phase, 'Godot 对战': row['godot_battles'], 'DepthmapX 调用': row['depthmap_cli']}
                  for phase, row in data['component_budgets'].items()], hide_index=True, width='stretch')
    st.caption('表内分别列出组件试验的实际成本。相同计算预算下的整轮遗传收益尚未测量。')


def render_learning(root=LEARNING):
    page = st.selectbox('学习实验', [k for k, folder in PAGES.items() if (root / folder).is_dir()], key='phase6_page')
    archive = root / PAGES[page]
    try:
        if page == '接入结果':
            admission(archive)
        elif page.startswith(('6.2', '6.3')):
            prediction(archive, edits=page.startswith('6.3'))
        elif page.startswith('6.4'):
            bandit(archive)
        elif page.startswith('6.8'):
            # The service can reload this file while keeping its old package finder.
            invalidate_caches()
            if page.startswith('6.8.2i'):
                from full_pcg.viewer.nav3_battle import render_generalization

                render_generalization(archive)
            elif page.startswith('6.8.2h'):
                from full_pcg.viewer.nav3_battle import render

                render(archive)
            elif page.startswith('6.8.2c'):
                from full_pcg.viewer.fixed_input import render

                render(archive)
            elif page.startswith('6.8.2b'):
                from full_pcg.viewer.combat_audit import render

                render(archive)
            else:
                from full_pcg.viewer.phase68 import diagnostic, edit_tree

                (diagnostic if page.startswith('6.8.1') else edit_tree)(archive)
        else:
            pcgrl(archive)
    except FileNotFoundError:
        st.info('该阶段的结果尚未完整归档。')
