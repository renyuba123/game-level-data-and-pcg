"""Predict single-edit gains from the parent and audit one-slot decisions."""

from collections import Counter, defaultdict
from io import BytesIO
from importlib.metadata import version
from itertools import chain
from math import dist
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

import joblib
import networkx as nx
import numpy as np
from scipy.stats import spearmanr
from sklearn.feature_extraction import DictVectorizer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.model_selection import GridSearchCV, GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import digest, read
from full_pcg.shell_genome import graph
from ..__main__ import csv_text, json_text
from ..evidence import AXES, verify_evidence
from ..surrogate.__main__ import conformal_radius


MIN_GAIN = 1e-12
COMPLETE = 'COMPLETE_DRAFT'


def edit_features(parent, layout, request):
    kind, a, b = request['action']
    rooms = {r['id']: r for r in layout['rooms']}
    adjacency = graph(layout)
    portals = [p for p in layout['portals'] if {p['a'], p['b']} == {a, b}]
    widths = [p['width'] for p in portals]
    spawn = layout['spawn']['position']
    distances = [dist(spawn, p['center']) if 'center' in p else
                 dist(spawn, [sum(parts) / 2 for parts in zip(*p['segment'])]) for p in portals]
    return {'action': kind, 'family': request['arm'], 'region': a.split('_', 1)[0], 'target': f'{a}|{b}',
            'area_a': rooms[a]['area'], 'area_b': rooms.get(b, {}).get('area', 0),
            'degree_a': adjacency.degree[a], 'degree_b': adjacency.degree[b] if b in adjacency else 0,
            'portals': len(portals), 'total_width': sum(widths),
            'nearest_opening_from_spawn': min(distances, default=np.nan),
            'special_openings': sum(p['kind'] != 'normal' for p in portals),
            'cycles': layout['topology']['cycles'], 'net_area': layout['metrics']['net_area'],
            'hall_aspect': layout['metrics']['hall_aspect'],
            **{f'parent_{axis}': parent['scores'][axis] if parent['scores'][axis] is not None else np.nan
               for axis in AXES}}


def delta(parent, child, axis):
    if child['scores'] is None or child.get('violations'):
        return None
    a, b = parent['scores'][axis], child['scores'][axis]
    return None if a is None or b is None else b - a


def gain(parent, child):
    """Marginal four-dimensional HV relative to the current parent alone."""
    a, b = np.asarray(parent) / 100, np.asarray(child) / 100
    return float(np.prod(b) - np.prod(np.minimum(a, b)))


def mean_model(rows):
    """Empirical shrinkage to action, family, then the training grand mean."""
    levels = defaultdict(list)
    for row in rows:
        for key in (('action', row['action'][0]), ('arm', row['arm']), ('all', '')):
            levels[key].append(row)
    fit = {}
    for (level, value), records in levels.items():
        fit[(level, value)] = {'n': len(records), 'complete': sum(r['status'] == COMPLETE for r in records),
                              'axes': {a: [r['delta'][a] for r in records if r['delta'][a] is not None] for a in AXES}}
    return fit


def previous_mean(table, row):
    group_keys = (('all', ''), ('arm', row['arm']), ('action', row['action'][0]))
    estimates = dict.fromkeys(AXES, 0.)
    probability = .5
    for key in group_keys:
        if key not in table:
            continue
        data = table[key]
        for axis in AXES:
            values = data['axes'][axis]
            estimates[axis] = float((sum(values) + 3 * estimates[axis]) / (len(values) + 3))
        probability = (data['complete'] + 3 * probability) / (data['n'] + 3)
    return estimates, probability


def fit_pipeline(estimator):
    return make_pipeline(DictVectorizer(sparse=False), SimpleImputer(keep_empty_features=True),
                         StandardScaler(), estimator)


