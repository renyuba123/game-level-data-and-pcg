"""Compare the nine certified historical and nav3 battles in the Viewer."""

import json

import plotly.graph_objects as go
import streamlit as st

from full_pcg.common import read
from full_pcg.viewer.figures import draw_layout, styled


VERSION = {'historical': '历史版', 'nav3': 'nav3'}
OUTCOME = {'victory': '击杀', 'death': '死亡', 'timeout': '超时'}
EVENT = {'spawn':'出生', 'smash_start':'开始撞门', 'portal_open':'门打开', 'squeeze_start':'开始挤身',
         'squeeze_end':'挤身放行', 'vault_start':'开始翻越', 'vault_end':'翻越完成', 'vault_blocked':'翻越受阻',
         'shot':'射击', 'hit':'命中', 'split':'进入第二阶段', 'pickup_start':'开始取弹', 'pickup_end':'取弹完成',
         'attack_warning':'攻击预警', 'grab':'抓取', **OUTCOME}
SCORE_AXES = ('S', 'F', 'P', 'D')


def map_with_track(layout, factor, episode, end):
    a, b, c, d = layout['bounds']
    fig = draw_layout(layout, factor, (a*factor-1, b*factor-1, c*factor+1, d*factor+1))
    frames = [frame for frame in episode['trajectory'] if frame['t'] <= end+1e-7]
    for role, label, color in [('player', '玩家', '#0a7664'), ('boss', '大型 Boss', '#a34836')]:
        fig.add_scatter(x=[frame[role][0] for frame in frames], y=[frame[role][1] for frame in frames],
                        customdata=[frame['t'] for frame in frames], name=label, mode='lines',
                        line={'color':color,'width':2.6}, hovertemplate='%{fullData.name} · %{customdata:.2f} 秒<extra></extra>')
        if frames:
            x,z = frames[-1][role]
            fig.add_scatter(x=[x],y=[z],mode='markers',marker={'color':color,'size':8},showlegend=False,hoverinfo='skip')
    return fig


def health(pair):
    fig = go.Figure()
    for version,color in [('historical','#355f91'),('nav3','#a34836')]:
        samples = pair[version]['boss_hp']
        fig.add_scatter(x=[p[0] for p in samples],y=[p[1] for p in samples],name=VERSION[version],mode='lines',
                        line={'shape':'hv','width':2.4,'color':color})
    return styled(fig, 340).update_xaxes(title='时间（秒）').update_yaxes(title='大型 Boss HP',rangemode='tozero')


def render(root, summary_name='pair_evidence.json'):
    summary = read(root/summary_name)
    view = read(root/'viewer.json')
    results = {pair['id']:pair for pair in summary['pairs']}
    st.subheader('新版与历史版完整战斗')
    st.caption(f"{summary['nav3_battles']} 局新版 · {summary['historical_battles_reused']} 局认证历史对照 · 60 Hz")
    st.dataframe([{'地图':m['node'], '版本':VERSION[v], '击杀':m[v]['outcomes'].get('victory',0),
                   '死亡':m[v]['outcomes'].get('death',0),'超时':m[v]['outcomes'].get('timeout',0),
                   '第二阶段':m[v]['phase2'], 'Boss 过门次数':m[v]['boss_crossings'],
                   '停滞秒':round(m[v]['stall_s'],2),'振荡秒':round(m[v]['oscillation_s'],2)}
                  for m in summary['maps'] for v in VERSION],hide_index=True,width='stretch')
    maps = st.columns(2)
    node = maps[0].selectbox('地图', list(view['layouts']), key='nav3-map')
    available = {p['case']:p for p in view['pairs'] if p['node'] == node}
    case = maps[1].selectbox('历史策略与扰动', list(available), key='nav3-policy')
    pair = available[case]
    metrics = results[pair['id']]
    render_episode(view['layouts'][node], view['layout_scale'], pair, metrics, pair['id'])


