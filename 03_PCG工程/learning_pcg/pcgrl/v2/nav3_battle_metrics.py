"""Recompute paired battle evidence from archived events and 60 Hz trajectories."""

from collections import Counter
from math import ceil

import numpy as np
from shapely import intersects, linestrings
from shapely.affinity import scale
from shapely.geometry import shape

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from .fixed_input_metrics import portal_crossings
from .nav3_battle_pilot import OUTPUT, SOURCE_RUN, ledger


def door_audit(episode, crossings):
    hz = episode['physics_hz']
    opened = {}
    permanent = {'through', 'break'}
    for event in episode['events']:
        if event['kind'] == 'portal_open':
            opened[event['data']['id']] = event['step']
    violations = []
    for actor, passages in crossings.items():
        for passage in passages:
            gate, kind = passage['portal'], passage['kind']
            step = ceil(passage['t']*hz-1e-7)
            unlocked = gate in opened and opened[gate] < step
            legal = kind == 'normal' or (kind in permanent and unlocked)
            if actor == 'player' and not legal:
                events = [e for e in episode['events'] if e['data'].get('id') == gate]
                if kind == 'through':
                    legal = any(e['kind'] == 'squeeze_end' and 0 < step-e['step'] <= round(1.5*hz)+1 for e in events)
                if kind == 'window':
                    vault = next((e for e in reversed(events) if e['step'] < step and e['kind'].startswith('vault_')), None)
                    legal = vault is not None and vault['kind'] == 'vault_start'
            if not legal:
                violations.append({'actor': actor, 'step': step, **passage})
    waits = []
    for gate, step in opened.items():
        t = step/hz
        passage = next((p for p in crossings['boss'] if p['portal'] == gate and p['t'] > t), None)
        waits.append({'portal': gate, 'opened_s': t, 'first_boss_cross_s': passage['t'] if passage else None,
                      'boss_latency_s': passage['t']-t if passage else None})
    return violations, waits


def tracking_flags(positions, player, episode):
    hz = episode['physics_hz']
    deltas = np.diff(positions, axis=0)
    movement = np.linalg.norm(deltas, axis=1)
    out_of_range = np.linalg.norm(player[1:]-positions[1:], axis=1) > episode['combat']['boss']['grab_range_m'] + .05
    moving = movement >= .005
    dot = np.sum(deltas[1:] * deltas[:-1], axis=1)
    reversed_steps = np.r_[False, moving[1:] & moving[:-1] & (dot < -.9*movement[1:]*movement[:-1])]
    excluded = ~out_of_range
    since = None
    for event in episode['events']:
        if event['kind'] == 'smash_start':
            since = max(0, event['step']-1)
        if event['kind'] == 'portal_open' and since is not None:
            excluded[since:event['step']] = True
            since = None
    if since is not None:
        excluded[since:] = True
    if len(movement) < hz:
        return {'stalls': [], 'oscillations': []}

    def counts(a):
        sums = np.r_[0, np.cumsum(a)]
        return sums[hz:]-sums[:-hz]

    used = counts(excluded) == 0
    stalled = used & (counts(movement) <= .15)
    end_gap = np.linalg.norm(positions[hz:] - positions[:-hz], axis=1)
    oscillates = used & (counts(reversed_steps) >= 20) & (end_gap <= .15)

    def spans(mask):
        output = []
        for start in np.flatnonzero(mask):
            end = int(start)+hz
            if output and int(start) <= output[-1][1]:
                output[-1][1] = end
            else:
                output.append([int(start), end])
        return output

    return {'stalls': spans(stalled), 'oscillations': spans(oscillates)}


def health_trace(start_hp, frames, hz):
    hp = [start_hp, *[f['hp'] for f in frames]]
    ticks = [0, *[i for i in range(1, len(hp)) if hp[i] != hp[i-1]], len(frames)]
    return [[i/hz, hp[i]] for i in sorted(set(ticks))]


