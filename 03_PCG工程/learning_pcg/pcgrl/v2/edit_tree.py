"""Measure a bounded depth-two edit tree using the existing certified evaluator."""

import argparse
from collections import Counter
import json
from pathlib import Path
from random import Random

import networkx as nx

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.scoring import default_config
from full_pcg.common import ROOT, digest, read, write
from full_pcg.shell_genome import graph, initial, proposals, realize
from full_pcg.shell_pilot import eligible, load_packet
from full_pcg.single_parent.experiment import runtime_summary, writer_lock
from ...__main__ import OUTPUT, csv_text, json_text
from ...bandit.policy import EPS, reward
from ...bandit.trial import EDIT_CONFIG, Evaluator, publish
from ...dataset import layout_features
from ...edit_gain.__main__ import child_packet, registration
from ...evidence import AXES, SCHEMA, evaluator_identity


LEARNING = OUTPUT/'learning'
V1 = LEARNING/'phase6_pcgrl_two_step_v1'


def bind_trial(config_path, config, output):
    require(config['schema'] == 'phase68-edit-tree/1' and
            (config['roots'], config['smoke_roots'], config['depth'], config['branching']) == (8, 2, 2, 2),
            'experimental budget must remain 8 roots, 2 smoke roots, depth 2 and width 2')
    diagnostic = LEARNING/'phase68_diagnosis_v1'/'manifest.json'
    require(diagnostic.is_file() and read(diagnostic)['new_evaluations'] == 0, 'verified V1 diagnostic is required')
    editing = read(EDIT_CONFIG)
    registry, spec, tools, blocked = registration(EDIT_CONFIG, editing, LEARNING/editing['dataset_id'])
    require(file_hash(V1/'registration.json') == config['expected_v1_registration_sha256'], 'V1 registration changed')
    identity = evaluator_identity(read(V1/'registration.json'), read(V1/'config_snapshot.json') | {'schema': SCHEMA})
    require(evaluator_identity(registry, spec | {'schema': SCHEMA}) == identity, 'current evaluator differs from V1')
    for name in ('phase6_contextual_bandit_v1', 'phase6_paired_edits_measured_v1'):
        blocked.update(row['seed'] for row in read(LEARNING/name/'plan.json')['parents'])
    blocked.update(spec['excluded_layout_seeds'])
    spec |= {'run_id': config['run_id'], 'schema': config['schema']}
    registry |= {'run_id': config['run_id'], 'config_sha256': file_hash(config_path), 'snapshot_hash': digest(spec),
                 'v1_registration_sha256': config['expected_v1_registration_sha256'],
                 'diagnosis_sha256': file_hash(diagnostic), 'scheduler_sha256': file_hash(Path(__file__)),
                 'logical_node_budget': 56, 'logical_battle_budget': 672, 'official_requests': 0}
    target = output/'registration.json'
    if target.exists():
        registry['git_commit'] = read(target)['git_commit']
    publish(output/'config_snapshot.json', spec)
    publish(target, registry)
    return registry, spec, tools, blocked


def profile(layout):
    f = layout_features(layout)
    adjacency = graph(layout)
    width, depth = f['f_width_m'], f['f_depth_m']
    return {'rooms': f['f_room_count'], 'cycles': f['f_cycle_count'],
            'left_share': f['f_left_net_m2']/(f['f_left_net_m2']+f['f_right_net_m2']),
            'aspect': width/depth, 'boss_reach': f['f_initial_boss_reach_ratio'],
            'left_right_edges': sum((a.startswith('left') and b.startswith('east')) or
                                    (b.startswith('left') and a.startswith('east')) for a,b in adjacency.edges),
            'region_degree': [adjacency.degree[r] if r in adjacency else 0
                              for r in ('hall', 'left_core', 'east_high')]}


def geometry_distance(a, b):
    return (abs(a['rooms']-b['rooms'])/3 + abs(a['cycles']-b['cycles'])/3 +
            2*abs(a['left_share']-b['left_share']) + .5*abs(a['aspect']-b['aspect']) +
            abs(a['boss_reach']-b['boss_reach']) + abs(a['left_right_edges']-b['left_right_edges'])/4 +
            sum(abs(x-y)/6 for x,y in zip(a['region_degree'], b['region_degree'], strict=True)))


