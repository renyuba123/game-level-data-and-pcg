"""Continue the approved five fixtures with an immutable, shared Godot launch ledger."""

from argparse import ArgumentParser
from collections import Counter
from math import dist
import os
from pathlib import Path
import subprocess

import numpy as np

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from . import navigation_acceptance as original


OUTPUT = original.OUTPUT.with_name('phase68_navigation_acceptance_v2')
MAX_LAUNCHES = 10
SCHEMA = 'phase68-navigation-launch-ledger/1'


def register():
    frozen = original.prepare()
    prior = read(original.OUTPUT/'registration.json')
    require(all(frozen[k] == prior[k] for k in frozen if k != 'implementation_sha256'),
            'registered fixture or evaluation inputs changed')
    require(frozen['implementation_sha256'][original.CANDIDATE] == prior['implementation_sha256'][original.CANDIDATE],
            'registered navigation implementation changed')
    failure = original.OUTPUT/'startup_failure.json'
    first = read(failure)
    require(first['charged_launches'] == 1 and first['physics_frames'] == 0
            and read(original.OUTPUT/'mechanism_check.json')['godot_attempts'] == 1
            and first['registration_sha256'] == file_hash(original.OUTPUT/'registration.json'), 'original charge changed')
    return frozen | {'implementation_sha256': {original.CANDIDATE: frozen['implementation_sha256'][original.CANDIDATE]},
                     'max_total_godot_launches': MAX_LAUNCHES, 'launches_already_spent': 1,
                     'original_registration_sha256': first['registration_sha256'],
                     'original_failure_sha256': file_hash(failure)}


def observations(plan):
    cases = {case['case']: case for case in plan['cases']}
    ledger = [{'attempt': 1, 'case': 'root-01_gate_5', 'kind': 'mechanism', 'status': 'startup_failure',
               'inherited_failure_sha256': plan['original_failure_sha256'], 'physics_frames': 0}]
    results = {}
    for receipt_path in sorted(OUTPUT.glob('attempts/*/launch.json')):
        folder = receipt_path.parent
        receipt = read(receipt_path)
        require(receipt['attempt'] == len(ledger)+1, 'launch sequence is not contiguous')
        log = folder/'godot.log'
        exit_path = folder/'exit.json'
        exit_data = read(exit_path) if exit_path.is_file() else {}
        source_hashes = {p: file_hash(folder/Path(p).name) for p in receipt['harness_sha256']}
        require(source_hashes == receipt['harness_sha256'], 'attempt-local harness evidence differs')
        row = receipt | exit_data | {'godot_log_sha256': file_hash(log) if log.is_file() else None}
        if receipt['kind'] == 'syntax_check':
            row['status'] = 'syntax_check_passed' if exit_data.get('returncode') == 0 else 'startup_failure'
        elif (folder/'observation.json').is_file():
            case_id = receipt['case']
            require(case_id not in results, 'multiple mechanism results for one registered fixture')
            result = original.verify_case(plan, cases[case_id], folder)
            if exit_data.get('returncode') != 0:
                result['passed'] = False
                result['issues'].append('nonzero_godot_returncode')
            results[case_id] = result
            row |= {'status': 'mechanism_passed' if result['passed'] else 'mechanism_failed',
                    'physics_frames': result['physics_frames']}
        else:
            contents = log.read_text(encoding='utf8', errors='replace') if log.is_file() else ''
            row['status'] = 'startup_failure' if 'Parse Error:' in contents else 'execution_failure'
        ledger.append(row)
    require(len(ledger) <= plan['max_total_godot_launches'] and len(results) <= plan['budget']['godot_scenes'],
            'registered budget exceeded')
    return ledger, results


def launch(godot, plan, number, case=None):
    require(number <= plan['max_total_godot_launches'], 'no authorized Godot launches remain')
    folder = OUTPUT/'attempts'/f'{number:02}'
    folder.mkdir(parents=True, exist_ok=False)
    harness_paths = (original.RUNNER, 'full_pcg/godot/navigation_v2/acceptance_level.gd')
    harness = {}
    for path in harness_paths:
        copy = folder/Path(path).name
        copy.write_bytes((ROOT/path).read_bytes())
        harness[path] = file_hash(copy)
    env = dict(os.environ, APPDATA=str(folder/'appdata'), XDG_DATA_HOME=str(folder/'appdata'))
    args = [str(godot.resolve()), '--headless', '--fixed-fps', str(original.HZ),
            '--script', 'res://'+original.RUNNER]
    if case is None:
        args.extend(['--check-only', '--quit-after', '1'])
    else:
        args.extend(['--quit-after', str(original.MAX_FRAMES)])
        request = folder/'request.json'
        publish(request, case | {'schema': original.SCHEMA, 'combat': read(original.SOURCE_RUN/'config_snapshot.json')['combat'],
                                 'layout_scale': plan['layout_scale'], 'package': str(original.SOURCE_RUN/case['package']),
                                 'output': str(folder/'observation.json')})
        publish(folder/'attempt.json', {'case': case['case'], 'request_sha256': file_hash(request)})
        env['RATKING_NAV_ACCEPT'] = str(request)
    publish(folder/'launch.json', {'attempt': number, 'kind': 'mechanism' if case else 'syntax_check',
                                  'case': case['case'] if case else None, 'harness_sha256': harness})
    print(f"Godot launch {number}: {case['case'] if case else 'syntax check'}", flush=True)
    with (folder/'godot.log').open('w', encoding='utf8') as log:
        try:
            process = subprocess.run(args, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=30)
            exit_data = {'returncode': process.returncode}
        except (OSError, subprocess.TimeoutExpired) as error:
            exit_data = {'returncode': None, 'error': type(error).__name__}
    publish(folder/'exit.json', exit_data)


