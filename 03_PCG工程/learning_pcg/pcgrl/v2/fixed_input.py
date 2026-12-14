"""Run one bounded, certificate-pinned Godot replay pair per registered case."""

from argparse import ArgumentParser
import math
from pathlib import Path

from shapely.affinity import scale
from shapely.geometry import LineString, Point, shape

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.paired_replay import run_godot
from full_pcg.common import ROOT, digest, read, write
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from ...evidence import verify_evidence
from .combat_audit import LEARNING, SOURCE
from .fixed_input_metrics import extract_pair


OUTPUT = LEARNING/'phase68_fixed_input_diagnosis_v1'
CONFIG = ROOT/'configs'/'phase68_fixed_input_v1.json'
RUNNER = 'full_pcg/godot/replay_combat.gd'
ENGINE_FILES = [RUNNER, 'full_pcg/godot/replay_combat_level.gd', 'full_pcg/godot/combat_level.gd',
                'full_pcg/godot/layout_decoder.gd', 'project.godot']
KEYS = {'': (0, 0), 'W': (0, -1), 'A': (-1, 0), 'S': (0, 1), 'D': (1, 0)}


def angle_delta(target, current):
    return (target-current+math.pi) % math.tau-math.pi


def player_input(direction, heading, fire=False, interact=False):
    return {'move_direction': list(direction), 'heading': heading, 'bearing': heading, 'aim': fire, 'fire': fire,
            'interact': interact, 'reload': False, 'boss_velocity': [0, 0]}


def fixed_controls(case, archive, layout):
    hz = archive['physics_hz']
    prefix = case['prefix_ticks']
    inputs = archive['inputs']
    combat = archive['combat']
    require(0 <= prefix < len(inputs) and len(inputs) == len(archive['frames']), 'invalid fixed input prefix')
    at = archive['frames'][prefix-1] if prefix else None
    pos = list(at['p'] if prefix else archive['events'][0]['data']['player'])
    heading = inputs[prefix-1]['heading'] if prefix else layout['spawn']['heading_rad']
    turn = math.radians(combat['player']['turn_deg_per_s'])/hz
    walls = scale(shape(layout['walls']), archive['layout_scale'], archive['layout_scale'], origin=(0,0))
    commands, clearance = [], []
    for part in case['steps']:
        require(type(part['ticks']) is int and 0 < part['ticks'] <= 180 and set(part) <= {'ticks','move','aim_at','interact'},
                'unsupported player command')
        direction = KEYS[part.get('move','')]
        aim = part.get('aim_at')
        require(not (aim and direction != (0,0)), 'this study uses stationary firing only')
        if aim == 'visible_boss_at_branch':
            require(at and at['ready'] and at['escape_s'] is not None, 'archived branch was not ready to engage')
            aim = at['b']  # visible at the last unchanged frame; no future engine state is used
        if direction != (0,0):
            q = [a+b*part['ticks']*combat['player']['speed_mps']/hz for a,b in zip(pos,direction,strict=True)]
            leg = LineString([pos, q])
            obstacle_clearance = min((leg.distance(Point([x*archive['layout_scale'] for x in o['position']]))-o['radius']
                                      for o in layout['obstacles']), default=math.inf)
            gap = min(leg.distance(walls), obstacle_clearance)
            require(gap > combat['player']['radius_m'], 'planned straight leg violates static player clearance')
            clearance.append({'from': pos, 'to': q, 'minimum_wall_or_obstacle_clearance_m': gap})
            pos = q
        for _ in range(part['ticks']):
            shooting = False
            if aim is not None:
                desired = math.atan2(aim[1]-pos[1], aim[0]-pos[0])
                steer = angle_delta(desired,heading)
                heading += max(-turn,min(turn,steer))
                shooting = abs(angle_delta(desired,heading)) <= math.radians(4)
            commands.append(player_input(direction, heading, shooting, part.get('interact',False)))
    # The engagement cases resume the original tape, with the added action shifting its timeline.
    # The opening cases' recorded tape already ends at death. Leave legal neutral inputs after
    # the scripted route so Godot, rather than the length of the tape, determines the outcome.
    if case['hypothesis'] == 'engage':
        suffix = [dict(c) for c in inputs[prefix:]]
        for cmd in suffix:
            steer = angle_delta(cmd['heading'],heading)
            if abs(steer) <= turn+1e-9:
                break
            heading += max(-turn,min(turn,steer))
            cmd.update(heading=heading,bearing=heading,aim=False,fire=False)
    else:
        suffix = []
    horizon = math.ceil(combat['simulation']['time_limit_s']*hz)+2
    result = inputs[:prefix]+commands+suffix
    end_heading = result[-1]['heading']
    result = (result+[player_input(KEYS[''],end_heading)]*max(0,horizon-len(result)))[:horizon]
    return result, clearance, prefix+len(commands)


