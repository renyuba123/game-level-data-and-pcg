"""Register and execute the nine isolated nav3 battle pairs."""

from argparse import ArgumentParser
from math import isclose
import os
from pathlib import Path
import subprocess

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.godot_measurements import audit_resources
from combat_pcg.scoring import default_config
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from ...evidence import verify_evidence
from . import navigation_waypoints as mechanism
from .navigation_acceptance import SOURCE_RUN


BACKEND = 'combat-batch/godot-nav3'
OUTPUT = mechanism.OUTPUT.with_name('phase68_nav3_battle_pilot_v1')
RUNNER = mechanism.SUBDIR + 'run_battle_pilot.gd'
ADAPTER = mechanism.SUBDIR + 'auto_combat_level.gd'
NODES = ('root-01', 'root-02', 'root-03')
POLICIES = ('output', 'occlusion', 'supply')
MAX_EPISODES = 9
MAX_LAUNCHES = 13


def register(nodes_requested=NODES, seeds=(0,)):
    plan = mechanism.register()
    passed = read(mechanism.OUTPUT/'mechanism_check.json')
    registered = read(mechanism.OUTPUT/'candidate_registration.json')
    require(passed['mechanism_accepted'] and len(passed['matrix']) == 5 and
            registered == mechanism.candidate_registration(plan), 'mechanism admission or candidate identity changed')
    source_claim = read(SOURCE_RUN/'registration.json')
    config = read(SOURCE_RUN/'config_snapshot.json')
    require(digest(default_config()) == source_claim['scoring_hash'], 'scoring rules differ from the archived run')
    nodes = {row['id']: row for row in read(SOURCE_RUN/'edit_tree.json')['nodes']}
    implementation = {path: file_hash(ROOT/path) for path in (RUNNER, ADAPTER, mechanism.CANDIDATE)}
    pairs = []
    for node in nodes_requested:
        evidence = verify_evidence(SOURCE_RUN, nodes[node], source_claim, config, None, full_episodes=True)
        package = SOURCE_RUN/evidence['packet']
        case_folder = (SOURCE_RUN/evidence['certificate']).parent/'episodes'
        manifest = read(case_folder/'manifest.json')
        recipe = manifest['recipe']
        require(recipe['backend'] == 'combat-batch/godot-1' and recipe['capture_controls'], 'unexpected historical backend')
        for policy, seed in ((policy, seed) for policy in POLICIES for seed in seeds):
            case_id = f'{policy}_{seed}'
            path = case_folder/f'{case_id}.json'
            archived = read(path)
            old_hash = manifest['episode_hashes'][case_id]
            require(file_hash(path) == old_hash and archived['case_id'] == case_id
                    and archived['ability'] == recipe['ability'] and len(archived['inputs']) == len(archived['frames']),
                    'wrong historical controls or evidence')
            case = {'id': case_id, 'policy': policy, 'seed': seed, 'decision_variant': recipe['decision_variant'],
                    'ability': archived['ability']}
            identity = {'backend': BACKEND, 'cache_namespace': registered['cache_namespace_sha256'],
                        'implementation_sha256': implementation, 'base_recipe_sha256': digest(recipe), 'case': case,
                        'scoring_hash': source_claim['scoring_hash']}
            pairs.append({'id': f'{node}/{case_id}', 'node': node, 'case': case,
                          'package': str(package.relative_to(SOURCE_RUN).as_posix()),
                          'package_hash': archived['package_hash'], 'layout_hash': archived['layout_hash'],
                          'historical_sha256': old_hash, 'historical': path.relative_to(SOURCE_RUN).as_posix(),
                          'historical_certificate_sha256': evidence['certificate_sha256'], 'cache_key': digest(identity)})
    return {'schema': 'phase68-nav3-battle-pilot/1', 'backend': BACKEND, 'source': SOURCE_RUN.name,
            'source_registration_sha256': file_hash(SOURCE_RUN/'registration.json'), 'godot_sha256': plan['godot_sha256'],
            'combat_hash': plan['combat_hash'], 'scoring_hash': plan['scoring_hash'], 'layout_scale': plan['layout_scale'],
            'physics_hz': plan['physics_hz'], 'navigation_implementation': mechanism.IMPLEMENTATION,
            'candidate_registration_sha256': file_hash(mechanism.OUTPUT/'candidate_registration.json'),
            'mechanism_check_sha256': file_hash(mechanism.OUTPUT/'mechanism_check.json'), 'implementation_sha256': implementation,
            'budget': {'effective_battles': MAX_EPISODES, 'godot_launches': MAX_LAUNCHES, 'depthmap_calls': 0,
                       'evolution_requests': 0, 'training_requests': 0}, 'pairs': pairs}


def validate_episode(plan, pair, path):
    result = read(path)
    historical = read(SOURCE_RUN/pair['historical'])
    require(result['schema'] == plan['backend'] and result['case_id'] == pair['case']['id']
            and result['cache_key'] == pair['cache_key'] and result['case'] == pair['case']
            and result['navigation_implementation'] == plan['navigation_implementation'], 'wrong pilot case or cache entry')
    require(all(result[k] == historical[k] for k in ('package_hash', 'layout_hash', 'physics_hz', 'layout_scale',
                                                     'combat', 'ability', 'controls_version', 'telemetry'))
            and result['events'][0] == historical['events'][0], 'paired battle protocol or spawn differed')
    require(isclose(result['boss_merge_factor'], .01, abs_tol=1e-6) and isclose(result['player_merge_factor'], .1, abs_tol=1e-6),
            'wrong live merge factor')
    frames = result['frames']
    require(len(frames) == len(result['navigation']) == len(result['inputs']) > 0
            and all(row['step'] == i and row['boss_after'] == frames[i-1]['b'] and row['selection']
                    for i, row in enumerate(result['navigation'], 1)), 'nav3 telemetry is incomplete')
    require(result['result'] in {'victory', 'death', 'timeout'} and result['result'] == result['events'][-1]['kind']
            and result['events'][-1]['step'] == len(frames) and isclose(result['duration_s'], len(frames)/plan['physics_hz'])
            and len(frames) <= round(result['combat']['simulation']['time_limit_s'] * plan['physics_hz']) + 2,
            'missing legal terminal state')
    audit_resources(result, result['combat'], read(SOURCE_RUN/pair['package']))
    return result