def summary(plan, ledger, cases):
    statuses = [entry['status'] for entry in ledger]
    accepted = len(cases) == len(plan['cases']) and all(case['passed'] for case in cases.values())
    return {'schema': SCHEMA, 'registration_sha256': file_hash(OUTPUT/'registration.json'),
            'navigation_implementation': plan['navigation_implementation'], 'mechanism_accepted': accepted,
            'evaluation_admitted': False, 'training_admitted': False, 'launches_used': len(ledger),
            'max_total_godot_launches': plan['max_total_godot_launches'], 'startup_failures': statuses.count('startup_failure'),
            'execution_failures': statuses.count('execution_failure'), 'syntax_checks_passed': statuses.count('syntax_check_passed'),
            'mechanisms_completed': len(cases), 'mechanism_failures': statuses.count('mechanism_failed'),
            'depthmap_calls': 0, 'battle_evaluations': 0, 'evolution_requests': 0, 'training_requests': 0,
            'attempts': ledger, 'cases': list(cases.values())}


def diagnose(plan, ledger, cases):
    """Keep a small trace excerpt and compare it with the archived same-map episodes."""
    failures = []
    offline = read(original.PROBES/'navigation_diff.json')
    for fixture in plan['cases']:
        case = cases.get(fixture['case'])
        if case is None or 'boss_chase_did_not_cross_exact_gate' not in case['issues']:
            continue
        attempt = next(entry['attempt'] for entry in ledger if entry['case'] == fixture['case']
                       and entry['status'] == 'mechanism_failed')
        raw = OUTPUT/'attempts'/f'{attempt:02}'/'observation.json'
        track = read(raw)['tracks'].get('boss_chase', [])
        if len(track) < 2:
            continue
        layout = read(original.SOURCE_RUN/fixture['package'])['layout']
        portal = next(p for p in layout['portals'] if p['id'] == fixture['portal'])
        positions = np.array([frame['xz'] for frame in track])
        plane = (positions - np.array(portal['center'])*plan['layout_scale']) @ np.array(portal['normal'])
        counts = Counter(tuple(frame['waypoint']) for frame in track[1:])
        episodes = original.SOURCE_RUN/'evaluation'/str(layout['seed'])/layout['layout_hash']/'episodes'
        history = []
        for episode_id, expected in sorted(read(episodes/'manifest.json')['episode_hashes'].items()):
            path = episodes/f'{episode_id}.json'
            require(file_hash(path) == expected, 'historical navigation comparison episode changed')
            episode = read(path)
            trajectory = np.array([episode['events'][0]['data']['boss'], *[frame['b'] for frame in episode['frames']]])
            crossed = original.portal_crossings(layout, trajectory, episode['layout_scale'], episode['physics_hz'])
            history.append({'episode': episode_id, 'sha256': expected,
                            'crossings': [record['t'] for record in crossed if record['portal'] == portal['id']],
                            'opened': [e['t'] for e in episode['events'] if e['kind'] == 'portal_open'
                                       and e['data'].get('id') == portal['id']]})
        difference = next(row['roles']['boss'] for row in offline['rows'] if row['node'] == fixture['node'])
        failures.append({'case': fixture['case'], 'observation_sha256': file_hash(raw), 'native_chase_ticks': len(track)-1,
                         'signed_distance_range_m': [float(plane.min()), float(plane.max())],
                         'net_displacement_m': dist(track[0]['xz'], track[-1]['xz']),
                         'collision_ticks': sum(bool(frame.get('contacts')) for frame in track),
                         'waypoint_counts': [{'xz': pos, 'ticks': n} for pos, n in counts.most_common()],
                         'first_track_samples': track[:7], 'offline_boss_adjacency_changed': bool(
                             difference['added_pairs'] or difference['removed_pairs']), 'historical_episodes': history})
    return {'schema': 'phase68-navigation-passage-failures/1', 'cases': failures}


def execute(command, godot):
    with writer_lock(OUTPUT):
        plan = register()
        publish(OUTPUT/'registration.json', plan)
        ledger, cases = observations(plan)
        if command in ('check', 'run'):
            require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'Godot differs from the archived binary')
        if command == 'check':
            require(len(ledger) + len(plan['cases']) - len(cases) < MAX_LAUNCHES, 'save remaining slots for fixtures')
            launch(godot, plan, len(ledger)+1)
            ledger, cases = observations(plan)
            print(ledger[-1]['status'])
        if command == 'run':
            for case in plan['cases']:
                if case['case'] in cases:
                    continue
                launch(godot, plan, len(ledger)+1, case)
                ledger, cases = observations(plan)
                result = cases.get(case['case'])
                print(ledger[-1]['status'], result['issues'] if result else '', flush=True)
                if result is None:
                    break
        report = summary(plan, ledger, cases)
        if command == 'verify':
            require(read(OUTPUT/'mechanism_check.json') == report, 'published mechanism status differs from facts')
        elif command == 'diagnose':
            require(read(OUTPUT/'mechanism_check.json') == report, 'published mechanism status differs from facts')
            publish(OUTPUT/'failure_analysis.json', diagnose(plan, ledger, cases))
        else:
            publish(OUTPUT/f"status_after_{len(ledger):02}.json", report)
            if len(cases) == len(plan['cases']):
                publish(OUTPUT/'mechanism_check.json', report)
        print(f"{len(ledger)}/{MAX_LAUNCHES} launches, {len(cases)}/{len(plan['cases'])} scenes; "
              f"accepted={report['mechanism_accepted']}")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check', 'run', 'verify', 'diagnose'))
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    execute(args.command, args.godot)


if __name__ == '__main__':
    main()