def prepare(source, output):
    spec, config = read(source/'config_snapshot.json'), read(CONFIG)
    reg = read(source/'registration.json')
    require(config['schema'] == 'phase68-fixed-input/1' and config['godot_budget'] == 8
            and len(config['cases']) == len({(c['node'],c['case']) for c in config['cases']}) == 4
            and [(x['node'],x['hypothesis']) for x in config['cases']] ==
                [('root-00','withdraw')]*2+[('root-01','engage')]*2,
            'unexpected registered case set')
    implementation = {k:file_hash(ROOT/k) for k in ENGINE_FILES}
    require(all(reg['implementation'].get(k)==v for k,v in implementation.items()), 'historical Godot code differs')
    nodes = {n['id']:n for n in read(source/'edit_tree.json')['nodes']}
    pair_specs, docs = [], {}
    for case in config['cases']:
        name = f"{case['node']}_{case['case']}"
        node = nodes[case['node']]
        evidence = verify_evidence(source, node, reg, spec, None, full_episodes=True)
        certificate = source/evidence['certificate']
        require(evidence['certificate_sha256']==node['certificate_sha256'], 'source certificate changed')
        episode_path = certificate.parent/'episodes'/f"{case['case']}.json"
        ep = read(episode_path)
        packet = read(source/evidence['packet'])
        require(ep['controls_version']=='direction-aim/2' and ep['combat']==spec['combat']
                and ep['layout_scale']==spec['layout_scale'] and ep['package_hash']==packet['package_hash'],
                'source replay protocol changed')
        alt, clearance, stop = fixed_controls(case, ep, packet['layout'])
        require(alt[:case['prefix_ticks']]==ep['inputs'][:case['prefix_ticks']], 'altered prefix')
        pair_specs.append(case | {'id': name, 'layout_hash':node['layout_hash'], 'package':evidence['packet'],
                                  'package_sha256':file_hash(source/evidence['packet']), 'original_episode':episode_path.relative_to(source).as_posix(),
                                  'original_episode_sha256':file_hash(episode_path), 'original_certificate_sha256':evidence['certificate_sha256'],
                                  'original_input_hash':digest(ep['inputs']), 'alternative_input_hash':digest(alt),
                                  'branch_end_ticks':stop, 'planned_centerline_clearance':clearance})
        docs[name] = (packet, ep, alt)
    return ({'schema':config['schema'], 'source':source.name, 'source_config_sha256':file_hash(source/'config_snapshot.json'),
             'source_registration_sha256':file_hash(source/'registration.json'), 'scoring_hash':reg['scoring_hash'],
             'plan_config_sha256':file_hash(CONFIG), 'engine_implementation':implementation,
             'godot_sha256':reg['tools']['godot'], 'godot_budget':8, 'depthmap_budget':0, 'evolution_budget':0,
             'pairs':pair_specs},docs)


def run_arm(godot, source, output, pair, mode, packet, ep, inputs):
    directory = output/'replays'/pair['id']/mode
    directory.mkdir(parents=True,exist_ok=True)
    attempt, request, result = (directory/name for name in ('attempt.json','request.json','replay.json'))
    spec = {'schema':'combat-replay/1', 'package':str(source/pair['package']), 'package_hash':packet['package_hash'],
            'output':str(result), 'combat':ep['combat'], 'dt':1/ep['physics_hz'], 'native_boss':True,
            'actor_collision':True, 'score_telemetry':True, 'layout_scale':ep['layout_scale'],
            'reaction_scale':ep.get('ability',{}).get('reaction_scale',1.0),
            'start_player':packet['layout']['spawn']['position'], 'start_boss':packet['layout']['boss']['position'], 'inputs':inputs}
    publish(request,spec)
    require(not attempt.exists() and not result.exists(), 'attempt slot already spent; inspect or verify the raw result')
    require(len(list((output/'replays').glob('*/*/attempt.json'))) < 8, 'Godot replay budget exhausted')
    publish(attempt,{'case':pair['id'], 'arm':mode, 'request_sha256':file_hash(request)})
    print(f"Godot fixed-input {pair['id']} {mode}",flush=True)
    run_godot(godot,request,directory/'godot.log')


def execute(command, source, output, godot):
    source,output = source.resolve(),output.resolve()
    require(not output.is_relative_to(source), 'output overlaps historical archive')
    with writer_lock(output):
        manifest, docs = prepare(source,output)
        registration = output/'fixed_input_plan.json'
        if command=='verify':
            require(registration.is_file(), 'fixed input trial not registered')
        publish(registration,manifest)
        if command=='prepare':
            print('Registered four replay pairs, zero Godot calls.')
            return
        if command=='run':
            require(godot.is_file() and file_hash(godot)==manifest['godot_sha256'], 'Godot binary differs from archive')
            for mode in ('original','alternative'):
                for pair in manifest['pairs']:
                    packet, ep, alternative = docs[pair['id']]
                    directory = output/'replays'/pair['id']
                    if mode=='alternative':
                        baseline = read(directory/'original'/'replay.json')
                        if not (baseline['frames']==ep['frames'] and baseline['events']==ep['events']
                                and baseline['result']==ep['result']):
                            print(f"Skipped alternative for {pair['id']}: original differed from archive.",flush=True)
                            continue
                    if not (directory/mode/'attempt.json').exists():
                        run_arm(godot,source,output,pair,mode,packet,ep,ep['inputs'] if mode=='original' else alternative)
        pairs = [extract_pair(output/'replays'/p['id'],p,*docs[p['id']]) for p in manifest['pairs']]
        results = {'schema':manifest['schema'], 'plan_sha256': file_hash(registration), 'pairs':pairs,
                   'godot_attempts':len(list((output/'replays').glob('*/*/attempt.json'))),
                   'depthmap_calls':0, 'evolution_requests':0}
        require(results['godot_attempts'] <= manifest['godot_budget'], 'invalid Godot budget')
        publish(output/'pair_evidence.json',results)
        for p in pairs:
            print(p['id'],[(k,v['result'],v['boss_hp_end']) for k,v in p['arms'].items()])


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('prepare','run','verify'))
    parser.add_argument('--source',type=Path,default=LEARNING/SOURCE)
    parser.add_argument('--output',type=Path,default=OUTPUT)
    parser.add_argument('--godot',type=Path,default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args=parser.parse_args()
    execute(args.command,args.source,args.output,args.godot)


if __name__=='__main__':
    main()
