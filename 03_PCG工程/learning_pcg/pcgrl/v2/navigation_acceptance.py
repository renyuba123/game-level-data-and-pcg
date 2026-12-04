"""Run the five registered navigation fixtures, or recompute their evidence offline."""

from argparse import ArgumentParser
from math import dist, isclose
import os
from pathlib import Path
import subprocess

import numpy as np
from shapely.affinity import scale
from shapely.geometry import Point, shape

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import implementation, writer_lock
from ...bandit.trial import publish
from ...evidence import SCHEMA as COHORT_SCHEMA, evaluator_identity, verify_evidence
from .fixed_input_metrics import portal_crossings
from .navigation_diff import CANDIDATE, IMPLEMENTATION
from .navigation_probe import HZ, MAX_FRAMES, OUTPUT as PROBES, SOURCE_RUN


SCHEMA = 'phase68-navigation-acceptance/1'
OUTPUT = PROBES.with_name('phase68_navigation_acceptance_v1')
RUNNER = 'full_pcg/godot/navigation_v2/acceptance.gd'
FIXTURES = (
    ('root-01_gate_5', 'root-01', 'gate_5', 'stalled'),
    ('root-02_gate_7', 'root-02', 'gate_7', 'through'),
    ('root-03_gate_5', 'root-03', 'gate_5', 'normal'),
    ('root-02_gate_2', 'root-02', 'gate_2', 'break'),
    ('root-02_gate_5', 'root-02', 'gate_5', 'window'),
)
COMMON_CHECKS = {'frozen_package', 'navigation_ready', 'merge_factors'}
DOOR_CHECKS = {'initial_boss_blocked', 'native_smash_duration', 'opened_pair_synchronized',
               'chase_reaches_through_gate', 'unchanged_boss_start'}
REQUIRED = {
    'stalled': (DOOR_CHECKS, ('boss_chase',)),
    'through': (DOOR_CHECKS | {'initial_player_squeeze_required', 'squeeze_player_only', 'squeeze_resealed_before_smash'},
                ('player_squeeze', 'boss_chase')),
    'normal': ({'normal_paths_and_sweeps', 'no_smash_or_open'}, ('player_walk', 'boss_chase')),
    'break': (DOOR_CHECKS | {'initial_player_blocked', 'player_cannot_open_break'}, ('boss_chase', 'player_walk')),
    'window': ({'window_physically_closed', 'alternate_normal_route', 'ballistic_aperture',
                'native_vault_completed', 'window_stays_boss_blocked'}, ('player_vault',)),
}


def parking(package, gate, factor, combat):
    layout = package['layout']
    center = np.asarray(gate['center']) * factor
    walls = scale(shape(layout['walls']), factor, factor, origin=(0, 0))
    parking = {}
    for role, spawn_field in [('player', 'spawn'), ('boss', 'boss')]:
        radius = combat[role]['radius_m']
        spawn = np.asarray(layout[spawn_field]['position']) * factor
        points = np.asarray(package['navigation'][role]).mean(axis=1) * factor
        for p in sorted([spawn, *points], key=lambda p: (dist(p, spawn), *p)):
            if dist(p, center) < 3 or any(dist(p, q) < 2 for q in parking.values()):
                continue
            if walls.distance(Point(p)) < radius + .025:
                continue
            if any(dist(p, np.asarray(ob['position']) * factor) < ob['radius'] + radius + .025
                   for ob in layout['obstacles']):
                continue
            parking[role] = p.tolist()
            break
        require(role in parking, f'no isolated fixture placement for {role}')
    return parking