def render_episode(layout, scale, pair, metrics, label):
    st.dataframe([{'版本':VERSION[v], '终局':OUTCOME[row['result']], '时间（秒）':round(row['duration_s'],2),
                   '大型 Boss 剩余 HP':row['boss_hp_end'], '阶段':row['end_phase'], '玩家 HP':row['player_hp_end'],
                   'Boss 移动（米）':round(row['boss_travel_m'],2), '有效逼近（米）':round(row['boss_positive_closure_m'],2),
                   'Boss 过门':len(row['door_crossings']['boss']),
                   '门态疑点':len(row['door_violations']), '停滞秒':round(row['stall_s'],2), '振荡秒':round(row['oscillation_s'],2)}
                  for v in VERSION for row in [metrics[v]]],hide_index=True,width='stretch')
    st.plotly_chart(health(pair),width='stretch',key=f'nav3-hp-{label}')
    maximum = max(metrics[v]['duration_s'] for v in VERSION)
    end = st.slider('轨迹显示至（秒）', 0.0, maximum, maximum, step=.1, key=f'nav3-time-{label}')
    st.caption('轨迹以每秒 4 个采样点显示，并保留事件帧。过门和停滞检查使用完整 60 Hz 数据。')
    for col,version in zip(st.columns(2),VERSION):
        col.markdown(f'**{VERSION[version]}**')
        col.plotly_chart(map_with_track(layout,scale,pair[version],end),
                         width='stretch',config={'scrollZoom':True},key=f'nav3-track-{label}-{version}')
    for version,tab in zip(VERSION,st.tabs([f'{name}事件' for name in VERSION.values()])):
        tab.dataframe([{'时间（秒）':round(e['t'],3),'事件':EVENT.get(e['kind'],e['kind']),
                        '详情':json.dumps(e['data'],ensure_ascii=False)} for e in pair[version]['events']],
                      hide_index=True,width='stretch')
    with st.expander('查看过门与停滞证据'):
        st.json({VERSION[v]:{name:metrics[v][name] for name in ('open_to_cross','door_violations','motion_intervals',
                                                              'new_route_telemetry')} for v in VERSION})


def outcome_counts(counts):
    return '／'.join(str(counts.get(k, 0)) for k in OUTCOME)


def render_scores(comparison, current='nav3'):
    st.subheader('六张布局的完整评价')
    counts = comparison['complete_axes']
    versions = {'historical':'历史版', current:current.upper()}
    st.caption(f"每图 12 局 · 四轴齐全 {counts['historical']}/6 → {counts[current]}/6 · "
               f"新跑 {comparison['new_battles']} 局 · 复用 {current.upper()} "
               f"{comparison[f'reused_{current}_battles']} 局 · DepthmapX 0 次")
    ranks, common = comparison['q_ranks'], comparison['q_ranks_common']
    st.dataframe([
        {'地图':item['node'], '版本':label,
         '击杀／死亡／超时':outcome_counts(row['outcomes']), '进入二阶段':row['phase2'],
         **{axis:row['axes'][axis] for axis in SCORE_AXES}, 'Q':row['Q'],
         '本版本 Q 名次':ranks[version].get(item['node']), '共同样本 Q 名次':common[version].get(item['node']),
         '缺证项':', '.join(row['missing_measurements'])}
        for item in comparison['maps'] for version,label in versions.items() for row in [item[version]]
    ], hide_index=True, width='stretch')
    st.caption('Q 名次只使用符合评分规则的布局。共同样本名次仅比较两版都有 Q 的布局。缺证分数留空。')
    choices = {row['node']:row for row in comparison['maps']}
    selected = st.selectbox('12 局战斗对照地图', list(choices), key=f'{current}-score-map')
    item = choices[selected]
    st.dataframe([
        {'场景':row['case'], '旧结局':OUTCOME[row['historical_result']], '新结局':OUTCOME[row[f'{current}_result']],
         '旧阶段':row['historical_phase'], '新阶段':row[f'{current}_phase'],
         '旧 Boss HP':row['historical_boss_hp'], '新 Boss HP':row[f'{current}_boss_hp'],
         '旧时长（秒）':round(row['historical_duration_s'],2), '新时长（秒）':round(row[f'{current}_duration_s'],2),
         '新 Boss 过门':row[f'{current}_boss_passages'], '新 Boss 停滞（秒）':round(row[f'{current}_stall_s'],2),
         **({'Nav3 配对结局':OUTCOME.get(row.get('nav3_result'))} if current == 'nav4' else {})}
        for row in item['episodes']
    ], hide_index=True, width='stretch')