def fit(train, config):
    result, alphas = {}, {}
    for axis in AXES:
        active = [r for r in train if r['delta'][axis] is not None]
        groups = [r['seed'] for r in active]
        require(len(set(groups)) >= 4, f'too few training parent groups for {axis}')
        model = GridSearchCV(fit_pipeline(Ridge()), {'ridge__alpha': config['ridge_alphas']},
                             scoring='neg_mean_absolute_error', cv=GroupKFold(4), n_jobs=1)
        model.fit([r['features'] for r in active], [r['delta'][axis] for r in active], groups=groups)
        result[axis], alphas[axis] = model.best_estimator_, model.best_params_['ridge__alpha']
    complete = [int(r['status'] == COMPLETE) for r in train]
    # A fixed small logistic model needs sufficient positives and negatives across roots.
    risk = None
    if all(sum(v == kind for v in complete) >= 5 and
           len({r['seed'] for r, x in zip(train, complete, strict=True) if x == kind}) >= 4 for kind in (0, 1)):
        risk = fit_pipeline(LogisticRegression(C=.1, max_iter=1000))
        risk.fit([r['features'] for r in train], complete)
    return result, risk, alphas


def root_readout(counts):
    return {'planned': len(counts), 'rankable': sum(len(x['choices']) >= 2 and x['baseline'] is not None for x in counts),
            'parent_status': dict(Counter(x['status'] for x in counts)),
            'child_status': dict(Counter(r['status'] for x in counts for r in x['all_children']))}


def check_receipt(output, row, registry, spec):
    proof = verify_evidence(output, row, registry, spec, None)
    summary = proof['summary']
    for field in ('scores', 'outcomes', 'missing', 'violations'):
        require(row[field] == summary[field], f'uncertified receipt {field}: {row["id"]}')
    expected = ('INVALID' if summary['violations'] else 'UNCERTAIN'
                if summary['missing'] or summary['outcomes'].get('victory', 0) < 2 else COMPLETE)
    require(row['status'] == expected and digest(proof['identity']) == row['conditions_hash']
            and proof['certificate_sha256'] == row['certificate_sha256'], f'receipt identity differs: {row["id"]}')
    return proof['layout']


def read_trials(output, config):
    schedule = read(output / 'plan.json')
    require(read(output / 'plan_hash.json')['sha256'] == file_hash(output / 'plan.json'), 'proposal schedule hash changed')
    registry = read(output / 'registration.json')
    require(registry['official_requests'] == 0 and digest(read(output / 'config_snapshot.json')) == registry['snapshot_hash'],
            'snapshot identity mismatch')
    parts = defaultdict(list)
    distinct = set()
    all_conditions = set()
    spec = read(output / 'config_snapshot.json')
    for parent in schedule['parents']:
        require(parent['seed'] not in distinct, 'duplicated parent across cohorts')
        distinct.add(parent['seed'])
        base = read(output / 'requests' / f"{parent['id']}.json")
        require(base['layout_hash'] == parent['layout_hash'], 'parent layout differs from schedule')
        before = check_receipt(output, base, registry, spec)
        complete = base['status'] == COMPLETE
        batch = {'root': parent['id'], 'seed': parent['seed'], 'status': base['status'],
                 'baseline': [base['scores'][key] for key in AXES] if complete else None,
                 'choices': [], 'all_children': []}
        for proposal in parent['children']:
            row = read(output / 'requests' / f"{proposal['id']}.json")
            require(all(row[key] == value for key, value in proposal.items()) and row['parent_id'] == base['id'],
                    f'proposal changed: {proposal["id"]}')
            batch['all_children'].append(row)
            if proposal['action'] is None:
                continue
            row['features'] = edit_features(base, before, row)
            row['delta'] = {axis: delta(base, row, axis) for axis in AXES}
            row['class_graph'] = None
            row['hv_gain'] = 0.
            if row['layout_hash']:
                after = graph(check_receipt(output, row, registry, spec))
                require(row['conditions_hash'] == base['conditions_hash'], 'parent/child evaluator differs')
                all_conditions.add(row['conditions_hash'])
                # Compare unlabeled graphs, not room IDs or portal attributes.
                if row['status'] == COMPLETE and not nx.is_isomorphic(graph(before), after):
                    row['class_graph'] = after
            if complete and row['status'] == COMPLETE:
                row['hv_gain'] = gain(batch['baseline'], [row['scores'][key] for key in AXES])
            batch['choices'].append(row)
        parts[parent['split']].append(batch)
    require(len(all_conditions) == 1 and all(len(parts[key]) == val for key, val in config['parents'].items()),
            'inconsistent evaluation conditions or cohort size')
    return parts, schedule, registry


