"""Train a bounded edit policy and compare it at certified terminal layouts."""

import argparse
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path
from random import Random
from time import perf_counter, process_time

import numpy as np

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read, write
from full_pcg.shell_pilot import eligible, load_packet
from full_pcg.single_parent.experiment import runtime_summary, writer_lock
from ..__main__ import OUTPUT
from ..bandit.__main__ import checked_warm_receipt, warm_history
from ..bandit.policy import EPS, reward, volume
from ..bandit.trial import EDIT_CONFIG, Evaluator, publish, registration
from ..evidence import SCHEMA, evaluator_identity
from .env import ShellEditEnv


POLICIES = ('random_two_step', 'greedy_two_step', 'historical_single_step', 'pcgrl')


def options(info):
    return np.flatnonzero(info['action_mask']).tolist()


def greedy(env, actions):
    return min(actions, key=lambda action: (-env.greedy(action), action))


def train(env, roots, config):
    values, visits, traces = defaultdict(float), Counter(), []
    for repeat in range(config['training_episodes_per_root']):
        for root, packet in roots:
            rng = Random(f"{config['seed']}:{repeat}:{root['seed']}:train")
            obs, info = env.reset(options={'start': (root, packet)})
            finished = False
            while not finished:
                state, actions = tuple(obs.tolist()), options(info)
                action = (rng.choice(actions) if rng.random() < config['training_exploration'] else
                          min(actions, key=lambda i: (-values[state, i], i)))
                obs, score, finished, _, info = env.step(action)
                future = 0. if finished else max(values[tuple(obs.tolist()), i] for i in options(info))
                old = values[state, action]
                values[state, action] = old + config['alpha'] * (score + config['discount'] * future - old)
                visits[state, action] += 1
            traces.append({'episode': len(traces), 'root_seed': root['seed'], 'steps': env.steps,
                           'return': sum(step['proxy_reward'] for step in env.steps)})
    learned = [{'state': key[0], 'action': key[1], 'value': values[key], 'visits': n}
               for key, n in sorted(visits.items())]
    return values, visits, traces, learned


def trial_path(method, env, root, packet, prior, values, visits, config):
    rng = Random(f"{config['seed']}:{root['seed']}:terminal")
    obs, info = env.reset(options={'start': (root, packet)})
    complete = False
    while not complete:
        actions = options(info)
        if method == 'random_two_step':
            action, mode = rng.choice(actions), 'uniform_masked'
        elif method == 'historical_single_step':
            action = 0 if 0 in actions else min(actions, key=lambda i: (-prior.mean(env.keys[i]), i))
            mode = 'single_step_prior'
        elif method == 'pcgrl':
            state = tuple(obs.tolist())
            seen = [i for i in actions if visits.get((state, i), 0) >= config['minimum_visits']]
            action, mode = ((min(seen, key=lambda i: (-values[state, i], i)), 'learned') if seen else
                            (greedy(env, actions), 'unseen_state_greedy'))
        else:
            action, mode = greedy(env, actions), 'greedy_proxy'
        obs, _, complete, _, info = env.step(action)
        env.steps[-1]['decision'] = mode
    terminal = env.parent['layout_hash']
    return {'root': root['id'], 'seed': root['seed'], 'method': method, 'start': root['layout_hash'],
            'terminal': terminal, 'terminal_genome': env.parent['genome'], 'steps': env.steps,
            'unused_edit_capacity': env.remaining,
            'proxy_return': sum(step['proxy_reward'] for step in env.steps)}, env.packet