def prepare():
    prior = read(PROBES/'registration.json')
    offline = read(PROBES/'navigation_diff.json')
    registration = read(SOURCE_RUN/'registration.json')
    config = read(SOURCE_RUN/'config_snapshot.json')
    published_probes = read(PROBES/'probe_evidence.json')
    require(published_probes['cause_confirmed'] and offline['navigation_implementation'] == IMPLEMENTATION
            and offline['candidate_source_sha256'] == file_hash(ROOT/CANDIDATE), 'navigation candidate changed since approval')
    current = registration | {'implementation': implementation()}
    cohort = config | {'schema': COHORT_SCHEMA}
    require(evaluator_identity(current, cohort) == evaluator_identity(registration, cohort), 'historical evaluator files changed')
    require(digest(config['combat']) == registration['combat_hash'] and config['layout_scale'] == 1.5, 'combat or scale differs')
    nodes = {node['id']: node for node in read(SOURCE_RUN/'edit_tree.json')['nodes']}
    references = {case['case']: case for case in prior['cases']}
    packets = {node: verify_evidence(SOURCE_RUN, nodes[node], registration, config, None, full_episodes=True)['packet']
               for node in dict.fromkeys(fixture[1] for fixture in FIXTURES)}
    cases = []
    for case_id, node, portal_id, mode in FIXTURES:
        package = read(SOURCE_RUN/packets[node])
        gate = next(portal for portal in package['layout']['portals'] if portal['id'] == portal_id)
        require(gate['kind'] == ('through' if mode == 'stalled' else mode), f'{case_id} gate kind differs')
        endpoints = next(link['points'] for link in package['links'] if link['portal'] == portal_id and link['role'] == 'boss')
        start, target = (list(np.asarray(p)*config['layout_scale']) for p in endpoints)
        if mode in ('stalled', 'through'):
            source = references[node]
            require(source['package_sha256'] == file_hash(SOURCE_RUN/packets[node]), 'legacy control package differs')
            start, target = source['boss_xz'], source['player_xz']
        cases.append({'case': case_id, 'node': node, 'portal': portal_id, 'mode': mode, 'package': packets[node],
                      'package_hash': package['package_hash'], 'package_sha256': file_hash(SOURCE_RUN/packets[node]),
                      'boss_xz': start, 'player_xz': target,
                      'parking': parking(package, gate, config['layout_scale'], config['combat']),
                      'alternate_normal': 'gate_3' if mode == 'window' else None})
    implementation_files = (CANDIDATE, RUNNER, 'full_pcg/godot/navigation_v2/acceptance_level.gd')
    return {'schema': SCHEMA, 'navigation_implementation': IMPLEMENTATION, 'source': SOURCE_RUN.name,
            'source_registration_sha256': file_hash(SOURCE_RUN/'registration.json'),
            'diagnosis_sha256': file_hash(PROBES/'probe_evidence.json'),
            'offline_diff_sha256': file_hash(PROBES/'navigation_diff.json'),
            'godot_sha256': prior['godot_sha256'], 'layout_scale': config['layout_scale'],
            'combat_hash': registration['combat_hash'], 'scoring_hash': registration['scoring_hash'],
            'implementation_sha256': {path: file_hash(ROOT/path) for path in implementation_files},
            'budget': {'godot_scenes': 5, 'max_physics_frames': MAX_FRAMES, 'depthmap_calls': 0, 'battle_evaluations': 0,
                       'evolution_requests': 0, 'training_requests': 0}, 'physics_hz': HZ, 'cases': cases}


def verify_case(plan, case, folder):
    result_file = folder/'observation.json'
    request_file = folder/'request.json'
    log_file = folder/'godot.log'
    receipt = read(folder/'attempt.json')
    require(receipt == {'case': case['case'], 'request_sha256': file_hash(request_file)}, 'incorrect attempt receipt')
    request = read(request_file)
    require(all(request[k] == v for k, v in case.items() if k != 'package')
            and digest(request['combat']) == plan['combat_hash'] and request['layout_scale'] == plan['layout_scale'],
            'mechanism inputs differed from registration')
    if not result_file.is_file():
        return {'case': case['case'], 'passed': False, 'issues': ['missing_observation'],
                'log_sha256': file_hash(log_file) if log_file.is_file() else None}
    result = read(result_file)
    require(result['schema'] == SCHEMA and result['navigation_implementation'] == plan['navigation_implementation']
            and result['case'] == case['case'] and result['portal'] == case['portal'] and result['physics_hz'] == HZ
            and result['package_hash'] == case['package_hash'] and 0 <= result['physics_frames'] <= MAX_FRAMES,
            'Godot fixture identity or budget differed from registration')
    expected, expected_tracks = REQUIRED[case['mode']]
    checks = result['checks']
    issues = sorted(key for key in expected | COMMON_CHECKS if checks.get(key) is not True)
    pkg = read(SOURCE_RUN/case['package'])
    crossed = {}
    for key in expected_tracks:
        track = result['tracks'].get(key, [])
        positions = np.asarray([frame['xz'] for frame in track])
        crossings = []
        if len(track) > 1:
            ticks = [frame['tick'] for frame in track]
            require(ticks == list(range(ticks[0], ticks[-1]+1)), f'{key} missing physical frames')
            crossings = [p | {'t': p['t']+ticks[0]/HZ} for p in portal_crossings(pkg['layout'], positions,
                         plan['layout_scale'], HZ) if p['portal'] == case['portal']]
        if len(crossings) != 1:
            issues.append(f'{key}_did_not_cross_exact_gate')
        crossed[key] = {'crossings': crossings, 'start': track[0] if track else None, 'end': track[-1] if track else None}
    if case['mode'] == 'stalled' and crossed['boss_chase']['start'] and not isclose(
            dist(crossed['boss_chase']['start']['xz'], case['boss_xz']), 0, abs_tol=1e-6):
        issues.append('original_stall_coordinates_differ')
    text = log_file.read_text(encoding='utf-8')
    warnings = [line for line in text.splitlines() if 'WARNING:' in line and 'navigation' in line.casefold()]
    if warnings or any(marker in text for marker in ('SCRIPT ERROR:', 'Parse Error:')):
        issues.append('engine_navigation_or_script_error')
    geometry = result['geometry']
    return {'case': case['case'], 'passed': not issues, 'issues': issues, 'physics_frames': result['physics_frames'],
            'checks': checks, 'crossed': crossed, 'engine': result['engine'], 'engine_navigation_warnings': warnings,
            'geometry': geometry, 'events': result['events'],
            'raw_sha256': {p.name: file_hash(p) for p in (request_file, result_file, log_file)}}


