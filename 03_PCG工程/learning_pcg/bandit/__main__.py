"""Run or verify the Phase 6.4 prospective sequential comparison."""

import argparse
from collections import Counter
from pathlib import Path

import networkx as nx

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read, write
from full_pcg.shell_genome import graph
from full_pcg.shell_pilot import eligible, load_packet
from full_pcg.single_parent.experiment import runtime_summary, writer_lock
from ..__main__ import OUTPUT
from ..evidence import verify_evidence
from .policy import EPS, OperatorModel, choose, context, front, novelty_count, reward, volume
from .trial import EDIT_CONFIG, METHODS, Evaluator, evidence_status, offers, publish, registered_plan, setup


def checked_warm_receipt(source, key, registry, spec):
    row = read(source / 'requests' / f'{key}.json')
    if row['layout_hash'] is None:
        require(row['status'] in ('INVALID', 'UNAVAILABLE'), f'inconsistent rejected offer {key}')
        return row, None
    proof = verify_evidence(source, row, registry, spec, None)
    require(row['certificate_sha256'] == proof['certificate_sha256'] and
            row['conditions_hash'] == digest(proof['identity']) and row['status'] == evidence_status(proof['summary']) and
            all(row[k] == proof['summary'][k] for k in ('scores', 'outcomes', 'missing', 'violations')),
            f'warm receipt differs: {key}')
    return row, proof['layout']


def warm_history(source, config, arms):
    registry, spec = read(source / 'registration.json'), read(source / 'config_snapshot.json')
    require(file_hash(EDIT_CONFIG) == registry['config_sha256'], 'warm source operator configuration changed')
    models = tuple(OperatorModel(arms, config) for _ in range(2))
    roots = []
    for parent in read(source / 'plan.json')['parents']:
        if parent['split'] != 'train':
            continue
        row, layout = checked_warm_receipt(source, parent['id'], registry, spec)
        require(row['seed'] == parent['seed'] and row['layout_hash'] == parent['layout_hash'], 'warm seed changed')
        if eligible(row):
            roots.append((parent, row, layout))
    history = []
    size = config['parents_per_round']
    for index in range(0, len(roots), size):
        section = roots[index:index+size]
        anchors = front([row for _, row, _ in section])
        for plan, parent, layout in section:
            for offer in plan['children']:
                child, candidate = checked_warm_receipt(source, offer['id'], registry, spec)
                require(all(child[k] == v for k, v in offer.items()), 'warm offer differs from archived plan')
                if candidate is None:
                    continue  # Prospective policies also compete after the common geometry precheck.
                require(child['conditions_hash'] == parent['conditions_hash'], 'inconsistent warm conditions')
                features = context(parent, layout, offer)
                value = reward(anchors, child)
                for model in models:
                    model.record(offer['arm'], features, value)
                history.append({'id': child['id'], 'root_seed': parent['seed'], 'action': offer['action'],
                                'arm': offer['arm'], 'context': features, 'status': child['status'],
                                'anchor_ids': [p['id'] for p in anchors], 'reward': value,
                                'conditions_hash': child['conditions_hash'],
                                'certificate_sha256': child['certificate_sha256']})
    require(history, 'no compatible warm evidence')
    return (*models, history)


def objectives(row):
    return {key: row[key] for key in ('id', 'layout_hash', 'status', 'scores')}


def propose(schedule, parents, arms, model, prior, config, round_id, output):
    planned, jobs, contexts, cases = [], {}, {}, {}
    for parent in schedule:
        receipt = parents[parent['id']]
        if not eligible(receipt):
            planned.append({'parent': parent['id'], 'seed': parent['seed'], 'status': receipt['status'],
                            'fallback': 'parent_has_no_complete_four_axis_score', 'offers': [], 'decisions': {}})
            continue
        base = load_packet(output, parent['layout_hash'])
        offered, trace = offers(parent, base, arms, config)
        features = {arm: context(receipt, base['layout'], row) for arm, (row, _) in offered.items()}
        choices = {method: choose(method, features, arms, model, prior, config, round_id, parent['id'])
                   for method in METHODS}
        planned.append({'parent': parent['id'], 'seed': parent['seed'], 'status': receipt['status'],
                        'fallback': 'no_legal_offer' if not offered else 'single_legal_offer' if len(offered) == 1 else None,
                        'mask': {arm: arm in offered for arm in arms}, 'offers': trace, 'context': features,
                        'decisions': choices})
        contexts[parent['id']] = features
        cases[parent['id']] = base['layout']
        for choice in choices.values():
            if choice['arm'] is not None:
                row, packet = offered[choice['arm']]
                jobs[row['id']] = (row, packet)
                choice['request'] = row['id']
    return planned, jobs, contexts, cases