def exact_topologies(rows):
    groups = []
    for row in rows:
        candidate = row['class_graph']
        if candidate is not None and not any(nx.is_isomorphic(candidate, g) for g in groups):
            groups.append(candidate)
    return len(groups)


def stats(rows):
    return {'mean_hv': float(np.mean([r['hv_gain'] for r in rows])),
            'effective_rate': float(np.mean([r['hv_gain'] > MIN_GAIN for r in rows])),
            'completeness': float(np.mean([r['status'] == COMPLETE for r in rows])),
            'topologies': exact_topologies(rows)}


def action_coverage(parts):
    summaries = {}
    for split, groups in parts.items():
        by_action = defaultdict(list)
        for group in groups:
            for row in group['all_children']:
                by_action[row['action'][0] if row['action'] else f"unavailable:{row['arm']}"].append(row)
        summaries[split] = {name: {'attempts': len(rows), 'roots': len({r['seed'] for r in rows}),
                                   'statuses': dict(Counter(r['status'] for r in rows)),
                                   'labels': {axis: sum(r.get('delta', {}).get(axis) is not None for r in rows)
                                              for axis in AXES}} for name, rows in sorted(by_action.items())}
    return summaries


def predict_rows(parts, model, risk, prior, config):
    holdouts = list(chain.from_iterable(parts[s] for s in ('validation', 'test')))
    for cohort in holdouts:
        for row in cohort['choices']:
            vector = [row['features']]
            row['prior'], row['prior_complete'] = previous_mean(prior, row)
            row['predicted'] = {axis: float(model[axis].predict(vector)[0]) for axis in AXES}
            row['predicted_complete'] = float(risk.predict_proba(vector)[0, 1]) if risk else row['prior_complete']
    calibration = [r for c in parts['validation'] for r in c['choices']]
    radii = {}
    for axis in AXES:
        available = [r for r in calibration if r['delta'][axis] is not None]
        roots = np.asarray([r['seed'] for r in available])
        errors = np.asarray([abs(r['delta'][axis] - r['predicted'][axis]) for r in available])
        count = len(set(roots))
        radii[axis] = (conformal_radius(errors, np.ones(len(errors)), roots, config['coverage'])[0]
                       if count and (count + 1) * config['coverage'] <= count else None)
    return radii


def predicted_gain(row, parent, method):
    child = np.clip(np.array(parent) + np.array([row[method][axis] for axis in AXES]), 0, 100)
    return gain(parent, child) * row['prior_complete' if method == 'prior' else 'predicted_complete']


def choose(rows, parent, method):
    return min(rows, key=lambda r: (-predicted_gain(r, parent, method), r['id']))