def evidence(episode, packet, log):
    frames, events = episode['frames'], episode['events']
    hz, factor = episode['physics_hz'], episode['layout_scale']
    layout = packet['layout']
    positions = {actor: np.array([events[0]['data'][actor], *[f[field] for f in frames]])
                 for actor, field in (('player', 'p'), ('boss', 'b'))}
    crossings = {actor: portal_crossings(layout, loc, factor, hz) for actor, loc in positions.items()}
    door_violations, opened = door_audit(episode, crossings)
    boss, player = positions['boss'], positions['player']
    movement = np.diff(boss, axis=0)
    speed = np.linalg.norm(movement, axis=1)
    # Capsule centers inside an eroded static wall are flagged independently of gate planes.
    wall_interior = scale(shape(layout['walls']), factor, factor, origin=(0, 0)).buffer(-.025)
    wall_frames = {actor: [int(i)+1 for i in np.flatnonzero(intersects(wall_interior,
                    linestrings(np.stack([loc[:-1], loc[1:]], axis=1))))]
                   for actor, loc in positions.items()}
    overlong_steps = [int(i)+1 for i in np.flatnonzero(speed > episode['combat']['boss']['speed_mps']/hz + .015)]
    flags = tracking_flags(boss, player, episode)
    nav = episode.get('navigation')
    route_diagnostics = None
    if nav:
        route_diagnostics = {'choices': Counter(row['selection']['reason'] for row in nav),
                             'colliders': Counter(c['body'] for row in nav for c in row['collisions']),
                             'stalled_with_reachable_route_ticks': sum(1 for a, b in flags['stalls'] for row in nav[a:b]
                                 if row['route']['end_gap_m'] is not None and
                                 row['route']['end_gap_m'] <= episode['combat']['boss']['grab_range_m'])}
    hits = [e for e in events if e['kind'] == 'hit' and e['data']['target'] == 'large_boss']
    hp = float(frames[-1]['hp'])
    start_hp = episode['combat']['boss']['hp']
    closes = np.linalg.norm(player[1:]-boss[:-1], axis=1) - np.linalg.norm(player[1:]-boss[1:], axis=1)
    warnings = None if log is None else [line for line in log.splitlines() if 'WARNING:' in line and 'navigation' in line.casefold()]
    end_reason = next((e['data'].get('by') for e in reversed(events) if e['kind'] == 'grab'), None)
    inspected = {k: [{'start_s': a/hz, 'end_s': b/hz, 'duration_s': (b-a)/hz, 'boss_xz': boss[a].tolist()}
                      for a,b in spans] for k,spans in flags.items()}
    result = {'result': episode['result'], 'duration_s': episode['duration_s'], 'end_phase': episode['phase'],
              'boss_hp_end': hp, 'boss_hp_depleted': start_hp-hp, 'player_hp_end': frames[-1]['player_hp'],
              'shots': sum(e['kind'] == 'shot' for e in events), 'boss_hits': len(hits),
              'pickups': sum(e['kind'] == 'pickup_end' for e in events), 'reason': end_reason,
              'phase2_s': next((e['t'] for e in events if e['kind'] == 'split'), None),
              'boss_travel_m': float(speed.sum()), 'boss_positive_closure_m': float(np.maximum(0, closes).sum()),
              'boss_min_gap_m': float(np.linalg.norm(player-boss, axis=1).min()),
              'door_crossings': crossings, 'door_violations': door_violations, 'open_to_cross': opened,
              'wall_interior_frames': wall_frames, 'overlong_boss_step_frames': overlong_steps, 'navigation_warnings': warnings,
              'stall_s': sum(x['duration_s'] for x in inspected['stalls']),
              'oscillation_s': sum(x['duration_s'] for x in inspected['oscillations']),
              'motion_intervals': inspected, 'new_route_telemetry': route_diagnostics}
    # Keep the first and last frames, event frames and an even 4 Hz display sample.
    sampled = sorted(set([*range(0, len(boss), hz//4), len(frames), *[e['step'] for e in events]]))
    timeline = [{'t': i/hz, 'player': [round(v,5) for v in player[i]], 'boss': [round(v,5) for v in boss[i]]} for i in sampled]
    events_view = [{'t': e['t'], 'kind': e['kind'], 'data': e['data']} for e in events]
    return result, {'trajectory': timeline, 'boss_hp': health_trace(start_hp, frames, hz), 'events': events_view}


def check_mechanism(candidate, hz):
    issues = []
    if candidate['door_violations'] or any(candidate['wall_interior_frames'].values()) or candidate['overlong_boss_step_frames']:
        issues.append('navigation_or_collision_violation')
    if candidate['navigation_warnings']:
        issues.append('navigation_warning')
    if candidate['oscillation_s']:
        issues.append('outside_range_waypoint_oscillation')
    if candidate['new_route_telemetry']['stalled_with_reachable_route_ticks'] >= hz:
        issues.append('reachable_route_stall')
    return issues


def produce(plan, attempts, raw, *, require_focal_gate=True):
    results, view = [], []
    layouts = {}
    for pair in plan['pairs']:
        packet = read(SOURCE_RUN/pair['package'])
        old_path, new_path = SOURCE_RUN/pair['historical'], raw[pair['id']]
        old_metrics, old_view = evidence(read(old_path), packet, None)
        new_metrics, new_view = evidence(read(new_path), packet, (new_path.parent/'godot.log').read_text(encoding='utf8'))
        results.append({'id':pair['id'], 'node': pair['node'], 'case': pair['case']['id'], 'historical_sha256': pair['historical_sha256'],
                        'nav3_sha256': file_hash(new_path), 'historical': old_metrics, 'nav3': new_metrics})
        view.append({'id': pair['id'], 'node': pair['node'], 'case': pair['case']['id'], 'historical': old_view, 'nav3': new_view})
        layouts[pair['node']] = {k: packet['layout'][k] for k in ('bounds','rooms','portals','obstacles','spawn','boss','supplies','walls')}
    by_map = []
    for node in layouts:
        rows = [x for x in results if x['node'] == node]
        arms = {}
        for version in ('historical', 'nav3'):
            metrics = [r[version] for r in rows]
            arms[version] = {'outcomes': Counter(m['result'] for m in metrics), 'phase2': sum(m['end_phase'] == 2 for m in metrics),
                             'boss_crossings': sum(len(m['door_crossings']['boss']) for m in metrics),
                             **{k: sum(m[k] for m in metrics) for k in ('stall_s','oscillation_s','boss_travel_m',
                                                                       'boss_positive_closure_m','boss_hp_depleted')}}
        by_map.append({'node': node, **arms})
    issues = []
    for item in results:
        candidate = item['nav3']
        if require_focal_gate and item['node'] == 'root-01' and not any(
                row['portal'] == 'gate_5' and row['first_boss_cross_s'] is not None for row in candidate['open_to_cross']):
            issues.append({'id': item['id'], 'kind': 'focal_gate_not_crossed_after_open'})
        issues.extend({'id': item['id'], 'kind': issue} for issue in check_mechanism(candidate, plan['physics_hz']))
    return ({'schema':'phase68-nav3-battle-evidence/1','battle_backend':plan['backend'], 'nav3_battles':len(raw),
             'historical_battles_reused':len(results),'godot_launches':len(attempts), 'launches': attempts,
             'depthmap_calls':0,'evolution_requests':0,'training_requests':0,
             'formal_score_generated':False,'training_labels_generated':False,
             'mechanism_pilot_passed':not issues,'mechanism_issues':issues,'maps':by_map,'pairs':results},
            {'schema':'phase68-nav3-battle-view/1','layout_scale':plan['layout_scale'],'layouts':layouts,'pairs':view})


def main():
    with writer_lock(OUTPUT):
        plan = read(OUTPUT/'registration.json')
        attempts, raw = ledger(plan)
        require(len(raw) == len(plan['pairs']) == 9, 'pilot pair evidence is incomplete')
        summary, view = produce(plan, attempts, raw)
        publish(OUTPUT/'pair_evidence.json', summary)
        publish(OUTPUT/'viewer.json', view)
        print(f"{len(raw)} verified pairs, {len(summary['mechanism_issues'])} mechanism findings")


if __name__ == '__main__':
    main()
