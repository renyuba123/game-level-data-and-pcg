"""Publish a read-only comparison of the battle that stopped the nav3 score trial."""

from collections import Counter
from math import dist

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read
from . import nav3_battle_metrics as metrics
from .nav3_battle_pilot import SOURCE_RUN
from .nav3_generalization import NODES, OUTPUT, freeze_or_check


def describe_window(raw, span):
    hz = raw['physics_hz']
    start, end = (round(span[key]*hz) for key in ('start_s','end_s'))
    nav = raw['navigation'][start:end]
    frames = raw['frames'][start:end]
    preceding = raw['navigation'][start-1]['boss_after'] if start else raw['events'][0]['data']['boss']
    trace = [{'t':r['step']/hz,'route_points':r['route']['points'],'route_length_m':r['route']['length_m'],
              'boss_xz':r['boss_after'],'player_xz':frame['p'],'target_xz':r['route']['target'],
              'selected_xz':r['selected'],'selection':r['selection']['reason'],'motion_m':r['motion_m'],
              'colliders':[c['body'] for c in r['collisions']],'smashing':r['smashing']} for r,frame in zip(nav,frames,strict=True)]
    path_shapes = []
    for count, frames_with_length in sorted(Counter(p['route_points'] for p in trace).items()):
        lengths = [p['route_length_m'] for p in trace if p['route_points'] == count]
        path_shapes.append({'points':count,'frames':frames_with_length,'min_m':min(lengths),'max_m':max(lengths)})
    return span | {'first_frame':start+1,'last_frame':end,'path_shapes':path_shapes,'track':trace,
                   'travel_m':sum(p['motion_m'] for p in trace),'net_m':dist(preceding,trace[-1]['boss_xz']),
                   'closest_player_m':min(dist(p['boss_xz'],p['player_xz']) for p in trace),
                   'route_point_count_changes':sum(a['route_points'] != b['route_points'] for a,b in zip(trace,trace[1:])),
                   'collision_frames':sum(bool(p['colliders']) for p in trace),
                   'smash_frames':sum(bool(p['smashing']) for p in trace)}


def publish_halt(plan, halt, attempts, prior, new):
    path = new[halt['id']]
    require(file_hash(path) == halt['episode_sha256'], 'recorded failing episode changed')
    pair = next(p for p in plan['pairs'] if p['id'] == halt['id'])
    packet = read(SOURCE_RUN/pair['package'])
    episode = read(path)
    original = read(SOURCE_RUN/pair['historical'])
    old_proof, old_view = metrics.evidence(original,packet,None)
    new_proof, new_view = metrics.evidence(episode,packet,(path.parent/'godot.log').read_text(encoding='utf8'))
    require(metrics.check_mechanism(new_proof, plan['physics_hz']) == halt['issues'], 'recorded failure does not reproduce')
    counts = Counter(key.split('/')[0] for key in prior | new)
    rerun_counts = Counter(key.split('/')[0] for key in new)
    receipt = next(a for a in attempts if a['pair'] == halt['id'])
    require(receipt['episode_sha256'] == halt['episode_sha256'], 'launch receipt does not match failure')
    report = {'schema':'phase68-nav3-completion-diagnosis/1','halt':halt,'failure_receipt':receipt,
              'new_battles':len(new),'reused_nav3_battles':len(prior),'godot_launches':len(attempts),
              'maximum_new_battles':plan['budget']['effective_battles'],'historical_battles':len(plan['pairs']),
              'protocol_sha256':file_hash(OUTPUT/'nav3_evaluation_protocol.json'),'official_scores_generated':False,
              'maps':[{'node':node,'historical_battles':12,'reused':counts[node]-rerun_counts[node],
                       'new_battles':rerun_counts[node],'nav3_battles':counts[node]} for node in NODES],
              'case':{'id':pair['id'],'historical':old_proof,'nav3':new_proof,'historical_sha256':pair['historical_sha256'],
                      'windows':[describe_window(episode,span) for span in new_proof['motion_intervals']['oscillations']]},
              'view':{'historical':old_view,'nav3':new_view,'layout_scale':episode['layout_scale'],
                      'layout':{k:packet['layout'][k] for k in ('bounds','rooms','portals','obstacles','spawn',
                                                              'boss','supplies','walls')}}}
    freeze_or_check(OUTPUT/'completion_diagnosis.json', report)
    return report