def available_roots(config, blocked):
    candidates, refused = [], []
    for seed in Random(config['seed']).sample(range(100000, 2**31), config['max_root_draws']):
        if len(candidates) == config['geometry_pool']:
            break
        if seed in blocked:
            refused.append({'seed': seed, 'reason': 'previous_or_reserved_seed'})
            continue
        try:
            genotype = initial(seed)
            packet = realize(genotype)
        except ValueError as exc:
            refused.append({'seed': seed, 'reason': str(exc)})
            continue
        layout = packet['layout']
        candidates.append((seed, genotype, packet, profile(layout)))
        print(f'screened root {seed}', flush=True)
    require(len(candidates) == config['geometry_pool'], 'geometry-only root pool incomplete within budget')
    selected = [candidates[0]]
    while len(selected) < config['roots']:
        unused = [candidate for candidate in candidates if candidate[0] not in {x[0] for x in selected}]
        selected.append(max(unused, key=lambda c:(min(geometry_distance(c[3], item[3]) for item in selected), -c[0])))
    detail = [{'seed': seed, 'profile': f, 'layout_hash': packet['layout']['layout_hash']} for seed, _, packet, f in candidates]
    return selected, detail, refused


def expand(parent, packet, ancestors, config):
    actions = sorted(set(proposals(parent['genome'], packet['layout'])))
    rng = Random(f"{config['seed']}:{parent['id']}:{parent['layout_hash']}")
    rng.shuffle(actions)
    seen, attempted, picked, kinds = set(ancestors), [], [], set()
    for _ in range(min(len(actions), config['max_geometry_attempts_per_node'])):
        index = next((i for i, action in enumerate(actions) if action[0] not in kinds), 0)
        action = actions.pop(index)
        seed = rng.getrandbits(64)
        child_id = f"{parent['id']}.{len(picked)+1}"
        candidate = {'id': child_id, 'parent_id': parent['id'], 'seed': parent['seed'], 'action_seed': seed, 'action': action}
        row, child = child_packet(parent, packet, candidate)
        key = row.get('layout_hash')
        state = 'duplicate_or_ancestor' if key in seen else 'accepted' if child else row['status'].lower()
        attempted.append({'action': list(action), 'action_seed': seed, 'status': state,
                          'layout_hash': key, 'issue': row.get('issue')})
        if state != 'accepted':
            continue
        kinds.add(action[0])
        seen.add(key)
        row |= {'depth': parent['depth']+1, 'root_id': parent['root_id'], 'genome_hash': digest(row['genome']),
                'topology_changed': not nx.is_isomorphic(graph(packet['layout']), graph(child['layout'])),
                'before_layout_hash': parent['layout_hash']}
        picked.append((row, child))
        if len(picked) == config['branching']:
            break
    return picked, attempted, len(actions)+len(attempted)


def make_plan(config, blocked):
    selected, pool, refused = available_roots(config, blocked)
    nodes, checks = [], []
    for i, (seed, genotype, root_packet, dimension) in enumerate(selected):
        name = f'root-{i:02d}'
        root = {'id': name, 'root_id': name, 'seed': seed, 'depth': 0, 'parent_id': None, 'genome': genotype,
                'genome_hash': digest(genotype), 'layout_hash': root_packet['layout']['layout_hash'],
                'profile': dimension}
        nodes.append(root)
        parents = [(root, root_packet, {root['layout_hash']})]
        while parents:
            current, packet, ancestors = parents.pop(0)
            picked, attempts, action_count = expand(current, packet, ancestors, config)
            checks.append({'node': current['id'], 'available_actions': action_count, 'attempts': attempts,
                           'unused_child_slots': config['branching']-len(picked)})
            for child, part in picked:
                nodes.append(child)
                if child['depth'] < config['depth']:
                    parents.append((child, part, ancestors | {child['layout_hash']}))
        print(f'locked {name} | {sum(row["root_id"] == name for row in nodes)} evaluation nodes', flush=True)
    return {'nodes': nodes, 'geometry_checks': checks, 'root_screen_failures': refused, 'root_pool': pool}