def summarize(rounds, novelty, gate):
    matched = [row for r in rounds for row in r['outcomes']]
    rankable = [row for row in matched if row['rankable']]
    comparisons = rankable or matched
    methods = {}
    for method in METHODS:
        results = [row['methods'][method] for row in comparisons]
        divisor = len(results) or 1
        methods[method] = {'requests': len(matched), 'informative_requests': len(rankable),
                           'mean_hv_gain': sum(row['reward'] for row in results) / divisor,
                           'effective_rate': sum(row['reward'] > EPS for row in results) / divisor,
                           'completeness': sum(row['status'] == 'COMPLETE_DRAFT' for row in results) / divisor,
                           'new_topology_classes': novelty_count(novelty[method]),
                           'arms': dict(Counter(row['methods'][method]['arm'] for row in matched))}
    gaps, checks = {}, {}
    for baseline in ('random', 'action_mean'):
        differences = [row['methods']['bandit']['reward'] - row['methods'][baseline]['reward'] for row in comparisons]
        win_rate = sum(item > EPS for item in differences) / (len(differences) or 1)
        gain = methods['bandit']['mean_hv_gain'] - methods[baseline]['mean_hv_gain']
        gaps[baseline] = {'mean_hv_advantage': gain, 'paired_win_rate': win_rate,
                          'wins': sum(item > EPS for item in differences),
                          'ties': sum(abs(item) <= EPS for item in differences)}
        checks[baseline] = {'gain_and_repeatability': gain >= gate['min_mean_hv_advantage'] and
                            win_rate >= gate['min_paired_win_rate'],
                            'completeness': methods['bandit']['completeness'] >=
                            methods[baseline]['completeness'] - gate['max_completeness_drop'],
                            'topology_coverage': methods['bandit']['new_topology_classes'] >=
                            methods[baseline]['new_topology_classes'] * gate['min_topology_coverage_ratio']}
    informative_rounds = sum(any(row['rankable'] for row in r['outcomes']) for r in rounds)
    enough = len(rankable) >= gate['min_rankable_parents'] and informative_rounds >= gate['min_rankable_rounds']
    return {'parent_decisions': len(matched), 'rankable_parents': len(rankable), 'rankable_rounds': informative_rounds,
            'methods': methods, 'comparisons': gaps, 'minimum_panel_passed': enough, 'checks': checks,
            'passed': enough and all(value for check in checks.values() for value in check.values())}