def screen_cohorts(cohorts, config, split):
    active = [c for c in cohorts if len(c['choices']) >= 2 and c['baseline'] is not None]
    require(active, f'no rankable complete parents in {split}')
    prior = [choose(c['choices'], c['baseline'], 'prior') for c in active]
    model = [choose(c['choices'], c['baseline'], 'predicted') for c in active]
    rng = Random(f"{config['seed']}:{split}:one-slot")
    random_runs = [stats([rng.choices(c['choices'], weights=[r['offer_count'] for r in c['choices']], k=1)[0]
                          for c in active]) for _ in range(config['random_repeats'])]
    expected = {key: float(np.mean([sample[key] for sample in random_runs])) for key in random_runs[0]}
    expected['mean_hv'], expected['effective_rate'], expected['completeness'] = [float(np.mean([
        np.average([metric(r) for r in c['choices']], weights=[r['offer_count'] for r in c['choices']])
        for c in active])) for metric in (lambda r: r['hv_gain'], lambda r: r['hv_gain'] > MIN_GAIN,
                                          lambda r: r['status'] == COMPLETE)]
    methods = {'random': expected, 'past_action_mean': stats(prior), 'learned': stats(model)}
    pairs, advantages = [], {}
    for idx, c in enumerate(active):
        values = np.array([r['hv_gain'] for r in c['choices']])
        weights = [r['offer_count'] for r in c['choices']]
        pairs.append({'root': c['root'], 'seed': c['seed'], 'learned': model[idx]['id'], 'history': prior[idx]['id'],
                      'model_gain': model[idx]['hv_gain'], 'history_gain': prior[idx]['hv_gain'],
                      'random_expected_gain': float(np.average(values, weights=weights)),
                      'random_expected_effective': float(np.average(values > MIN_GAIN, weights=weights))})
    for name, value, eff in (('random', 'random_expected_gain', 'random_expected_effective'),
                             ('past_action_mean', 'history_gain', None)):
        gains = np.array([p['model_gain'] - p[value] for p in pairs])
        effective = np.array([float(p['model_gain'] > MIN_GAIN) - (p[eff] if eff else float(p[value] > MIN_GAIN))
                              for p in pairs])
        generator = np.random.default_rng(config['seed'] + (1 if split == 'test' else 0))
        draws = generator.integers(len(gains), size=(config['bootstrap_repeats'], len(gains)))
        advantages[name] = {'mean_hv_gain': float(np.mean(gains)), 'hv_gain_95': np.quantile(gains[draws].mean(axis=1), [.025, .975]).tolist(),
                            'paired_hv_win_rate': float(np.mean(gains > MIN_GAIN)),
                            'effective_advantage': float(np.mean(effective)),
                            'paired_effective_win_rate': float(np.mean(effective > MIN_GAIN))}
    return {'parent_groups': len(active), 'quota_per_parent': 1, 'methods': methods, 'advantages': advantages, 'pairs': pairs}


def grade(comparisons, splits, config):
    minimum = config['gate']
    enough = {split: counts['rankable'] >= minimum['min_parent_groups'][split] for split, counts in splits.items()}
    criteria = {}
    for split, result in comparisons.items():
        learned = result['methods']['learned']
        criteria[split] = {}
        for name, gap in result['advantages'].items():
            other = result['methods'][name]
            criteria[split][name] = {
                'advantage': ((gap['mean_hv_gain'] >= minimum['min_hv_advantage'] and
                               gap['paired_hv_win_rate'] >= minimum['min_paired_win_rate']) or
                              (gap['effective_advantage'] >= minimum['min_effective_advantage'] and
                               gap['paired_effective_win_rate'] >= minimum['min_paired_win_rate'])),
                'completeness': learned['completeness'] >= other['completeness'] - minimum['max_completeness_drop'],
                'topologies': learned['topologies'] >= other['topologies'] * minimum['min_topology_coverage_ratio']}
    return {'passed': all(enough.values()) and all(c for split in criteria.values() for row in split.values() for c in row.values()),
            'parent_group_coverage': enough, 'comparison_checks': criteria}


def diagnostic(heldout, radii, config):
    columns = {}
    for axis in AXES:
        observed = [r for r in heldout if r['delta'][axis] is not None]
        if not observed:
            columns[axis] = {'labels': 0, 'roots': 0, 'prior_mae': None, 'model_mae': None, 'model_rmse': None,
                             'spearman': None, 'radius': radii[axis], 'nominal_coverage': config['coverage'],
                             'edit_coverage': None, 'root_coverage': None}
            continue
        actual, predicted, prior = (np.array([r[name][axis] for r in observed]) for name in ('delta', 'predicted', 'prior'))
        error = abs(actual - predicted)
        radius = radii[axis]
        groups = np.array([r['seed'] for r in observed])
        columns[axis] = {'labels': len(observed), 'roots': len(set(groups)),
                         'prior_mae': float(np.mean(abs(actual - prior))), 'model_mae': float(np.mean(error)),
                         'model_rmse': float(np.sqrt(np.mean(error**2))),
                         'spearman': float(spearmanr(actual, predicted).statistic) if np.ptp(actual) and np.ptp(predicted) else None,
                         'radius': radius, 'nominal_coverage': config['coverage'],
                         'edit_coverage': float(np.mean(error <= radius)) if radius is not None else None,
                         'root_coverage': float(np.mean([np.all(error[groups == g] <= radius) for g in set(groups)]))
                         if radius is not None else None}
    truth = np.array([r['status'] == COMPLETE for r in heldout])
    return {'axes': columns, 'risk': {name: float(np.mean((np.array([r[name] for r in heldout]) - truth)**2))
                                     for name in ('prior_complete', 'predicted_complete')}}