def summarize(nodes, config):
    roots = [r for r in nodes if r['depth'] == 0]
    by_id = {r['id']: r for r in nodes}
    details = []
    for root in roots:
        family = [r for r in nodes if r['root_id'] == root['id']]
        level1 = [r for r in family if r['depth'] == 1 and r['marginal_hv'] is not None]
        level2 = [r for r in family if r['depth'] == 2 and r['marginal_hv'] is not None
                  and by_id[r['parent_id']]['marginal_hv'] is not None]
        single = max(level1, key=lambda n:(n['marginal_hv'], n['id']), default=None)
        two = max(level2, key=lambda n:(n['marginal_hv'], n['id']), default=None)
        gain = two['marginal_hv']-single['marginal_hv'] if two and single else None
        is_greedy = lambda n: single['marginal_hv']-by_id[n['parent_id']]['marginal_hv'] <= EPS
        greedy = max((n for n in level2 if is_greedy(n)), key=lambda n:n['marginal_hv'], default=None)
        other = max((n for n in level2 if not is_greedy(n)), key=lambda n:n['marginal_hv'], default=None)
        threshold = config['gate']['meaningful_nongreedy_hv']
        non_greedy = bool(other and greedy and other['marginal_hv']-max(single['marginal_hv'], greedy['marginal_hv']) >= threshold)
        details.append({'root': root['id'], 'seed': root['seed'], 'root_complete': eligible(root),
                        'best_single': single['id'] if single else None, 'best_single_hv': single['marginal_hv'] if single else None,
                        'best_two': two['id'] if two else None, 'best_two_hv': two['marginal_hv'] if two else None,
                        'signed_extra_hv': gain, 'greedy_two': greedy['id'] if greedy else None,
                        'greedy_two_hv': greedy['marginal_hv'] if greedy else None,
                        'non_greedy_two': other['id'] if other else None, 'non_greedy_two_hv': other['marginal_hv'] if other else None,
                        'meaningful_non_greedy': non_greedy})
    gains = [r['signed_extra_hv'] for r in details if r['signed_extra_hv'] is not None]
    by_depth = {}
    for depth in range(3):
        level = [r for r in nodes if r['depth'] == depth]
        complete = sum(eligible(row) for row in level)
        by_depth[str(depth)] = {'nodes': len(level), 'complete': complete, 'complete_rate': complete/len(level) if level else 0.0}
    mean_enrolled = sum(gains)/len(roots)
    gates = {'at_least_three_roots': sum(g > EPS for g in gains) >= config['gate']['improved_roots'],
             'mean_gain': mean_enrolled >= config['gate']['mean_extra_hv'],
             'meaningful_non_greedy': any(row['meaningful_non_greedy'] for row in details),
             'preserve_completeness': by_depth['2']['complete_rate'] >= by_depth['1']['complete_rate']-config['gate']['max_completeness_drop']}
    return {'roots': details, 'by_depth': by_depth, 'improved_roots': sum(g > EPS for g in gains),
            'comparable_roots': len(gains), 'mean_extra_hv_per_enrolled_root': mean_enrolled,
            'mean_extra_hv_comparable_roots': sum(gains)/len(gains) if gains else None,
            'gates': gates, 'passed': all(gates.values())}


def evaluate_nodes(output, evaluator, nodes, workers, verify):
    jobs = {}
    for row in nodes:
        key = row['layout_hash']
        if key not in jobs:
            saved = (output/'requests'/f'{key}.json').is_file()
            require(saved or not verify, f'no certified receipt for {key}')
            packet = load_packet(output, key) if saved else realize(row['genome'])
            require(packet['layout']['layout_hash'] == key and row['genome_hash'] == digest(row['genome']),
                    'registered genome/layout identity changed')
            jobs[key] = ({k:row[k] for k in ('seed', 'layout_hash')} | {'id': key}, packet)
    measured = evaluator.batch(jobs.values(), workers)
    require(len({row['conditions_hash'] for row in measured.values()}) == 1, 'measurements differ in protocol')
    roots = {r['id']:measured[r['layout_hash']] for r in nodes if r['depth'] == 0}
    weights = default_config()['display_weights']
    seen, for_report = set(), []
    for r in nodes:
        row = measured[r['layout_hash']]
        anchor = roots[r['root_id']]
        hv = reward([anchor], row) if eligible(anchor) and eligible(row) else None
        fields = {k:row[k] for k in ('status', 'scores', 'outcomes', 'missing', 'certificate_sha256', 'conditions_hash')}
        fields |= {'marginal_hv': hv, 'Q': sum(row['scores'][axis]*weights[axis] for axis in AXES) if eligible(row) else None,
                   'shared_layout': r['layout_hash'] in seen}
        seen.add(r['layout_hash'])
        for_report.append(r | fields)
    return for_report