def render_generalization(root):
    nav4_file = root.with_name('phase68_nav4_evaluation_v1')/'comparison.json'
    comparison = read(nav4_file) if nav4_file.exists() else {}
    if comparison.get('six_layout_evaluation_complete'):
        current, historical = st.tabs(['Nav4 六图评分', 'Nav3 历史诊断'])
        with current:
            render_scores(comparison, 'nav4')
        with historical:
            render_nav3_generalization(root)
        return
    render_nav3_generalization(root)


def render_nav3_generalization(root):
    score_file = root/'score_comparison.json'
    if score_file.exists():
        scoring, generalization = st.tabs(['评分与排序', '泛化配对回放'])
        with scoring:
            render_scores(read(score_file))
        with generalization:
            render(root, 'generalization.json')
        return
    gate = read(root/'generalization.json')
    halt = root/'completion_diagnosis.json'
    if halt.exists():
        stopped, generalization = st.tabs(['补测异常与评分状态', '泛化配对回放'])
        with stopped:
            render_halt(read(halt))
        with generalization:
            render(root, 'generalization.json')
        return
    st.caption('跨布局机制验收通过。完整评分尚未归档。' if gate['mechanism_pilot_passed']
               else '跨布局机制检查发现异常。评分阶段已暂停。')
    render(root, 'generalization.json')


def render_halt(data):
    st.warning(f"在 {data['halt']['id']} 发现持续航点往返，完整评分暂停。")
    st.caption(f"本轮新增 {data['new_battles']}/{data['maximum_new_battles']} 局 · "
               f"复用 Nav3 {data['reused_nav3_battles']} 局 · 历史 {data['historical_battles']} 局")
    st.dataframe([{'地图':row['node'], '历史局数':row['historical_battles'], '复用 Nav3':row['reused'],
                   '新跑 Nav3':row['new_battles'], 'Nav3 证据局数':row['nav3_battles']}
                  for row in data['maps']], hide_index=True, width='stretch')
    case = data['case']
    if case['windows']:
        st.dataframe([{'开始（秒）':round(w['start_s'],3), '结束（秒）':round(w['end_s'],3),
                      '行程（米）':round(w['travel_m'],3), '净位移（米）':round(w['net_m'],3),
                      '路径点数改变次数':w['route_point_count_changes'], '碰撞帧':w['collision_frames']}
                     for w in case['windows']], hide_index=True, width='stretch')
        fig = go.Figure()
        for i,window in enumerate(case['windows'], 1):
            points = window['track']
            fig.add_scatter(x=[p['t']-window['start_s'] for p in points],y=[p['route_length_m'] for p in points],
                            customdata=[p['route_points'] for p in points],mode='lines',name=f'第 {i} 段',
                            hovertemplate='窗口时间 %{x:.3f} 秒<br>路径 %{y:.2f} 米<br>航点 %{customdata}<extra></extra>')
        styled(fig, 265).update_xaxes(title='窗口内时间（秒）').update_yaxes(title='查询路径长度（米）')
        st.plotly_chart(fig,width='stretch',key='nav3-halt-routes')
    view = data['view']
    render_episode(view['layout'], view['layout_scale'], view, case, case['id'])