def publish(output, files):
    for name, payload in files.items():
        path = output / name
        require(not path.exists() or path.read_bytes() == payload, f'published analysis changed: {name}')
    with TemporaryDirectory(prefix='.edit-analysis-', dir=output) as staging:
        for name, payload in files.items():
            target = output / name
            if not target.exists():
                item = Path(staging) / name
                item.write_bytes(payload)
                item.replace(target)


def analyze(output, config_path):
    config = read(config_path)
    with threadpool_limits(limits=1):
        parts, schedule, registry = read_trials(output, config)
        require(registry['config_sha256'] == file_hash(config_path), 'analysis configuration differs from preregistration')
        rows = {split: [r for group in groups for r in group['choices']] for split, groups in parts.items()}
        prior = mean_model(rows['train'])
        models, risk, alphas = fit(rows['train'], config)
        radii = predict_rows(parts, models, risk, prior, config)
        split_readout = {key: root_readout(groups) for key, groups in parts.items()}
        comparisons = {s: screen_cohorts(parts[s], config, s) for s in ('validation', 'test')}
        tests = {s: diagnostic(rows[s], radii, config) for s in comparisons}
        result = {'schema': 'phase6-edit-results/1', 'config_sha256': file_hash(config_path),
                  'code_sha256': file_hash(Path(__file__)), 'registered_requests': schedule['registered_requests'],
                  'versions': {name: version(name) for name in ('numpy', 'scipy', 'scikit-learn', 'joblib', 'networkx')},
                  'fixed_parent_conditions': True, 'official_requests': 0, 'splits': split_readout,
                  'parent_screen_failures': schedule['parent_screen_failures'],
                  'action_coverage': action_coverage(parts),
                  'source_registration_sha256': file_hash(output / 'registration.json'),
                  'alphas': alphas, 'risk_model': 'logistic' if risk else 'grouped_action_prior',
                  'comparisons': comparisons, 'prediction': tests, 'gate': grade(comparisons, split_readout, config)}
        records = []
        for groups in parts.values():
            for group in groups:
                for row in group['all_children']:
                    record = {name: row.get(name) for name in ('id', 'seed', 'split', 'parent_id', 'arm', 'action', 'layout_hash',
                                                               'status', 'issue', 'certificate_sha256', 'offer_count')}
                    record.update(hv_gain=row.get('hv_gain') if group['baseline'] is not None else None,
                                  actually_changed_topology=row.get('class_graph') is not None,
                                  predicted_incomplete=1 - row['predicted_complete'] if 'predicted_complete' in row else None)
                    for axis in AXES:
                        pred, radius = row.get('predicted', {}).get(axis), radii[axis]
                        record.update({f'delta_{axis}': row.get('delta', {}).get(axis), f'predicted_delta_{axis}': pred,
                                       f'lower_{axis}': pred - radius if pred is not None and radius is not None else None,
                                       f'upper_{axis}': pred + radius if pred is not None and radius is not None else None})
                    records.append(record)
        weights = BytesIO()
        joblib.dump({'axes': models, 'risk': risk, 'historical_action_means': prior, 'interval_radius': radii}, weights)
        publish(output, {'predictions.csv': csv_text(records).encode(), 'models.joblib': weights.getvalue(),
                         'metrics.json': json_text(result).encode()})
        print(f"Offline gate passed: {result['gate']['passed']} | {output}", flush=True)
