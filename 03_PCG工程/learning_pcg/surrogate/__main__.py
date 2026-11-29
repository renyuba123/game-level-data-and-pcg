"""Phase 6.2 offline regression, uncertainty calibration, and screening audit."""

import argparse
from collections import defaultdict
import csv
from importlib.metadata import version
from io import BytesIO
import json
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import joblib
import numpy as np
from scipy.spatial.distance import cdist
from scipy.stats import spearmanr
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.model_selection import GridSearchCV, GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, read
from ..__main__ import OUTPUT, csv_text
from ..evidence import AXES
from .screening import screen


SPLITS = ('train', 'validation', 'test')


def read_dataset(directory, config):
    manifest_path = directory / 'dataset_manifest.json'
    require(file_hash(manifest_path) == config['dataset_manifest_sha256'], 'dataset manifest differs from preregistration')
    manifest = read(manifest_path)
    require(manifest['dataset_id'] == config['dataset_id'], 'wrong dataset identity')
    path = directory / 'dataset_layouts.csv'
    require(file_hash(path) == manifest['output_sha256'][path.name], 'dataset layout table hash mismatch')
    features = manifest['coverage']['layout_features']
    require(len(features) == len(set(features)) and all(field.startswith('f_') for field in features),
            'unexpected learning feature contract')
    parts, root_roles, ids = defaultdict(list), {}, set()
    with path.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            identity = row['layout_hash']
            require(identity not in ids, f'duplicate layout: {identity}')
            ids.add(identity)
            split = row['split']
            if split == 'excluded':
                continue
            root = int(row['root_seed'])
            require(split in SPLITS and root not in manifest['excluded_layout_seeds']
                    and root_roles.setdefault(root, split) == split, f'unsafe split for root {root}')
            numbers = {key: float(row[key]) if row[key] else None for key in (*AXES, 'Q')}
            parts[split].append({'layout_hash': identity, 'root_seed': root, 'status': row['archive_status'],
                                 'features': [float(row[f]) if row[f] else np.nan for f in features], **numbers})
    require(set(parts) == set(SPLITS), 'missing experimental split')
    return parts, features


def families(seed):
    return {
        'mean': (DummyRegressor(strategy='mean'), {}),
        'ridge': (Ridge(), {'ridge__alpha': (1., 10., 100.)}),
        'random_forest': (RandomForestRegressor(n_estimators=120, random_state=seed, n_jobs=1),
                          {'randomforestregressor__min_samples_leaf': (2, 5, 10)}),
        'gradient_boosting': (GradientBoostingRegressor(n_estimators=100, random_state=seed, learning_rate=.05),
                              {'gradientboostingregressor__max_depth': (1, 2, 3)}),
    }


def measure(actual, predicted):
    errors = predicted - actual
    rank = float(spearmanr(actual, predicted).statistic) if np.ptp(predicted) and np.ptp(actual) else None
    return {'count': len(actual), 'mae': float(np.mean(abs(errors))), 'rmse': float(np.sqrt(np.mean(errors**2))),
            'spearman': rank}


def group_interval(actual, predicted, baseline, roots, config, axis):
    groups = [np.flatnonzero(roots == group) for group in np.unique(roots)]
    rng = np.random.default_rng(config['seed'] + ord(axis))
    deltas = abs(actual - baseline) - abs(actual - predicted)
    gains = [np.mean(deltas[np.concatenate([groups[j] for j in selection])])
             for selection in rng.integers(len(groups), size=(config['bootstrap_repeats'], len(groups)))]
    return np.quantile(gains, [.025, .975]).tolist()


def conformal_radius(errors, scales, roots, coverage):
    grouped = sorted(float(np.max(errors[roots == group] / scales[roots == group])) for group in np.unique(roots))
    index = ceil((len(grouped) + 1) * coverage)
    require(1 <= index <= len(grouped), 'too few groups to calibrate prediction intervals')
    return grouped[index - 1], len(grouped)