def ledger(plan, output=OUTPUT):
    pairs = {pair['id']: pair for pair in plan['pairs']}
    attempts, episodes = [], {}
    for filename in sorted((output/'attempts').glob('*/launch.json'), key=lambda path: int(path.parent.name)):
        folder = filename.parent
        log = folder/'godot.log'
        row = read(filename)
        result = folder/'episode.json'
        require(row['number'] == len(attempts)+1 and row['implementation_sha256'] == plan['implementation_sha256'],
                'budget ledger or implementation changed')
        if row['pair']:
            require(row['request_sha256'] == file_hash(folder/'request.json'), 'battle request changed')
        row |= read(folder/'exit.json') if (folder/'exit.json').exists() else {'returncode': None}
        row['godot_log_sha256'] = file_hash(log) if log.exists() else None
        if result.exists():
            require(row['pair'] in pairs and row['pair'] not in episodes, 'duplicate complete nav3 battle')
            validate_episode(plan, pairs[row['pair']], result)
            episodes[row['pair']] = result
            row['episode_sha256'] = file_hash(result)
        row['status'] = ('battle_complete' if result.exists() else
                         'syntax_passed' if row['pair'] is None and row['returncode'] == 0 else 'launch_failed')
        attempts.append(row)
    require(len(episodes) <= plan['budget']['effective_battles'] and len(attempts) <= plan['budget']['godot_launches'],
            'pilot budget exceeded')
    return attempts, episodes


def launch(godot, plan, number, pair=None, output=OUTPUT):
    require(number <= plan['budget']['godot_launches'], 'Godot launch cap reached')
    folder = output/'attempts'/f'{number:02}'
    folder.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, APPDATA=str(folder/'appdata'), XDG_DATA_HOME=str(folder/'appdata'))
    command = [str(godot.resolve()), '--headless', '--fixed-fps', str(plan['physics_hz']), '--script', 'res://'+RUNNER]
    receipt = {'number': number, 'pair': pair['id'] if pair else None, 'implementation_sha256': plan['implementation_sha256']}
    if pair:
        request = folder/'request.json'
        publish(request, {'schema': BACKEND, 'case': pair['case'], 'combat': read(SOURCE_RUN/'config_snapshot.json')['combat'],
                          'package': str(SOURCE_RUN/pair['package']), 'package_hash': pair['package_hash'],
                          'cache_key': pair['cache_key'], 'layout_scale': plan['layout_scale'], 'output': str(folder/'episode.json')})
        receipt['request_sha256'] = file_hash(request)
        env['RATKING_NAV3_BATTLE'] = str(request)
    else:
        command.extend(['--check-only', '--quit-after', '1'])
    publish(folder/'launch.json', receipt)
    print(f"Godot nav3 {number}: {receipt['pair'] or 'syntax check'}", flush=True)
    with (folder/'godot.log').open('w', encoding='utf8') as log:
        try:
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=120)
            status = {'returncode': result.returncode}
        except (OSError, subprocess.TimeoutExpired) as error:
            status = {'returncode': None, 'error': type(error).__name__}
    publish(folder/'exit.json', status)


def run(command, godot, only=None):
    with writer_lock(OUTPUT):
        plan = register()
        registration = OUTPUT/'registration.json'
        if command == 'verify' or registration.exists():
            require(read(registration) == plan, 'pilot registration differs from current sources')
        else:
            publish(registration, plan)
        attempts, raw = ledger(plan)
        if command in ('check', 'run'):
            require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'wrong Godot version')
        if command == 'check':
            require(len(attempts)+MAX_EPISODES-len(raw) < MAX_LAUNCHES, 'reserve remaining launches for registered battles')
            launch(godot, plan, len(attempts)+1)
            attempts, raw = ledger(plan)
            require(attempts[-1]['status'] == 'syntax_passed', 'Godot syntax check failed')
        if command == 'run':
            require(only is None or only in {p['id'] for p in plan['pairs']}, 'unknown pair')
            for pair in plan['pairs']:
                pair_id = pair['id']
                if pair_id in raw or (only is not None and only != pair_id):
                    continue
                require(len(raw) < MAX_EPISODES, 'nine valid battles already recorded')
                launch(godot, plan, len(attempts)+1, pair)
                attempts, raw = ledger(plan)
                require(pair_id in raw, 'no valid episode; inspect retained log before a retry')
                episode = read(raw[pair_id])
                print(pair_id, episode['result'], flush=True)
                from .nav3_battle_metrics import evidence

                proof, _ = evidence(episode, read(SOURCE_RUN/pair['package']),
                                    (raw[pair_id].parent/'godot.log').read_text(encoding='utf8'))
                require(not proof['door_violations'] and not any(proof['wall_interior_frames'].values()),
                        'potential physical or door-state violation; inspect the retained battle before continuing')
        print(f'{len(raw)}/{MAX_EPISODES} complete nav3 battles; {len(attempts)} Godot launches')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check', 'run', 'verify'))
    parser.add_argument('--pair')
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    run(args.command, args.godot, args.pair)


if __name__ == '__main__':
    main()