def read_sources(config):
    bandit = OUTPUT / 'learning' / 'phase6_contextual_bandit_v1'
    bandit_config = read(ROOT / 'configs' / 'phase6_bandit_v1.json')
    require(file_hash(bandit / 'registration.json') == config['bandit_registration_sha256'] and
            file_hash(bandit / 'plan.json') == config['bandit_plan_sha256'], 'prospective source panel changed')
    prior_source = OUTPUT / 'learning' / bandit_config['source_trial']
    require(file_hash(prior_source / 'registration.json') == bandit_config['source_registration_sha256'] and
            file_hash(prior_source / 'plan.json') == bandit_config['source_plan_sha256'], 'training source changed')
    source_reg, source_spec = read(prior_source / 'registration.json'), read(prior_source / 'config_snapshot.json')
    bandit_reg, bandit_spec = read(bandit / 'registration.json'), read(bandit / 'config_snapshot.json')
    edits = read(EDIT_CONFIG)
    current, spec, tools, _ = registration(EDIT_CONFIG, edits, OUTPUT / 'learning' / edits['dataset_id'])
    identity = evaluator_identity(current, spec | {'schema': SCHEMA})
    require(identity == evaluator_identity(bandit_reg, bandit_spec | {'schema': SCHEMA}) ==
            evaluator_identity(source_reg, source_spec | {'schema': SCHEMA}), 'evaluation versions differ')
    train_plans = [p for p in read(prior_source / 'plan.json')['parents'] if p['split'] == 'train']
    train_roots = []
    for parent in train_plans[:config['train_roots']]:
        row, _ = checked_warm_receipt(prior_source, parent['id'], source_reg, source_spec)
        require(row['seed'] == parent['seed'] and row['layout_hash'] == parent['layout_hash'], 'changed training root')
        train_roots.append((row, load_packet(prior_source, row['layout_hash'])))
    test_roots, screened = [], []
    for parent in read(bandit / 'plan.json')['parents']:
        row, _ = checked_warm_receipt(bandit, parent['id'], bandit_reg, bandit_spec)
        require(row['seed'] == parent['seed'] and row['layout_hash'] == parent['layout_hash'], 'changed test root')
        screened.append({'id': row['id'], 'seed': row['seed'], 'status': row['status']})
        if eligible(row):
            test_roots.append((row, load_packet(bandit, row['layout_hash'])))
        if len(test_roots) == config['test_roots']:
            break
    require(len(train_roots) == config['train_roots'] and test_roots and
            not {p['seed'] for p, _ in train_roots} & {p['seed'] for p, _ in test_roots}, 'root split failed')
    _, prior, observations = warm_history(prior_source, bandit_config, edits['arms'])
    checkpoints = {'train_roots': [p['seed'] for p, _ in train_roots], 'test_roots': screened,
                   'historical_single_step_prior_sha256': digest(observations)}
    return current, spec, tools, edits['arms'], train_roots, test_roots, prior, checkpoints


def compare(outcomes, gate):
    by_method = {method: [row for row in outcomes if row['method'] == method] for method in POLICIES}
    count = len(by_method['pcgrl'])
    measures = {method: {'terminal_requests': len(rows), 'mean_hv': sum(r['terminal_hv'] for r in rows) / count,
                         'mean_terminal_proxy': sum(r['proxy_return'] for r in rows) / count,
                         'complete_rate': sum(r['status'] == 'COMPLETE_DRAFT' for r in rows) / count,
                         'mean_edits': sum(r['edits'] for r in rows) / count,
                         'two_edit_paths': sum(r['edits'] == 2 for r in rows)} for method, rows in by_method.items()}
    learned = by_method['pcgrl']
    visits = sum(r['learned_edits'] for r in learned)
    learned_share = visits / max(1, sum(r['edits'] for r in learned))
    diffs = {}
    for method in POLICIES[:-1]:
        peers = by_method[method]
        require(len(peers) == count and all(a['seed'] == b['seed'] for a, b in zip(learned, peers, strict=True)),
                'non-matching endpoints across methods')
        gaps = [a['terminal_hv'] - b['terminal_hv'] for a, b in zip(learned, peers, strict=True)]
        mean, win = sum(gaps) / count, sum(d > EPS for d in gaps) / count
        diffs[method] = {'mean_hv_advantage': mean, 'paired_win_rate': win,
                         'passes': mean >= gate['min_hv_advantage'] and win >= gate['min_paired_win_rate'] and
                         measures['pcgrl']['complete_rate'] >= measures[method]['complete_rate'] - gate['max_completeness_drop']}
    return {'methods': measures, 'comparisons': diffs, 'learned_edit_share': learned_share, 'parents': count,
            'passed': count >= gate['min_parents'] and learned_share >= gate['min_learned_edit_share'] and
            all(row['passes'] for row in diffs.values())}


