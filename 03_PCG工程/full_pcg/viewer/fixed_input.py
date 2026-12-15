"""View the certified original and alternative Godot replay pair."""

import plotly.graph_objects as go
import streamlit as st

from full_pcg.common import read
from full_pcg.viewer.figures import draw_layout, styled


NAMES = {'original':'原输入','alternative':'替代输入'}
OUTCOME = {'victory':'击杀','death':'死亡','timeout':'超时'}


def draw_path(pair, arm):
    layout, scale = pair['view_layout'], pair['map_scale']
    x0,z0,x1,z1 = layout['bounds']
    bounds = (x0*scale-1,z0*scale-1,x1*scale+1,z1*scale+1)
    fig = draw_layout(layout,scale,bounds)
    trace = arm['path_window']
    for who,label,color in (('player','玩家实测轨迹','#0a7664'),('boss','Boss 实测轨迹','#a34836')):
        path = trace[who]
        fig.add_trace(go.Scatter(x=[p[0] for p in path],y=[p[1] for p in path],customdata=trace['time_s'],
                                 mode='lines',name=label,line={'color':color,'width':2.8},
                                 hovertemplate='%{fullData.name} %{customdata:.2f}秒<extra></extra>'))
    for events,label,color,symbol in ((arm['pickup_events'],'取弹','#a77a1e','cross'),
                                       (arm['boss_hit_events'],'有效命中','#583abb','diamond')):
        events = [e for e in events if trace['time_s'][0]<=e['t']<=trace['time_s'][-1]]
        if events:
            fig.add_scatter(x=[e['xz'][0] for e in events],y=[e['xz'][1] for e in events],
                            customdata=[e['t'] for e in events],mode='markers',name=label,
                            marker={'symbol':symbol,'size':8,'color':color},
                            hovertemplate='%{fullData.name} %{customdata:.2f}秒<extra></extra>')
    return fig


def health_chart(pair):
    fig = go.Figure()
    for mode,arm in pair['arms'].items():
        hits = arm['boss_hit_events']
        time = [0,*[h['t'] for h in hits],arm['duration_s']]
        values = [pair['boss_hp_start'],*[h['boss_hp'] for h in hits],arm['boss_hp_end']]
        fig.add_scatter(x=time,y=values,name=NAMES[mode],mode='lines',
                        line={'shape':'hv','width':2.6,'color':('#426ea3' if mode=='original' else '#08755e')})
    fig.add_vrect(x0=pair['prefix_s'],x1=pair['action_end_s'],fillcolor='#dfb45c',opacity=.25,line_width=0)
    return styled(fig,350).update_xaxes(title='时间（秒）').update_yaxes(title='大型 Boss HP')


def render(root):
    results = read(root/'pair_evidence.json')
    pairs = {p['id']:p for p in results['pairs']}
    st.caption(f"{len(pairs)} 组对照 · {results['godot_attempts']} 局 Godot · 60 Hz · 相同地图和战斗配置")
    selected = st.selectbox('固定输入对照',list(pairs),format_func=lambda key:key.replace('_',' · ',1))
    pair = pairs[selected]
    st.caption(f"介入 {pair['prefix_s']:.2f}–{pair['action_end_s']:.2f} 秒。"
               f"原输入复播{'逐帧一致' if pair['control_matches_archive'] else '未确认逐帧一致'}。")
    if not pair['same_prefix']:
        st.warning('对照在介入前的状态一致性未确认。')
    st.dataframe([{'输入':NAMES[mode],'终局':OUTCOME[arm['result']],'终局秒':arm['duration_s'],
                   '首进翼区':(arm['first_wing'] or {}).get('room'),'进入翼区秒':(arm['first_wing'] or {}).get('t'),
                   '介入命中':arm['intervention_boss_hits'],'介入伤害':arm['intervention_boss_damage'],
                   '全局命中':arm['boss_hits'],'取弹数':arm['pickups'],'阶段':arm['phase_end'],
                   'Boss HP':arm['boss_hp_end'],'玩家 HP':arm['player_hp_end'],'剩余弹药':arm['rounds_end']}
                  for mode,arm in pair['arms'].items()],hide_index=True,width='stretch')
    st.plotly_chart(health_chart(pair),width='stretch')
    for col,(mode,arm) in zip(st.columns(2),pair['arms'].items()):
        times = arm['path_window']['time_s']
        col.caption(f"{NAMES[mode]} · 实际路径 {times[0]:.1f}–{times[-1]:.1f} 秒")
        col.plotly_chart(draw_path(pair,arm),key=f'phase68-fixed-{mode}',width='stretch',config={'scrollZoom':True})
    with st.expander('过门、取弹与有效命中'):
        st.json({NAMES[mode]:{k:arm[k] for k in ('portal_crossings','pickup_events','boss_hit_events','split_s')}
                 for mode,arm in pair['arms'].items()})
