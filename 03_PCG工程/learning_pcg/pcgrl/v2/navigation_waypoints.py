"""Run the frozen waypoint A/B, then focused and full candidate acceptance."""

from argparse import ArgumentParser
from collections import Counter
from math import dist
import os
from pathlib import Path
import subprocess

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from . import navigation_acceptance as baseline
from . import navigation_acceptance_resume as previous


OUTPUT = previous.OUTPUT.with_name('phase68_navigation_waypoints_v1')
SUBDIR = 'full_pcg/godot/navigation_v3/'
RUNNER = SUBDIR + 'acceptance.gd'
CANDIDATE = SUBDIR + 'combat_navigation_level.gd'
IMPLEMENTATION = 'godot-boss-navigation/3'
LEGACY_IMPLEMENTATION = 'godot-boss-navigation/1'
MAX_LAUNCHES = 20
FOCUSED = ('root-03_gate_5', 'root-02_gate_2')


def register():
    plan = baseline.prepare()
    comparison_file = previous.OUTPUT/'registration.json'
    result_file = previous.OUTPUT/'mechanism_check.json'
    frozen, previous_result = read(comparison_file), read(result_file)
    require(all(plan[k] == frozen[k] for k in ('cases', 'godot_sha256', 'source_registration_sha256', 'combat_hash',
                                              'scoring_hash', 'layout_scale', 'budget')),
            'phase 6.8.2f acceptance inputs changed')
    require(tuple(c['case'] for c in previous_result['cases'] if not c['passed']) == FOCUSED, 'failure matrix changed')
    return {k: plan[k] for k in ('cases', 'godot_sha256', 'source_registration_sha256', 'combat_hash', 'scoring_hash',
                                 'layout_scale', 'budget', 'physics_hz')} | {
        'schema': 'phase68-waypoint-acceptance/1', 'max_godot_launches': MAX_LAUNCHES,
        'frozen_acceptance_sha256': file_hash(comparison_file), 'previous_evidence_sha256': file_hash(result_file),
        'navigation_v2_sha256': plan['implementation_sha256'][baseline.CANDIDATE]}


def schedule(plan, suite):
    cases = {case['case']: case for case in plan['cases']}
    if suite == 'controls':
        for case in FOCUSED:
            yield cases[case], 'native', .1, LEGACY_IMPLEMENTATION
            yield cases[case], 'native', .01, baseline.IMPLEMENTATION
    else:
        for case in FOCUSED if suite == 'focused' else cases:
            yield cases[case], 'candidate', .01, IMPLEMENTATION


def execute_godot(godot, plan, suite, case=None, mode=None, factor=None, version=None):
    receipts = list(OUTPUT.glob('attempts/*/launch.json'))
    require(len(receipts) < plan['max_godot_launches'], 'Godot launch budget exhausted')
    number = len(receipts)+1
    folder = OUTPUT/'attempts'/f'{number:02}'
    folder.mkdir(parents=True, exist_ok=False)
    scripts = (ROOT/baseline.RUNNER, *sorted((ROOT/SUBDIR).glob('*.gd')))
    hashes = {}
    for path in scripts:
        path_copy = folder/(('base_' if path == ROOT/baseline.RUNNER else '') + path.name)
        path_copy.write_bytes(path.read_bytes())
        hashes[path_copy.name] = file_hash(path_copy)
    launch = {'number': number, 'suite': suite, 'mode': mode, 'boss_merge_factor': factor, 'implementation': version,
              'case': case['case'] if case else None, 'harness_sha256': hashes}
    args = [str(godot.resolve()), '--headless', '--fixed-fps', str(baseline.HZ), '--script', 'res://'+RUNNER]
    env = dict(os.environ, APPDATA=str(folder/'appdata'), XDG_DATA_HOME=str(folder/'appdata'))
    if case is None:
        args.extend(['--check-only', '--quit-after', '1'])
    else:
        request = folder/'request.json'
        publish(request, case | {'schema': baseline.SCHEMA, 'combat': read(baseline.SOURCE_RUN/'config_snapshot.json')['combat'],
                                 'package': str(baseline.SOURCE_RUN/case['package']), 'output': str(folder/'observation.json'),
                                 'layout_scale': plan['layout_scale'], 'boss_merge_factor': factor, 'waypoint_mode': mode})
        publish(folder/'attempt.json', {'case': case['case'], 'request_sha256': file_hash(request)})
        env['RATKING_NAV_ACCEPT'] = str(request)
        args.extend(['--quit-after', str(baseline.MAX_FRAMES)])
    publish(folder/'launch.json', launch)
    print(f"Godot {number}/{MAX_LAUNCHES} {suite}: {launch['case']} {factor}", flush=True)
    with (folder/'godot.log').open('w', encoding='utf-8') as log:
        try:
            done = subprocess.run(args, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=30)
            status = {'returncode': done.returncode}
        except (OSError, subprocess.TimeoutExpired) as exc:
            status = {'returncode': None, 'error': type(exc).__name__}
    publish(folder/'exit.json', status)


