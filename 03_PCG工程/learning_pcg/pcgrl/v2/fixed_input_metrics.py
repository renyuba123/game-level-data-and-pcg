"""Extract matched events, portal crossings and display traces from fixed replays."""

from itertools import groupby, pairwise
import math

import numpy as np
from shapely import contains_xy
from shapely.affinity import scale as scale_geometry
from shapely.geometry import Point, Polygon, shape

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.godot_measurements import audit_resources
from full_pcg.common import read


def portal_crossings(layout, track, scale, hz):
    crossings = []
    for gate in layout['portals']:
        a,b = np.array(gate['segment'])*scale
        edge = b-a
        marks = (track[:,0]-a[0])*edge[1]-(track[:,1]-a[1])*edge[0]
        # Require the center to move 0.15 model meters beyond both sides so
        # floating-point jitter or tangency in the doorway cannot count as passage.
        indices = np.flatnonzero(abs(marks)>=.15*np.linalg.norm(edge))
        for i,j in pairwise(indices):
            if marks[i]*marks[j] >= 0:
                continue
            for k in range(i,j):
                if marks[k]*marks[i]<=0 or marks[k+1]*marks[i]>0:
                    continue
                fraction = marks[k]/(marks[k]-marks[k+1])
                point = track[k]+(track[k+1]-track[k])*fraction
                s = np.dot(point-a,edge)/np.dot(edge,edge)
                if 0 <= s <= 1:
                    crossings.append({'portal':gate['id'], 'kind':gate['kind'], 'rooms':[gate['a'],gate['b']],
                                      't':(k+fraction)/hz, 'xz':point.tolist()})
                    break
    return sorted(crossings,key=lambda x:(x['t'],x['portal']))


def weapon_windows(frames, aim, hz):
    mask = (f['ready'] and f['escape_s'] is not None for f in frames)
    return sum(sum(1 for _ in group)>=math.ceil(aim*hz-1e-9) for ready,group in groupby(mask) if ready)


def end_of_tick(frames,hp0,tick):
    return frames[min(len(frames),tick)-1]['hp'] if tick else hp0