def fit_predict(parts, matrices, scales, config):
    reports, fitted, predictions, intervals = {}, {}, {}, {}
    roots = {name: np.array([r['root_seed'] for r in parts[name]]) for name in SPLITS}
    cv = GroupKFold(n_splits=config['cv_folds'], shuffle=True, random_state=config['seed'])
    for axis in AXES:
        labels = {name: np.array([r[axis] if r[axis] is not None else np.nan for r in parts[name]]) for name in SPLITS}
        valid = {name: np.isfinite(labels[name]) for name in SPLITS}
        train = valid['train']
        models = {}
        for name, (estimator, params) in families(config['seed']).items():
            pipeline = make_pipeline(SimpleImputer(keep_empty_features=True), StandardScaler(), estimator)
            search = GridSearchCV(pipeline, params, scoring='neg_mean_absolute_error', cv=cv, n_jobs=1)
            search.fit(matrices['train'][train], labels['train'][train], groups=roots['train'][train])
            models[name] = search
        # Test and calibration results are inaccessible to the family-selection rule.
        fitted_name = min(models, key=lambda name: (-models[name].best_score_, name))
        summaries = {}
        for name, model in models.items():
            val = np.clip(model.predict(matrices['validation']), 0, 100)
            test = np.clip(model.predict(matrices['test']), 0, 100)
            summaries[name] = {'grouped_cv_mae': -model.best_score_, 'params': model.best_params_,
                               **{s: measure(labels[s][valid[s]], vec[valid[s]])
                                  for s, vec in (('validation', val), ('test', test))}}
        fitted[axis] = models[fitted_name].best_estimator_
        predictions[axis] = {s: np.clip(fitted[axis].predict(matrices[s]), 0, 100) for s in ('validation', 'test')}
        v, t = valid['validation'], valid['test']
        width, calibration_count = conformal_radius(abs(labels['validation'][v] - predictions[axis]['validation'][v]),
                                                     scales['validation'][v], roots['validation'][v], config['coverage'])
        intervals[axis] = {s: (np.clip(predictions[axis][s] - width * scales[s], 0, 100),
                               np.clip(predictions[axis][s] + width * scales[s], 0, 100)) for s in ('validation', 'test')}
        lo, hi = (value[t] for value in intervals[axis]['test'])
        hits = (lo <= labels['test'][t]) & (labels['test'][t] <= hi)
        test_groups = roots['test'][t]
        group_hits = [bool(np.all(hits[test_groups == group])) for group in np.unique(test_groups)]
        base_test = np.clip(models['mean'].predict(matrices['test'][t]), 0, 100)
        reports[axis] = {'family': fitted_name, 'families': summaries, 'training_labels': int(train.sum()),
                         'train_roots': len(np.unique(roots['train'][train])),
                         'test_roots': len(group_hits), 'calibration_roots': calibration_count,
                         'nominal_coverage': config['coverage'], 'test_layout_coverage': float(np.mean(hits)),
                         'test_root_coverage': float(np.mean(group_hits)), 'test_mean_width': float(np.mean(hi - lo)),
                         'group_bootstrap_mae_gain_95': group_interval(labels['test'][t], predictions[axis]['test'][t],
                                                                      base_test, test_groups, config, axis),
                         'radius': width}
        print(axis, fitted_name, f"test MAE {summaries[fitted_name]['test']['mae']:.3f}", flush=True)
    return reports, fitted, predictions, intervals


def evaluate_gate(axis_results, screens, config):
    thresholds = config['gate']
    gains = {axis: 1 - res['families'][res['family']]['test']['mae'] / res['families']['mean']['test']['mae']
             for axis, res in axis_results.items()}
    prediction = {'enough_test_axes_improved': sum(v > 1e-12 for v in gains.values()) >= thresholds['minimum_axis_improvements'],
                  'no_large_test_degradation': min(gains.values()) >= -thresholds['max_relative_mae_degradation']}
    preservation = {name: all(item['mean_hv_gain'] >= thresholds['min_mean_hv_gain']
                              and item['paired_win_rate'] >= thresholds['min_paired_win_rate']
                              for item in result['paired'].values()) for name, result in screens.items()}
    return {'passed': all(prediction.values()) and all(preservation.values()), 'relative_test_mae_gains': gains,
            'prediction': prediction, 'screening': preservation}


def completeness(parts, config):
    coverage = {split: {'complete': sum(row['status'] == 'COMPLETE_DRAFT' for row in rows),
                        'incomplete': sum(row['status'] != 'COMPLETE_DRAFT' for row in rows)} for split, rows in parts.items()}
    limit = config['gate']['min_incomplete_per_heldout_split']
    enough = all(coverage[split]['incomplete'] >= limit for split in ('validation', 'test'))
    return {'counts': coverage, 'minimum_per_heldout_split': limit, 'eligible_for_classifier': enough,
            'classifier_trained': False, 'geometry_invalid_requires_precheck': True}


