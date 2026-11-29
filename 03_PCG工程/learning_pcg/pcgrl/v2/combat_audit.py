"""Audit the certified Phase 6.8.2 evidence without invoking any evaluators."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
from statistics import mean, median

import numpy as np
from shapely import contains_xy
from shapely.geometry import Polygon

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.godot_measurements import audit_resources
from full_pcg.common import ROOT, read
from full_pcg.shell_pilot import eligible
from ...__main__ import OUTPUT, csv_text, json_text
from ...bandit.policy import reward
from ...dataset import layout_features
from ...edit_gain.analysis import publish
from ...evidence import AXES, verify_evidence
from ..env import potential
from .audit_feedback import evaluate_feedback, episode_feedback


LEARNING = OUTPUT / 'learning'
AUDIT = 'phase68_combat_feasibility_audit_v1'
SOURCE = 'phase68_edit_tree_v1'
FIELDS = ('duration_s', 'boss_hp_end', 'player_hp_end', 'player_hp_lost', 'ammo_end', 'shots',
          'boss_hits', 'phase2_hits', 'pickups', 'rounds_collected', 'first_pickup_s', 'first_off_hall_s',
          'post_pickup_boss_hit_10s', 'distance_player_m', 'distance_boss_m', 'max_move_stall_s',
          'timeout_tail_damage_hp', 'ammo_empty_s', 'shoot_ready_s', 'shoot_ready_without_fire_s')
GAME_FIELDS = ('victory', 'death', 'timeout', 'split', 'phase2_hit', *FIELDS)
CASE_PATTERNS = ('early_phase1_death', 'later_phase1_death', 'phase2_death',
                 'timeout_no_tail_damage', 'timeout_with_tail_damage', 'victory')


def first_event(events, kind):
    return next((event['t'] for event in events if event['kind'] == kind), None)


def position_at(track, step):
    return track[max(0, min(len(track)-1, int(step)-1))].tolist()


def max_run(mask):
    return max((sum(1 for _ in group) for value, group in groupby(mask) if value), default=0)


def observable_outcome(result, phase, duration, tail_damage):
    if result == 'death':
        if phase == 2:
            return 'phase2_death'
        return 'early_phase1_death' if duration <= 10 else 'later_phase1_death'
    if result == 'timeout':
        return 'timeout_with_tail_damage' if tail_damage > 0 else 'timeout_no_tail_damage'
    return 'victory'


def archive_log_flags(folder):
    # Read only the archived run log. It is auxiliary, so never treat absence as proof.
    log = folder / 'godot.log'
    if not log.is_file():
        return None
    text = log.read_text(encoding='utf-8', errors='replace')
    return sum('Failed to read the root certificate store' not in line
               for line in text.splitlines() if re.match(r'^(?:SCRIPT )?ERROR:', line))


def summarize_episode(raw, node, packet, case, source_rel, checksum, regions):
    frames, inputs, events = raw['frames'], raw['inputs'], raw['events']
    combat, hz = raw['combat'], raw['physics_hz']
    require(raw['telemetry'] == 'godot-score/1' and raw['case_id'] == case
            and node['layout_hash'] == raw['layout_hash'] and bool(frames)
            and len(frames) == len(inputs) and raw['phase'] == frames[-1]['phase']
            and abs(len(frames)/hz-raw['duration_s']) < 1e-6, f'invalid archived episode: {node["id"]}/{case}')
    audit_resources(raw, combat, packet)
    policy, scenario = case.rsplit('_', 1)
    counts = Counter(e['kind'] for e in events)
    duration, phase, result = (raw[k] for k in ('duration_s', 'phase', 'result'))
    boss_hits = [e for e in events if e['kind'] == 'hit' and e['data']['target'] == 'large_boss']
    first_shot = first_event(events, 'shot')
    pickups = [e for e in events if e['kind'] == 'pickup_end']
    supplies = {s['id']: s['room_id'] for s in packet['layout']['supplies']}
    pickup = pickups[0] if pickups else None
    follow = next((e for e in boss_hits if pickup and e['step'] >= pickup['step']), None)
    split = first_event(events, 'split')
    phase2 = [e for e in boss_hits if e['data']['phase'] == 2]
    last_grab = next((e for e in reversed(events) if e['kind'] == 'grab'), None)
    require((split is not None) == (phase == 2) and events[-1]['kind'] == result,
            f'archived phase or terminal event differs: {case}')
    hp = np.array([f['hp'] for f in frames])
    ammo = np.array([f['loaded']+f['reserve'] for f in frames])
    player, boss = (np.array([f[k] for f in frames]) for k in ('p', 'b'))
    distances = np.r_[0., np.linalg.norm(np.diff(player, axis=0), axis=1)]
    commanded = np.linalg.norm([item['move_direction'] for item in inputs], axis=1) >= .25
    constrained = np.array([bool(f['pickup'] or f['vault']) for f in frames])
    squeeze = None
    for event in events:
        if event['kind'] == 'squeeze_start':
            squeeze = max(event['step']-1, 0)
        elif event['kind'] == 'squeeze_end' and squeeze is not None:
            constrained[squeeze:event['step']] = True
            squeeze = None
    if squeeze is not None:
        # A start without a completion gives only the configured attempt window.
        constrained[squeeze:squeeze+round(hz*combat['portals']['through_player_squeeze_s'])] = True
    slowed = commanded & ~constrained & (distances < .15/hz)
    stalled_frames = max_run(slowed)
    tail = float((hp[-round(30*hz)-1] if duration > 30 else combat['boss']['hp']) - hp[-1])
    ready = np.array([f['ready'] and f['escape_s'] is not None for f in frames])
    fire = np.array([i['fire'] for i in inputs])
    tail_frames = slice(-round(30*hz), None)
    other_room = np.full(len(frames), '', dtype=object)
    for room_id, region in regions.items():
        if room_id != 'hall':
            other_room[contains_xy(region, player[:, 0], player[:, 1])] = room_id
    dwell = round(.25*hz)
    exit_frame = next((i for i in np.flatnonzero(np.r_[bool(other_room[0]), other_room[1:] != other_room[:-1]])
                       if other_room[i] and np.count_nonzero(other_room[i:i+dwell] == other_room[i]) == dwell), None)
    last = frames[-1]
    row = {'root': node['root_id'], 'node': node['id'], 'case': case, 'policy': policy, 'scenario': int(scenario),
           'layout_hash': node['layout_hash'], 'source_episode': source_rel, 'episode_sha256': checksum,
           'result': result, 'end_phase': phase, 'failure_pattern': observable_outcome(result, phase, duration, tail),
           'duration_s': duration, 'first_shot_s': first_shot, 'first_boss_hit_s': boss_hits[0]['t'] if boss_hits else None,
           'split_s': split, 'first_phase2_hit_s': phase2[0]['t'] if phase2 else None,
           'death_attacker': last_grab['data'].get('by') if result == 'death' and last_grab else None,
           'death_xz_world_m': player[-1].tolist() if result == 'death' else None,
           'death_room_by_polygon': (other_room[-1] or ('hall' if contains_xy(regions['hall'], *player[-1]) else None))
           if result == 'death' else None,
           'boss_hp_start': combat['boss']['hp'], 'boss_hp_end': last['hp'],
           'player_hp_start': combat['player']['hp'], 'player_hp_end': last['player_hp'],
           'player_hp_lost': combat['player']['hp']-last['player_hp'],
           'ammo_start': combat['supplies']['initial_rounds_including_magazine'], 'ammo_end': int(ammo[-1]),
           'loaded_end': last['loaded'], 'reserve_end': last['reserve'], 'ammo_empty_s': float((ammo == 0).sum()/hz),
           'pickups': len(pickups), 'rounds_collected': len(pickups)*combat['supplies']['rounds_per_pack'],
           'first_pickup_s': pickup['t'] if pickup else None,
           'first_pickup_room': supplies[pickup['data']['id']] if pickup else None,
           'pickup_sequence': [[e['data']['id'], supplies[e['data']['id']], round(e['t'], 2)] for e in pickups],
           'first_hit_after_pickup_s': follow['t']-pickup['t'] if follow else None,
           'post_pickup_boss_hit_10s': int(follow is not None and follow['t']-pickup['t'] <= 10),
           'shots': counts['shot'], 'boss_hits': len(boss_hits), 'phase2_hits': len(phase2),
           'stalker_hits': counts['hit']-len(boss_hits),
           'first_off_hall_s': (int(exit_frame)+1)/hz if exit_frame is not None else None,
           'first_off_hall_room': str(other_room[exit_frame]) if exit_frame is not None else None,
           'first_boss_hit_xz_world_m': position_at(player, boss_hits[0]['step']) if boss_hits else None,
           'distance_player_m': float(distances.sum()), 'distance_boss_m': float(np.linalg.norm(np.diff(boss, axis=0), axis=1).sum()),
           'player_trajectory_sha256': sha256(player.astype('<f8',copy=False).tobytes()).hexdigest(),
           'max_move_stall_s': stalled_frames/hz, 'stalled_command_s': float(slowed.sum()/hz),
           'opening_stall_s': max_run(slowed[:round(10*hz)])/hz,
           'portal_open': counts['portal_open'], 'squeeze_completed': counts['squeeze_end'],
           'vault_completed': counts['vault_end'], 'vault_blocked': counts['vault_blocked'],
           'shoot_ready_s': float(ready.sum()/hz), 'shoot_ready_without_fire_s': float((ready & ~fire).sum()/hz),
           'timeout_tail_damage_hp': tail if result == 'timeout' else None,
           'timeout_tail_no_ammo_s': float((ammo[tail_frames] == 0).sum()/hz) if result == 'timeout' else None,
           'timeout_tail_shoot_ready_s': float(ready[tail_frames].sum()/hz) if result == 'timeout' else None,
           'timeout_tail_shoot_ready_without_fire_s':
               float((ready & ~fire)[tail_frames].sum()/hz) if result == 'timeout' else None,
           'navigation_solver_reason': None}
    return row | episode_feedback(row, boss_hits, combat)


def aggregate(episodes, field):
    if field in ('victory', 'death', 'timeout'):
        return sum(e['result'] == field for e in episodes)
    if field in ('split', 'phase2_hit'):
        return sum(e['split_s' if field == 'split' else 'first_phase2_hit_s'] is not None for e in episodes)
    values = [e[field] for e in episodes if e[field] is not None]
    return median(values) if values else None


def node_summary(node, audit, episodes, layout, proxy, log_flags):
    counts = Counter(e['result'] for e in episodes)
    patterns = Counter(e['failure_pattern'] for e in episodes)
    require(counts == Counter(node['outcomes']) == Counter(audit['summary']['outcomes'])
            and aggregate(episodes, 'split') == audit['summary']['phase2']
            and aggregate(episodes, 'boss_hp_end') == audit['summary']['median_final_boss_hp']
            and node['missing'] == audit['summary']['missing'] and node['scores'] == audit['score']['available_scores']
            and node['certificate_sha256'] == audit['certificate_sha256'], f'archived node disagrees: {node["id"]}')
    geom = layout_features(layout)
    return {'node': node['id'], 'root': node['root_id'], 'parent': node['parent_id'], 'depth': node['depth'],
            'seed': node['seed'], 'layout_hash': node['layout_hash'], 'status': node['status'],
            'operation': (node.get('action') or ['initial'])[0], 'targets': (node.get('action') or [])[1:],
            **node['scores'], 'Q': node['Q'], 'missing': node['missing'], 'missing_axes': [a for a in AXES if node['scores'][a] is None],
            'certificate': audit['certificate'], 'certificate_sha256': audit['certificate_sha256'],
            'episode_files_verified': audit['episodes_hashed'], 'case_patterns': dict(patterns),
            'route_evidence_status': ('no_victory' if not counts['victory'] else 'one_victory' if counts['victory'] == 1
                                      else 'other_route_gap') if 'route_difference' in node['missing'] else 'available',
            'official_violations': audit['summary']['violations'], 'archive_runtime_error_lines_excluding_ca': log_flags,
            'rooms': geom['f_room_count'], 'cycles': geom['f_cycle_count'], 'portals': geom['f_portal_count'],
            'geometry_proxy': potential(geom, proxy), 'root_marginal_hv': node['marginal_hv'],
            'motion_stall_1s_cases': sum(e['max_move_stall_s'] >= 1 for e in episodes),
            'opening_stall_1s_cases': sum(e['opening_stall_s'] >= 1 for e in episodes),
            'ammo_depletion_cases': sum(e['ammo_empty_s'] >= 1 for e in episodes),
            'no_pickup_cases': sum(not e['pickups'] for e in episodes),
            'successful_pickup_then_hit_cases': sum(e['post_pickup_boss_hit_10s'] for e in episodes),
            **{k if k not in FIELDS else f'median_{k}': aggregate(episodes, k) for k in GAME_FIELDS}}


def layout_changes(a, b, targets):
    def rooms(layout):
        return {r['id']: r for r in layout['rooms']}
    def gates(layout):
        return {tuple(sorted((g['a'],g['b']))) for g in layout['portals']}
    def details(layout):
        return [[g['a'], g['b'], g['kind'], round(g['width'], 4), [round(x, 4) for x in g['center']]]
                for g in layout['portals'] if set((g['a'], g['b'])) & set(targets)]
    prev, after = rooms(a), rooms(b)
    return {'rooms_removed': sorted(prev.keys()-after.keys()), 'rooms_added': sorted(after.keys()-prev.keys()),
            'rooms_reshaped': sorted(k for k in prev.keys() & after.keys() if prev[k]['polygon'] != after[k]['polygon']),
            'adjacency_removed': sorted(gates(a)-gates(b)), 'adjacency_added': sorted(gates(b)-gates(a)),
            'target_portals_before': details(a), 'target_portals_after': details(b),
            'supplies_relocated': sorted(s['id'] for s, t in zip(a['supplies'], b['supplies'], strict=True)
                                         if s['id'] == t['id'] and s['position'] != t['position'])}


def delta(a, b):
    return b-a if a is not None and b is not None else None


def compare_edge(edge, node_map, layouts, cases):
    p, c = (node_map[edge[k]] for k in ('parent', 'child'))
    left, right = (cases[row['node']] for row in (p, c))
    require(left.keys() == right.keys() and edge['before'] == p['layout_hash'] and edge['after'] == c['layout_hash'],
            f'wrong matched case set or layout identity: {c["node"]}')
    by_policy = {}
    for policy in sorted({r['policy'] for r in left.values()}):
        a, b = ([e for e in side.values() if e['policy'] == policy] for side in (left,right))
        by_policy[policy] = {k: delta(aggregate(a,k),aggregate(b,k))
                             for k in ('victory','split','boss_hp_end','pickups')}
    trajectories = []
    for case in left:
        a, b = left[case], right[case]
        trajectories.append({'case': case, 'from': a['result'], 'to': b['result'],
                             'hp_delta': b['boss_hp_end']-a['boss_hp_end'],
                             'split': [a['split_s'], b['split_s']], 'off_hall': [a['first_off_hall_s'], b['first_off_hall_s']],
                             'pickup_room': [a['first_pickup_room'], b['first_pickup_room']],
                             'pickup': [a['first_pickup_s'], b['first_pickup_s']],
                             'hit_after_pickup': [a['first_hit_after_pickup_s'], b['first_hit_after_pickup_s']]})
    score_a, score_b = ({'scores': {k: n[k] for k in AXES}, 'status': n['status']} for n in (p,c))
    return {'root': c['root'], 'parent': p['node'], 'child': c['node'], 'operation': c['operation'],
            'targets': c['targets'], 'before_layout_hash': p['layout_hash'], 'after_layout_hash': c['layout_hash'],
            'before_status': p['status'], 'after_status': c['status'],
            **layout_changes(layouts[p['node']], layouts[c['node']], c['targets']),
            'delta_proxy': c['geometry_proxy']-p['geometry_proxy'], 'delta_root_marginal_hv': edge['signed_hv'],
            'parent_relative_hv': reward([score_a],score_b) if eligible(score_a) and eligible(score_b) else None,
            **{f'delta_{k}': delta(p[k],c[k]) for k in (*AXES, 'Q', 'rooms', 'cycles', 'portals')},
            **{f'delta_{k}': delta(aggregate(list(left.values()),k),aggregate(list(right.values()),k)) for k in GAME_FIELDS},
            'by_policy': by_policy, 'matched_case_changes': trajectories}


def run(source, output):
    source, output = source.resolve(), output.resolve()
    require(not output.is_relative_to(source), 'audit output must be separate from source archive')
    tree_path, edges_path = source/'edit_tree.json', source/'transitions.jsonl'
    tree, edges = read(tree_path), [json.loads(line) for line in edges_path.read_text(encoding='utf-8').splitlines()]
    registration, spec = read(source/'registration.json'), read(source/'config_snapshot.json')
    proxy = read(ROOT/'configs'/'phase6_pcgrl_v1.json')['geometry_proxy']
    measured = tree['nodes']
    require(len(measured) == len({n['id'] for n in measured}) == 56 and len(edges) == 48
            and len({e['child'] for e in edges}) == 48 and len({n['root_id'] for n in measured}) == 8
            and {e['child'] for e in edges} == {n['id'] for n in measured if n['parent_id']},
            'unexpected Phase 6.8.2 topology')
    layouts, cases, nodes, reference = {}, {}, {}, None
    for idx, node in enumerate(measured, 1):
        audit = verify_evidence(source, node, registration, spec, reference, full_episodes=True)
        reference = audit['identity']
        folder = (source/audit['certificate']).parent/'episodes'
        key = node['id']
        packet = read(source/audit['packet'])
        layout = layouts[key] = packet['layout']
        regions = {r['id']: Polygon(np.array(r['polygon'])*spec['layout_scale']) for r in layout['rooms']}
        hashes = audit['score']['episode_sha256']
        parsed = cases[key] = {}
        for case, checksum in sorted(hashes.items()):
            path = folder/f'{case}.json'
            parsed[case] = summarize_episode(read(path), node, packet, case, path.relative_to(source).as_posix(), checksum, regions)
        nodes[key] = node_summary(node, audit, list(parsed.values()), layout, proxy, archive_log_flags(folder))
        if idx % 7 == 0:
            print(f'Audited {idx}/56 layouts', flush=True)
    battles = [e for parsed in cases.values() for e in parsed.values()]
    require(len(battles) == 672 and sum(n['status'] == 'UNCERTAIN' for n in nodes.values()) == 21, 'wrong evidence coverage')
    require(all(nodes[e['child']]['parent'] == e['parent'] and nodes[e['child']]['root'] == e['root']
                and [nodes[e['child']]['operation'], *nodes[e['child']]['targets']] == e['action'] for e in edges),
            'mismatched parent, lineage root or action')
    transitions = [compare_edge(e, nodes, layouts, cases) for e in edges]
    feedback = evaluate_feedback(nodes, cases, transitions)
    summary = {'schema': 'phase68-combat-audit/1', 'source': source.name,
               'source_sha256': {p.name: file_hash(p) for p in (tree_path, edges_path, source/'registration.json',
                                                                  source/'config_snapshot.json', ROOT/'configs'/'phase6_pcgrl_v1.json')},
               'counts': {'roots': 8, 'layouts': len(nodes), 'battles': len(battles), 'transitions': len(transitions),
                          'outcomes': dict(Counter(e['result'] for e in battles)),
                          'new_godot': 0, 'new_depthmap': 0, 'new_evolution': 0},
               'case_patterns': dict(Counter(e['failure_pattern'] for e in battles)),
               'map_scale': spec['layout_scale'], 'decision_variant': spec['decision_variant']}
    output.mkdir(parents=True, exist_ok=True)
    files = {'node_evidence_audit.csv': csv_text(list(nodes.values())),
             'battle_failure_analysis.csv': csv_text(battles),
             'parent_child_analysis.csv': csv_text(transitions), 'reward_candidates.json': json_text(feedback)+'\n',
             'audit_summary.json': json_text(summary)+'\n'}
    publish(output, {name: body.encode('utf-8') for name, body in files.items()})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=LEARNING/SOURCE)
    parser.add_argument('--output', type=Path, default=LEARNING/AUDIT)
    args = parser.parse_args()
    run(args.source, args.output)


if __name__ == '__main__':
    main()