def execute(command, godot):
    with writer_lock(OUTPUT):
        registration = OUTPUT/'registration.json'
        if command == 'run':
            plan = prepare()
            publish(registration, plan)
            require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'Godot differs from the archived binary')
        else:
            plan = read(registration)
            require(plan['schema'] == SCHEMA and plan['navigation_implementation'] == IMPLEMENTATION
                    and plan['budget']['godot_scenes'] == len(FIXTURES)
                    and file_hash(SOURCE_RUN/'registration.json') == plan['source_registration_sha256'],
                    'unexpected frozen registration')
        summaries = []
        for case in plan['cases']:
            folder = OUTPUT/'raw'/case['case']
            attempt = folder/'attempt.json'
            if command == 'run' and not attempt.exists():
                require(len(list(OUTPUT.glob('raw/*/attempt.json'))) < plan['budget']['godot_scenes'], 'Godot budget exhausted')
                folder.mkdir(parents=True, exist_ok=True)
                request = folder/'request.json'
                publish(request, case | {'schema': SCHEMA, 'combat': read(SOURCE_RUN/'config_snapshot.json')['combat'],
                                        'layout_scale': plan['layout_scale'], 'package': str(SOURCE_RUN/case['package']),
                                        'output': str(folder/'observation.json')})
                publish(attempt, {'case': case['case'], 'request_sha256': file_hash(request)})
                print(f"Godot acceptance {case['case']} ({case['mode']})", flush=True)
                env = dict(os.environ, RATKING_NAV_ACCEPT=str(request), APPDATA=str(folder/'appdata'),
                           XDG_DATA_HOME=str(folder/'appdata'))
                with (folder/'godot.log').open('w', encoding='utf-8') as log:
                    subprocess.run([str(godot.resolve()), '--headless', '--fixed-fps', str(HZ), '--quit-after', str(MAX_FRAMES),
                                    '--script', 'res://'+RUNNER], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   timeout=30, check=False)
            if not attempt.exists():
                break
            summary = verify_case(plan, case, folder)
            summaries.append(summary)
            print(case['case'], summary['passed'], summary['issues'], flush=True)
            if not summary['passed']:
                break
        passed = len(summaries) == len(FIXTURES) and all(case['passed'] for case in summaries)
        result = {'schema': SCHEMA, 'mechanism_accepted': passed, 'evaluation_admitted': False,
                  'training_admitted': False, 'cases': summaries,
                  'godot_attempts': len(list(OUTPUT.glob('raw/*/attempt.json'))),
                  'depthmap_calls': 0, 'battle_evaluations': 0, 'evolution_requests': 0, 'training_requests': 0}
        if command == 'verify':
            require(read(OUTPUT/'mechanism_check.json') == result, 'stored mechanism summary differs')
            print(f"Offline evidence verified. Mechanism accepted: {passed}.")
        else:
            publish(OUTPUT/'mechanism_check.json', result)
            require(passed, 'mechanism acceptance incomplete; inspect preserved evidence')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('run', 'verify'))
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    execute(args.command, args.godot)


if __name__ == '__main__':
    main()