def report_text(result):
    lines = ['# Phase 6.2 评分代理离线结果', '', '## 实测分数预测', '',
             '| 目标 | 训练谱系选定模型 | 独立测试样本 | 均值 MAE | 模型 MAE | RMSE | Spearman | 80% 区间逐图覆盖 |',
             '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for axis, row in result['prediction'].items():
        family = row['family']
        baseline, test = (row['families'][name]['test'] for name in ('mean', family))
        rank = f"{test['spearman']:.3f}" if test['spearman'] is not None else '缺失'
        lines.append(f"| {axis} | {family} | {test['count']} | {baseline['mae']:.2f} | {test['mae']:.2f} | "
                     f"{test['rmse']:.2f} | {rank} | {row['test_layout_coverage']:.0%} |")
    lines.extend(['', '## 等配额筛选', '', '| 集合 | 送评名额／池大小 | 策略 | 实测 HV 均值 | Pareto 召回 |',
                  '| --- | --- | --- | ---: | ---: |'])
    for split, row in result['screening'].items():
        for name, metrics in row['methods'].items():
            lines.append(f"| {split} | {row['quota']}/{row['pool_size']} | {name} | {metrics['hv']:.6f} | "
                         f"{metrics['pareto_recall']:.1%} |")
    passed = '通过' if result['gate']['passed'] else '未通过'
    lines.extend(['', f"离线接入门槛{passed}。", '影子记录在固定既有候选上复演。预测分为建议依据，送评结果取已归档的实测分。',
                  '256 次批次重排衡量候选分批的稳定性，同一批布局会重复出现。', '',
                  'Godot、DepthmapX 和遗传评价的新请求均为 0。', ''])
    return '\n'.join(lines)


def run(dataset, config_path, output):
    require(not output.exists(), f'use a new output directory: {output}')
    started = perf_counter()
    config = read(config_path)
    parts, fields = read_dataset(dataset, config)
    matrices = {s: np.array([r['features'] for r in rows]) for s, rows in parts.items()}
    geometry = make_pipeline(SimpleImputer(keep_empty_features=True), StandardScaler()).fit(matrices['train'])
    train_space = geometry.transform(matrices['train'])
    distance_fields = [fields.index(name) for name in config['heuristic_fields']]
    centroid = np.median(train_space[:, distance_fields], axis=0)
    scales, heuristics = {}, {}
    for s in ('validation', 'test'):
        position = geometry.transform(matrices[s])
        scales[s] = 1 + cdist(position, train_space).min(axis=1) / np.sqrt(len(fields))
        heuristics[s] = np.mean(abs(position[:, distance_fields] - centroid), axis=1)
    prediction, fitted, predictions, intervals = fit_predict(parts, matrices, scales, config)
    screened, forecast = {}, []
    for s in ('validation', 'test'):
        keep = [i for i, row in enumerate(parts[s]) if row['status'] == 'COMPLETE_DRAFT' and all(row[k] is not None for k in AXES)]
        matrix = np.column_stack([predictions[axis][s] for axis in AXES])
        widths = np.array([hi - lo for lo, hi in (intervals[axis][s] for axis in AXES)]).mean(axis=0)
        screened[s] = screen([parts[s][i] for i in keep], matrix[keep], widths[keep], heuristics[s][keep], config, s)
        for i, row in enumerate(parts[s]):
            record = {k: row[k] for k in ('layout_hash', 'root_seed', 'status', *AXES, 'Q')}
            record['split'] = s
            for axis in AXES:
                lo, hi = intervals[axis][s]
                record.update({f'predicted_{axis}': predictions[axis][s][i], f'lower_{axis}': lo[i], f'upper_{axis}': hi[i]})
            forecast.append(record)
    result = {'schema': 'phase6-surrogate/1', 'config': config, 'config_sha256': file_hash(config_path),
              'code': {path.name: file_hash(path) for path in map(Path, (__file__, Path(__file__).with_name('screening.py')))},
              'versions': {key: version(key) for key in ('numpy', 'scipy', 'scikit-learn', 'pymoo', 'joblib', 'threadpoolctl')},
              'prediction': prediction, 'screening': screened, 'completeness': completeness(parts, config),
              'gate': evaluate_gate(prediction, screened, config), 'new_requests': 0}
    model = BytesIO()
    joblib.dump({'features': fields, 'models': fitted, 'geometry_transformer': geometry,
                 'training_geometry': train_space, 'radii': {axis: stats['radius'] for axis, stats in prediction.items()}}, model)
    payloads = {'metrics.json': (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode(),
                'predictions.csv': csv_text(forecast).encode(), 'REPORT.md': report_text(result).encode(),
                'models.joblib': model.getvalue(), 'runtime.json': json.dumps({'elapsed_seconds': perf_counter() - started}).encode()}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.surrogate-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'run'
        staged.mkdir()
        for name, data in payloads.items():
            (staged / name).write_bytes(data)
        staged.rename(output)
    print(f"Offline gate passed: {result['gate']['passed']} | {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/phase6_surrogate_v1.json')
    parser.add_argument('--dataset', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    config = read(args.config)
    dataset = args.dataset or OUTPUT / 'learning' / config['dataset_id']
    output = args.output or OUTPUT / 'learning' / config['run_id']
    with threadpool_limits(limits=1):
        run(dataset.resolve(), args.config, output.resolve())


if __name__ == '__main__':
    main()
