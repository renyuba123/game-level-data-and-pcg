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


def render(root):
    summary = read(root/'pair_evidence.json')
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
    st.dataframe([{'版本':VERSION[v], '终局':OUTCOME[row['result']], '时间（秒）':round(row['duration_s'],2),
                   '大型 Boss 剩余 HP':row['boss_hp_end'], '阶段':row['end_phase'], '玩家 HP':row['player_hp_end'],
                   'Boss 移动（米）':round(row['boss_travel_m'],2), '有效逼近（米）':round(row['boss_positive_closure_m'],2),
                   'Boss 过门':len(row['door_crossings']['boss']),
                   '门态疑点':len(row['door_violations']), '停滞秒':round(row['stall_s'],2), '振荡秒':round(row['oscillation_s'],2)}
                  for v in VERSION for row in [metrics[v]]],hide_index=True,width='stretch')
    st.plotly_chart(health(pair),width='stretch',key='nav3-hp')
    maximum = max(metrics[v]['duration_s'] for v in VERSION)
    end = st.slider('轨迹显示至（秒）', 0.0, maximum, maximum, step=.1, key='nav3-time-'+pair['id'])
    st.caption('轨迹以每秒 4 个采样点显示，并保留事件帧。过门和停滞检查使用完整 60 Hz 数据。')
    for col,version in zip(st.columns(2),VERSION):
        col.markdown(f'**{VERSION[version]}**')
        col.plotly_chart(map_with_track(view['layouts'][node],view['layout_scale'],pair[version],end),
                         width='stretch',config={'scrollZoom':True},key='nav3-track-'+version)
    for version,tab in zip(VERSION,st.tabs([f'{name}事件' for name in VERSION.values()])):
        tab.dataframe([{'时间（秒）':round(e['t'],3),'事件':EVENT.get(e['kind'],e['kind']),
                        '详情':json.dumps(e['data'],ensure_ascii=False)} for e in pair[version]['events']],
                      hide_index=True,width='stretch')
    with st.expander('查看过门与停滞证据'):
        st.json({VERSION[v]:{name:metrics[v][name] for name in ('open_to_cross','door_violations','motion_intervals',
                                                              'new_route_telemetry')} for v in VERSION})