def run(config_path, output, command, workers):
    config = read(config_path)
    with writer_lock(output):
        registry, spec, tools, blocked = bind_trial(config_path, config, output)
        plan = output/'plan.json'
        if not plan.exists():
            require(command == 'smoke', 'run the two-root smoke first')
            publish(plan, make_plan(config, blocked))
        publish(output/'plan_hash.json', {'sha256': file_hash(plan)})
        schedule = read(plan)
        roots = [r['id'] for r in schedule['nodes'] if r['depth'] == 0]
        selection = set(roots[:config['smoke_roots']] if command == 'smoke' else roots)
        remaining = [n for n in schedule['nodes'] if n['root_id'] in selection]
        limit = len(selection)*(1+config['branching']+config['branching']**2)
        require(len(remaining) <= limit <= registry['logical_node_budget'], 'precommitted node budget exceeded')
        if command != 'smoke':
            require(read(output/'smoke.json')['passed'], 'smoke acceptance is required')
        evaluator = Evaluator(output, registry, spec, tools)
        nodes = evaluate_nodes(output, evaluator, remaining, workers, command == 'verify')
        counts = runtime_summary(output)
        write(output/'runtime'/'summary.json', counts)
        if command == 'smoke':
            passed = all(sum(n['root_id'] == key and n['depth'] == 1 for n in nodes) == 2 and
                         any(n['root_id'] == key and n['depth'] == 2 for n in nodes) for key in selection)
            publish(output/'smoke.json', {'passed': passed, 'roots': sorted(selection), 'logical_nodes': len(nodes),
                                         'measured_nodes': len({r['layout_hash'] for r in nodes}),
                                         'certificate_hashes': {r['id']:r['certificate_sha256'] for r in nodes}})
            print(f'Smoke passed: {passed} | nodes {len(nodes)}', flush=True)
            return
        by_id = {r['id']:r for r in nodes}
        durations = {}
        for log in (output/'runtime').glob('*.jsonl'):
            for line in log.read_text(encoding='utf-8').splitlines():
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if entry['stage'] == 'bandit_request' and entry['status'] == 'complete':
                    durations[entry['request']] = entry['seconds']
        result = summarize(nodes, config)
        tree = {'nodes': [r | {'measured_seconds': durations.get(r['layout_hash'])} for r in nodes],
                'root_summary': result, 'geometry_checks': schedule['geometry_checks'], 'root_pool': schedule['root_pool']}
        publish(output/'edit_tree.json', tree)
        from ...edit_gain.analysis import publish as atomic_files
        transitions = [{'parent': n['parent_id'], 'child': n['id'], 'root': n['root_id'], 'action': n['action'],
                        'seed': n['action_seed'], 'before': n['before_layout_hash'], 'after': n['layout_hash'],
                        'signed_hv': n['marginal_hv']-by_id[n['parent_id']]['marginal_hv'] if
                        n['marginal_hv'] is not None and by_id[n['parent_id']]['marginal_hv'] is not None else None,
                        'evidence': n['status']} for n in nodes if n['parent_id']]
        atomic_files(output, {'transitions.jsonl': ''.join(json_text(row)+'\n' for row in transitions).encode(),
                              'sequence_metrics.csv': csv_text(result['roots']).encode()})
        stats = counts['counts']
        manual = {'official_requests': 0, 'logical_nodes': len(nodes), 'logical_battles_requested': len(nodes)*12,
                  'unique_evaluated_layouts': len({n['layout_hash'] for n in nodes}),
                  'measured_battles': stats.get('godot_episodes_certified', 0), 'depthmap_cli': stats.get('depthmap:complete', 0),
                  'precheck_status_counts': dict(Counter(a['status'] for r in schedule['geometry_checks'] for a in r['attempts'])),
                  'unused_child_slots': sum(r['unused_child_slots'] for r in schedule['geometry_checks']),
                  'evidence_counts': dict(Counter(r['status'] for r in nodes)), 'passed': result['passed'],
                  'plan_sha256': file_hash(plan), 'formal_admission_changed': False}
        require(manual['logical_nodes'] <= 56 and manual['logical_battles_requested'] <= 672, 'trial exceeded budget')
        publish(output/'evaluation_manifest.json', manual)
        print(f"Gate passed: {result['passed']} | {len(nodes)} logical nodes | {manual['measured_battles']} Godot battles", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('smoke', 'run', 'verify'))
    parser.add_argument('--config', type=Path, default=ROOT/'configs'/'phase68_edit_tree_v1.json')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--workers', type=int, default=8, choices=range(1,9))
    args = parser.parse_args()
    out = args.output or LEARNING/read(args.config)['run_id']
    run(args.config.resolve(), out.resolve(), args.command, args.workers)


if __name__ == '__main__':
    main()