def episode_summary(doc, inputs, packet, source, pair, result_path):
    layout, combat, hz = packet['layout'], source['combat'], source['physics_hz']
    scale = source['layout_scale']
    frames, events = doc['frames'], doc['events']
    require(doc['package_hash']==packet['package_hash'] and doc['physics_hz']==hz and doc['native_boss']
            and doc['actor_collision'] and bool(frames) and len(frames)<=len(inputs)
            and doc['result'] in ('death','timeout','victory') and events[-1]['kind']==doc['result'],
            'fixed input replay did not retain native combat')
    audit_resources(doc,combat,packet)
    player = np.array([events[0]['data']['player'],*[f['p'] for f in frames]])
    boss = np.array([events[0]['data']['boss'],*[f['b'] for f in frames]])
    crossings = portal_crossings(layout,player,scale,hz)
    room_labels = np.full(len(player),'',dtype=object)
    for room in layout['rooms']:
        polygon = Polygon(np.array(room['polygon'])*scale)
        room_labels[contains_xy(polygon,player[:,0],player[:,1])] = room['id']
    runs = [(k,len(list(g))) for k,g in groupby(room_labels)]
    tick, wing = 0, None
    for label,count in runs:
        if label.startswith(('left_','east_')) and count>=math.ceil(.25*hz):
            wing = {'room':str(label),'t':tick/hz,'xz':player[tick].tolist()}
            break
        tick += count
    prefix, end = pair['prefix_ticks'], pair['branch_end_ticks']
    hit_events = [e for e in events if e['kind']=='hit' and e['data']['target']=='large_boss']
    pickups = [e for e in events if e['kind']=='pickup_end']
    split = next((e for e in events if e['kind']=='split'),None)
    win = doc['result']=='victory'
    pickups_at = [{'t':e['t'], 'id':e['data']['id'],'xz':player[e['step']].tolist()} for e in pickups]
    start_tick = max(0,prefix-2*hz)
    end_tick = min(len(frames),end+6*hz)
    sampled = sorted(set([*range(start_tick,end_tick+1,6),end_tick]))
    branch_hits = [e for e in hit_events if prefix<e['step']<=end]
    hp_before = end_of_tick(frames,combat['boss']['hp'],prefix)
    boss_delta = hp_before-end_of_tick(frames,combat['boss']['hp'],end)
    last = frames[-1]
    terminal = Point(player[-1])
    walls = scale_geometry(shape(layout['walls']),scale,scale,origin=(0,0))
    first_warning = next((e['t'] for e in events if e['kind']=='attack_warning'),None)
    last_grab = next((e for e in reversed(events) if e['kind']=='grab'),None)
    gate = next((g for g in layout['portals'] if g['id'] in pair.get('expected_portals',[])),None)
    runtime_log = result_path.with_name('godot.log')
    nav_warnings = [line.split('WARNING: ',1)[-1] for line in runtime_log.read_text(encoding='utf-8',errors='replace').splitlines()
                    if 'Navigation region synchronization had' in line]
    return {'replay_sha256':file_hash(result_path),'result':doc['result'],'ticks':len(frames),'duration_s':len(frames)/hz,
            'source_spawn_equal': events[0]==source['events'][0],
            'initial_player_xz':player[0].tolist(),'initial_boss_xz':boss[0].tolist(),
            'boss_hp_end':last['hp'],'player_hp_end':last['player_hp'],'rounds_end':last['loaded']+last['reserve'],
            'phase_end':last['phase'],'victory':win,'split_s':split['t'] if split else None,
            'first_wing':wing,'portal_crossings':crossings,'expected_portals_crossed':[
                p for p in pair.get('expected_portals',[]) if any(x['portal']==p for x in crossings)],
            'pickups':len(pickups),'pickup_events':pickups_at,'shots':sum(e['kind']=='shot' for e in events),
            'boss_hits':len(hit_events),'boss_hit_events':[{'t':e['t'],'boss_hp':e['data']['hp'],
                                                         'phase':e['data']['phase'],'xz':player[e['step']].tolist()}
                                                        for e in hit_events],
            'phase2_hits':sum(e['data']['phase']==2 for e in hit_events),
            'hits_after_wing':sum(e['t']>=wing['t'] for e in hit_events) if wing else None,
            'intervention_boss_damage':boss_delta,'intervention_boss_hits':len(branch_hits),
            'intervention_ready_windows':weapon_windows(frames[prefix:end],combat['weapon']['aim_s'],hz),
            'intervention_min_gap_m':min((f['gap'] for f in frames[prefix:end]),default=None),
            'intervention_fire_held_s':sum(c['fire'] for c in inputs[prefix:min(end,len(frames))])/hz,
            'intervention_boss_travel_m':float(np.linalg.norm(np.diff(boss[prefix:min(len(frames),end)+1],axis=0),axis=1).sum()),
            'terminal_xz':player[-1].tolist(),'terminal_room_by_polygon':str(room_labels[-1]) or None,
            'terminal_boss_xz':boss[-1].tolist(),'terminal_actor_gap_m':math.dist(player[-1],boss[-1]),
            'terminal_wall_clearance_m':terminal.distance(walls),
            'terminal_first_target_portal_center_distance_m':terminal.distance(Point(np.array(gate['center'])*scale)) if gate else None,
            'first_attack_warning_s':first_warning,
            'terminal_grab_by':last_grab['data']['by'] if last_grab and doc['result']=='death' else None,
            'navigation_warnings':nav_warnings,
            'vault_blocked':sum(e['kind']=='vault_blocked' for e in events),
            'path_window':{'time_s':[i/hz for i in sampled],'player':player[sampled].tolist(),'boss':boss[sampled].tolist()}}


def extract_pair(directory,pair,packet,source,alternative):
    arms, replayed = {}, {}
    for mode,inputs in [('original',source['inputs']),('alternative',alternative)]:
        folder = directory/mode
        path = folder/'replay.json'
        if not path.is_file():
            continue
        request = read(folder/'request.json')
        receipt = read(folder/'attempt.json')
        require(receipt['request_sha256']==file_hash(folder/'request.json') and request['inputs']==inputs,
                'saved fixed inputs differ from registered inputs')
        replayed[mode] = read(path)
        arms[mode] = episode_summary(replayed[mode],inputs,packet,source,pair,path)
    replay = replayed.get('original')
    alt = replayed.get('alternative')
    control_exact = bool(replay and all(replay[key]==source[key] for key in ('frames','events','result')))
    prefix = pair['prefix_ticks']
    same_prefix = bool(alt and replay and len(alt['frames'])>=prefix and
                      alt['frames'][:prefix]==replay['frames'][:prefix] and
                      [e for e in alt['events'] if e['step']<=prefix]==[e for e in replay['events'] if e['step']<=prefix])
    return {'id':pair['id'], 'hypothesis':pair['hypothesis'],'layout_hash':pair['layout_hash'],
            'case':pair['case'],'prefix_s':prefix/source['physics_hz'],'action_end_s':pair['branch_end_ticks']/source['physics_hz'],
            'control_matches_archive':control_exact,'same_prefix':same_prefix,'arms':arms,
            'view_layout':{k:packet['layout'][k] for k in ('bounds','rooms','portals','obstacles','spawn','boss','supplies','walls')},
            'map_scale':source['layout_scale'],'boss_hp_start':source['combat']['boss']['hp']}