def run(config_path, output, workers, verify=False):
    config = read(config_path)
    require(config['schema'] == 'phase6-pcgrl/1' and config['budget'] == 2, 'invalid two-step configuration')
    with writer_lock(output):
        if verify:
            require((output / 'metrics.json').is_file(), 'terminal trial has not finished')
        started, cpu = perf_counter(), process_time()
        registry, spec, tools, arms, train_roots, test_roots, prior, cohort = read_sources(config)
        spec = spec | {'schema': config['schema'], 'run_id': config['run_id']}
        registry |= {'run_id': config['run_id'], 'snapshot_hash': digest(spec), 'config_sha256': file_hash(config_path),
                     'source_registrations': {k: config[k] for k in ('bandit_registration_sha256', 'bandit_plan_sha256')},
                     'code': {path.name: file_hash(path) for path in (Path(__file__), Path(__file__).with_name('env.py'))},
                     'packages': {name: version(name) for name in ('gymnasium', 'numpy', 'pymoo')}, 'official_requests': 0}
        if (output / 'registration.json').exists():
            registry['git_commit'] = read(output / 'registration.json')['git_commit']
        publish(output / 'registration.json', registry)
        publish(output / 'config_snapshot.json', spec)
        publish(output / 'cohort.json', cohort)
        captured = set()

        def capture(layout):
            key = layout['layout_hash']
            if key not in captured:
                publish(output / 'layouts' / f'{key}.json', layout)
                captured.add(key)

        for _, packet in [*train_roots, *test_roots]:
            capture(packet['layout'])
        train_env = ShellEditEnv(config, arms, capture)
        values, visits, logs, table = train(train_env, train_roots, config)
        publish(output / 'training.json', {'proxy_only': True, 'episodes': logs, 'final_table': table,
                                          'counters': dict(train_env.count)})
        test_env = ShellEditEnv(config, arms, capture)
        schedule, jobs = [], {}
        bases = {p['seed']: p for p, _ in test_roots}
        for parent, packet in test_roots:
            for method in POLICIES:
                path, terminal = trial_path(method, test_env, parent, packet, prior, values, visits, config)
                if path['terminal'] != path['start']:
                    key = path['terminal']
                    row = {'id': key, 'seed': path['seed'], 'layout_hash': key, 'genome': path['terminal_genome']}
                    jobs[key] = (row, terminal)
                schedule.append(path)
        publish(output / 'decisions.json', schedule)
        if verify:
            require(all((output / 'requests' / f'{key}.json').is_file() for key in jobs),
                    'verification cannot execute new terminal measurements')
        geometry_runtime = {'elapsed_seconds': perf_counter()-started, 'cpu_seconds': process_time()-cpu}
        evaluator = Evaluator(output, registry, spec, tools)
        receipts = evaluator.batch(jobs.values(), workers)
        conditions = {row['conditions_hash'] for row in [*receipts.values(), *bases.values()]}
        require(len(conditions) == 1, 'terminal measures use different conditions')
        results = []
        for path in schedule:
            parent = bases[path['seed']]
            child = receipts.get(path['terminal'], parent)
            steps = path['steps']
            results.append({key: path[key] for key in ('method', 'seed', 'terminal', 'start', 'proxy_return')} |
                           {'status': child['status'], 'scores': child['scores'], 'result': child['outcomes'],
                            'certificate_sha256': child['certificate_sha256'], 'terminal_hv': reward([parent], child),
                            'edits': sum(step['operation'] is not None for step in steps),
                            'learned_edits': sum(step['decision'] == 'learned' and step['operation'] is not None for step in steps)})
        result = compare(results, config['gate'])
        shared_base = list(bases.values())
        result['common_panel_terminal_hv'] = {method: volume([*shared_base, *[
            receipts[r['terminal']] for r in results if r['method'] == method and r['terminal'] in receipts]])
            for method in POLICIES}
        result.update({'conditions_sha256': next(iter(conditions)), 'training_episodes': len(logs),
                       'training_geometry': dict(train_env.count), 'test_geometry': dict(test_env.count),
                       'logical_terminal_requests': len(results), 'distinct_new_terminal_measurements': len(receipts),
                       'official_requests': 0, 'outcomes': results})
        publish(output / 'metrics.json', result)
        write(output / 'runtime' / 'summary.json', runtime_summary(output) | {'geometry_invocation': geometry_runtime})
        print(f"Phase 6.5 gate passed: {result['passed']} | {len(receipts)} distinct terminal measurements", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('run', 'verify'))
    parser.add_argument('--config', type=Path, default=ROOT / 'configs' / 'phase6_pcgrl_v1.json')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--workers', type=int, default=8, choices=range(1, 9))
    args = parser.parse_args()
    output = args.output or OUTPUT / 'learning' / read(args.config)['run_id']
    run(args.config.resolve(), output.resolve(), args.workers, args.mode == 'verify')


if __name__ == '__main__':
    main()