def run(config_path, output, workers, through=None, verify=False):
    config = read(config_path)
    last = config['rounds'] - 1 if through is None else through
    require(0 <= last < config['rounds'], 'requested round outside registered schedule')
    with writer_lock(output):
        if verify:
            require((output / 'metrics.json').exists(), 'trial is not complete')
        registry, spec, tools, excluded, source, arms = setup(config_path, config, output)
        schedule = registered_plan(output, config, arms, excluded)
        evaluator = Evaluator(output, registry, spec, tools)
        model, prior, history = warm_history(source, config, arms)
        publish(output / 'policy_registration.json',
                {'entry_sha256': file_hash(Path(__file__)), 'policy_sha256': file_hash(Path(__file__).with_name('policy.py')),
                 'warm_observations_sha256': digest(history), 'rounds': config['rounds'],
                 'official_requests': 0, 'optimizer_modified': False})
        publish(output / 'warm_observations.json', history)

        def seen_or_build(parent):
            key = parent['layout_hash']
            saved = output / 'requests' / f"{parent['id']}.json"
            require(not verify or saved.exists(), f'verification cannot generate or score {parent["id"]}')
            return parent, load_packet(output, key) if saved.exists() else realize(parent['genome'])

        parents = evaluator.batch((seen_or_build(parent) for parent in schedule['parents']), workers)
        require(len({row['conditions_hash'] for row in parents.values()} |
                    {row['conditions_hash'] for row in history}) == 1, 'prospective and warm conditions differ')
        conditions = next(iter(parents.values()))['conditions_hash']
        rounds, novelty = [], {method: [] for method in METHODS}
        for i in range(last+1):
            roots = [parent for parent in schedule['parents'] if parent['round'] == i]
            anchors = front([parents[row['id']] for row in roots])
            rows, jobs, contexts, layouts = propose(roots, parents, arms, model, prior, config, i, output)
            path = output / 'rounds' / f'{i:02d}_decisions.json'
            if verify:
                require(path.is_file() and all((output / 'requests' / f'{key}.json').is_file() for key in jobs),
                        'verification cannot seal new measurements')
            publish(path, {'round': i, 'front': [objectives(row) for row in anchors],
                           'start_hv': volume(anchors), 'warm_history_count': dict(prior.count),
                           'known_history_count': dict(model.count), 'registered_choices': rows})
            print(f"round {i} | {len(jobs)} distinct proposed children", flush=True)
            receipts = evaluator.batch(jobs.values(), workers)
            require(all(r['conditions_hash'] == conditions for r in receipts.values()), 'new receipt conditions differ')
            results = []
            for row in rows:
                choices = row['decisions']
                if not choices or choices['bandit']['arm'] is None:
                    continue
                observed = {}
                parent_id = row['parent']
                rankable = sum(row['mask'].values()) > 1
                for method, choice in choices.items():
                    child = receipts[choice['request']]
                    value = reward(anchors, child)
                    parent_graph = graph(layouts[parent_id])
                    child_graph = graph(jobs[child['id']][1]['layout'])
                    novel = not nx.is_isomorphic(parent_graph, child_graph)
                    if novel and eligible(child) and rankable:
                        novelty[method].append(child_graph)
                    observed[method] = {'arm': choice['arm'], 'propensity': choice['probability'],
                                        'reward': value, 'new_topology': novel, 'certificate_sha256': child['certificate_sha256'],
                                        'outcomes': child['outcomes'], **objectives(child)}
                results.append({'parent': parent_id, 'rankable': rankable, 'methods': observed})
            for result in results:
                chosen = result['methods']['bandit']
                model.record(chosen['arm'], contexts[result['parent']][chosen['arm']], chosen['reward'])
            record = {'round': i, 'decision_sha256': file_hash(path), 'distinct_child_measurements': len(receipts),
                      'checks': sum(len(row['offers']) for row in rows), 'outcomes': results,
                      'batch_hv': {method: volume([*anchors, *(receipts[row['methods'][method]['id']] for row in results)])
                                   for method in METHODS}, 'after_history_count': dict(model.count)}
            publish(output / 'rounds' / f'{i:02d}_outcomes.json', record)
            rounds.append(record)

        if last+1 == config['rounds']:
            result = summarize(rounds, novelty, config['gate'])
            result.update({'rounds': len(rounds), 'parent_requests': len(parents),
                           'complete_parents': sum(eligible(row) for row in parents.values()),
                           'warm_observations': len(history), 'logical_child_requests': result['parent_decisions'] * len(METHODS),
                           'distinct_child_measurements': sum(r['distinct_child_measurements'] for r in rounds),
                           'geometry_offers_checked': sum(r['checks'] for r in rounds),
                           'official_requests': 0, 'conditions_sha256': conditions})
            publish(output / 'metrics.json', result)
            print(f"Phase 6.4 gate passed: {result['passed']}", flush=True)
        write(output / 'runtime' / 'summary.json', runtime_summary(output))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('run', 'verify'))
    p.add_argument('--config', type=Path, default=ROOT / 'configs' / 'phase6_bandit_v1.json')
    p.add_argument('--output', type=Path)
    p.add_argument('--workers', type=int, choices=range(1, 9), default=8)
    p.add_argument('--through', type=int)
    args = p.parse_args()
    if args.mode == 'verify':
        require(args.through is None, 'verification covers all registered rounds')
    output = args.output or OUTPUT / 'learning' / read(args.config)['run_id']
    run(args.config.resolve(), output.resolve(), args.workers, args.through, args.mode == 'verify')


if __name__ == '__main__':
    main()
