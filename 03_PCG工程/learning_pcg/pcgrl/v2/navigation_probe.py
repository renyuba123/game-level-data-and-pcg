"""Register and run the two approved, historical Boss gate probes."""

from argparse import ArgumentParser
from pathlib import Path
import os
import subprocess

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from ...evidence import verify_evidence
from .combat_audit import LEARNING, SOURCE
from .fixed_input import ENGINE_FILES


OUTPUT = LEARNING / 'phase68_navigation_fix_v1'
SOURCE_RUN = LEARNING / SOURCE
RUNNER = 'full_pcg/godot/diagnostics/probe_gate.gd'
PROBE_LEVEL = 'full_pcg/godot/diagnostics/probe_gate_level.gd'
CASES = [('root-01', 'gate_5', 'occlusion_1', 2211), ('root-02', 'gate_7', 'output_0', 902)]
SCHEMA = 'phase68-navigation-probe/1'
HZ = 60
MAX_FRAMES = 240


def prepare():
    registration = read(SOURCE_RUN / 'registration.json')
    configuration = read(SOURCE_RUN / 'config_snapshot.json')
    engine = {path: file_hash(ROOT / path) for path in ENGINE_FILES}
    require(all(registration['implementation'].get(k) == v for k, v in engine.items()),
            'frozen Godot scripts changed')
    nodes = {node['id']: node for node in read(SOURCE_RUN / 'edit_tree.json')['nodes']}
    cases = []
    for node, gate, episode_name, frame in CASES:
        evidence = verify_evidence(SOURCE_RUN, nodes[node], registration, configuration, None, full_episodes=True)
        package_path = SOURCE_RUN / evidence['packet']
        episode_path = (SOURCE_RUN / evidence['certificate']).parent / 'episodes' / f'{episode_name}.json'
        package, episode = read(package_path), read(episode_path)
        require(episode['physics_hz'] == HZ and episode['layout_scale'] == 1.5
                and episode['package_hash'] == package['package_hash'] and episode['combat'] == configuration['combat'],
                f'{node} source protocol mismatch')
        portal = next(p for p in package['layout']['portals'] if p['id'] == gate)
        anchors = next(p['points'] for p in package['links'] if p['portal'] == gate and p['role'] == 'boss')
        sample = episode['frames'][frame]
        boss = sample['b'] if node == 'root-01' else [x * episode['layout_scale'] for x in anchors[0]]
        cases.append(dict(case=node, portal=gate, portal_geometry=portal, source_frame_zero_based=frame,
                          package=package_path.relative_to(SOURCE_RUN).as_posix(), package_hash=package['package_hash'],
                          package_sha256=file_hash(package_path), episode=episode_path.relative_to(SOURCE_RUN).as_posix(),
                          episode_sha256=file_hash(episode_path), layout_scale=episode['layout_scale'],
                          boss_xz=boss, player_xz=sample['p'], boss_anchor_fixture=node == 'root-02',
                          query_shift_xz=[0.001, 0] if node == 'root-01' else [0, 0]))
    return dict(schema=SCHEMA, source=SOURCE_RUN.name, source_registration_sha256=file_hash(SOURCE_RUN/'registration.json'),
                source_config_sha256=file_hash(SOURCE_RUN/'config_snapshot.json'), scoring_hash=registration['scoring_hash'],
                godot_sha256=registration['tools']['godot'], engine_implementation=engine,
                probe_implementation={p: file_hash(ROOT/p) for p in (RUNNER, PROBE_LEVEL)},
                godot_budget=2, max_physics_frames=MAX_FRAMES, physics_hz=HZ, depthmap_budget=0, cases=cases)


def execute(godot):
    with writer_lock(OUTPUT):
        if (OUTPUT/'registration.json').is_file() and read(OUTPUT/'registration.json')['godot_budget'] <= len(list(OUTPUT.glob('raw/*/attempt.json'))):
            print('Both probe slots are spent. Inspect the frozen registration and offline evidence.')
            return
        plan = prepare()
        publish(OUTPUT / 'registration.json', plan)
        require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'Godot differs from the archived binary')
        for case in plan['cases']:
            folder = OUTPUT / 'raw' / case['case']
            folder.mkdir(parents=True, exist_ok=True)
            attempt, request, result = (folder / name for name in ('attempt.json', 'request.json', 'observation.json'))
            if attempt.exists():
                print(f"Already attempted {case['case']}; inspect the result and log.", flush=True)
                continue
            require(not result.exists() and len(list(OUTPUT.glob('raw/*/attempt.json'))) < plan['godot_budget'],
                    'Godot probe budget exhausted or output already present')
            episode = read(SOURCE_RUN / case['episode'])
            publish(request, case | {'schema': SCHEMA, 'combat': episode['combat'],
                                     'package': str(SOURCE_RUN / case['package']), 'output': str(result)})
            publish(attempt, {'case': case['case'], 'request_sha256': file_hash(request)})
            print(f"Godot mechanism probe {case['case']} {case['portal']}", flush=True)
            env = dict(os.environ, RATKING_NAVIGATION_PROBE=str(request), APPDATA=str(folder / 'appdata'),
                       XDG_DATA_HOME=str(folder / 'appdata'))
            with (folder / 'godot.log').open('w', encoding='utf8') as log:
                subprocess.run([str(godot.resolve()), '--headless', '--fixed-fps', str(HZ), '--quit-after', str(MAX_FRAMES),
                                '--script', 'res://' + RUNNER], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                               timeout=30, check=True)
            require(result.is_file(), f"{case['case']} failed to finish within the physics cap; inspect log")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('run',))
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    execute(args.godot)


if __name__ == '__main__':
    main()