def read_attempts(plan):
    launches, results = [], {}
    cases = {row['case']: row for row in plan['cases']}
    for path in sorted(OUTPUT.glob('attempts/*/launch.json')):
        folder = path.parent
        receipt = read(path)
        require(receipt['number'] == len(launches)+1, 'noncontiguous launch ledger')
        require(all(file_hash(folder/f) == h for f,h in receipt['harness_sha256'].items()), 'retained test source changed')
        exit_data = read(folder/'exit.json') if (folder/'exit.json').is_file() else {}
        log_path = folder/'godot.log'
        content = log_path.read_text(encoding='utf-8', errors='replace') if log_path.exists() else ''
        row = receipt | exit_data | {'godot_log_sha256': file_hash(log_path) if log_path.exists() else None}
        has_errors = any(s in content for s in ('SCRIPT ERROR:', 'Parse Error:', 'Failed to load script'))
        if exit_data.get('returncode') != 0 or has_errors:
            row['status'] = 'startup_failure' if 'Parse Error:' in content else 'execution_failure'
        elif receipt['case'] is None:
            row['status'] = 'syntax_passed'
        elif not (folder/'observation.json').is_file():
            row['status'] = 'execution_failure'
        else:
            case = cases[receipt['case']]
            request = read(folder/'request.json')
            require(request['waypoint_mode'] == receipt['mode'] and request['boss_merge_factor'] == receipt['boss_merge_factor'],
                    'diagnosis variant differs from request')
            require((case, receipt['mode'], receipt['boss_merge_factor'], receipt['implementation'])
                    in schedule(plan, receipt['suite']), 'observation not part of the frozen variant schedule')
            if receipt['mode'] == 'candidate':
                candidate = read(OUTPUT/'candidate_registration.json')
                require(receipt['harness_sha256'][Path(CANDIDATE).name] == candidate['candidate_sha256'],
                        'used waypoint candidate differs from its registration')
            key = (receipt['suite'], receipt['case'], receipt['boss_merge_factor'])
            require(key not in results, 'duplicate valid observation')
            result = baseline.verify_case(plan | {'navigation_implementation': receipt['implementation']}, case, folder)
            results[key] = result | {'attempt': receipt['number']}
            row['status'] = 'mechanism_passed' if result['passed'] else 'mechanism_failed'
            row['physics_frames'] = result['physics_frames']
        launches.append(row)
    require(len(launches) <= MAX_LAUNCHES, 'launch budget exceeded')
    return launches, results


def selected_backwards(step):
    if step['selected_by'] != 'sweep':
        return False
    origin = step['queries'][0]['from']
    advance = [v-a for v, a in zip(step['selected'], origin, strict=True)]
    towards_target = [v-a for v, a in zip(step['path'][-1], origin, strict=True)]
    return sum(a*b for a, b in zip(advance, towards_target, strict=True)) < -1e-6


def controls_evidence(plan, results):
    rows = []
    for case, _, factor, _ in schedule(plan, 'controls'):
        result = results[('controls', case['case'], factor)]
        raw = OUTPUT/'attempts'/f"{result['attempt']:02}"/'observation.json'
        record = read(raw)
        track = record['tracks']['boss_chase']
        traces = [frame['selection'] for frame in track[1:]]
        require(all(row['observer_matches_native'] and row['queries'] for row in traces), 'trace disagrees with native selection')
        candidate_hits = Counter()
        for row in traces:
            for considered in row['candidates']:
                if considered['reason'] == 'sweep_blocked':
                    candidate_hits.update(contact['body'] for contact in considered['colliders'])
        origin = track[0]['xz']
        rows.append({'case': case['case'], 'attempt': result['attempt'], 'factor': factor,
                     'fixture_sha256': digest(case), 'trace_sha256': digest(track), 'raw_sha256': file_hash(raw),
                     'path_by_frame_sha256': digest([step['path'] for step in traces]),
                     'passes': result['passed'], 'failure_reasons': result['issues'],
                     'trace_frames': len(traces), 'blocked_candidates_by_collider': candidate_hits,
                     'rollback_picks': sum(selected_backwards(step) for step in traces),
                     'first_frames': track[:4], 'max_distance_from_start_m': max(dist(frame['xz'], origin) for frame in track),
                     'movement_collision_frames': sum(bool(frame.get('contacts')) for frame in track)})
    pairs = []
    for left, right in zip(rows[::2], rows[1::2], strict=True):
        pairs.append({'case': left['case'], 'same_frozen_fixture': left['fixture_sha256'] == right['fixture_sha256'],
                      'same_path_each_frame': left['path_by_frame_sha256'] == right['path_by_frame_sha256'],
                      'same_trace_each_frame': left['trace_sha256'] == right['trace_sha256']})
    confirmed = all(pair['same_trace_each_frame'] for pair in pairs) and all(
                    row['failure_reasons'] == ['boss_chase_did_not_cross_exact_gate']
                    and row['blocked_candidates_by_collider'] == {'Player': row['trace_frames']}
                    and row['rollback_picks'] > 0 and row['movement_collision_frames'] == 0 for row in rows)
    return {'schema': 'phase68-waypoint-controls/1', 'player_contact_and_origin_rollback_confirmed': confirmed,
            'comparisons': pairs, 'observations': rows}


def candidate_registration(plan):
    source_sha256 = file_hash(ROOT/CANDIDATE)
    key = {'backend': 'combat-batch/godot-nav3', 'implementation': IMPLEMENTATION, 'candidate_sha256': source_sha256,
           'base_navigation_sha256': plan['navigation_v2_sha256'], 'scoring_hash': plan['scoring_hash'],
           'merge_factor': .01, 'evaluator_scope': 'mechanism_only'}
    return key | {'cache_namespace_sha256': digest(key), 'evaluation_admitted': False, 'training_admitted': False}


def run(command, godot):
    with writer_lock(OUTPUT):
        plan = register()
        publish(OUTPUT/'registration.json', plan)
        launches, results = read_attempts(plan)
        if command != 'verify':
            require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'incorrect Godot binary')
        if command == 'check':
            execute_godot(godot, plan, 'syntax')
            launches, results = read_attempts(plan)
            print(launches[-1]['status'])
            return
        if command in ('focused', 'matrix'):
            require(read(OUTPUT/'controls_diagnosis.json')['player_contact_and_origin_rollback_confirmed'], 'cause not confirmed')
            publish(OUTPUT/'candidate_registration.json', candidate_registration(plan))
        if command == 'matrix':
            require(all(results.get(('focused', case, .01), {}).get('passed') for case in FOCUSED), 'focused fixes not verified')
        if command != 'verify':
            for case, mode, factor, version in schedule(plan, command):
                key = (command, case['case'], factor)
                if key not in results:
                    execute_godot(godot, plan, command, case, mode, factor, version)
                    launches, results = read_attempts(plan)
                    require(key in results, 'Godot failed before producing valid observations; inspect retained log')
                print(case['case'], factor, results[key]['issues'], flush=True)
        if all(('controls', case['case'], factor) in results for case, _, factor, _ in schedule(plan, 'controls')):
            publish(OUTPUT/'controls_diagnosis.json', controls_evidence(plan, results))
        focused = [item for key, item in results.items() if key[0] == 'focused']
        matrix = [item for key, item in results.items() if key[0] == 'matrix']
        evidence = {'schema': 'phase68-waypoint-mechanisms/1', 'approved_launch_budget': MAX_LAUNCHES,
                    'godot_launches': len(launches), 'launches': launches, 'focused': focused, 'matrix': matrix,
                    'mechanism_accepted': len(matrix) == len(plan['cases']) and all(row['passed'] for row in matrix),
                    'evaluation_admitted': False, 'training_admitted': False,
                    'depthmap_calls': 0, 'battle_evaluations': 0, 'evolution_requests': 0, 'training_requests': 0}
        if command == 'verify':
            require(read(OUTPUT/'mechanism_check.json') == evidence, 'published mechanism evidence differs')
            require(read(OUTPUT/'candidate_registration.json') == candidate_registration(plan),
                    'candidate cache registration differs')
        elif command == 'matrix':
            publish(OUTPUT/'mechanism_check.json', evidence)
        print(f"{len(launches)}/{MAX_LAUNCHES} launches, {len(matrix)}/{len(plan['cases'])} matrix scenes; "
              f"accepted={evidence['mechanism_accepted']}")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check', 'controls', 'focused', 'matrix', 'verify'))
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    run(args.command, args.godot)


if __name__ == '__main__':
    main()
