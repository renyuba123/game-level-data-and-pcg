"""Compare tactical event sequences in the two archived Phase 4 cohorts."""

import argparse
from collections import Counter
import hashlib
from itertools import product
import json
from math import dist
from pathlib import Path
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read, write


EXTRA = ROOT.parent / '04_PCG实验输出' / 'diagnostics' / 'phase4_extra_scenarios_v1'
ROLES = ('parent', 'ordinary', 'novel')
WINDOWS_S = (4, 8, 12)
RELOCATION_M = 2.0


def episode_features(episode):
    events = episode['events']
    first_pickup = next((event for event in events if event['kind'] == 'pickup_end'), None)
    split = next((event for event in events if event['kind'] == 'split'), None)
    hits = [event for event in events if event['kind'] == 'hit' and event['data']['target'] == 'large_boss']
    features = {'result': episode['result'], 'first_pickup_s': None, 'pickup_then_hit_s': None,
                'pickup_then_relocate_and_hit_s': None, 'pickup_to_hit_max_displacement_m': None,
                'split_s': None, 'split_then_phase2_hit_s': None}
    if first_pickup:
        features['first_pickup_s'] = first_pickup['t']
        pickup_hit = next((hit for hit in hits if hit['sequence'] > first_pickup['sequence']), None)
        if pickup_hit:
            frames = episode['frames']
            # Frame zero is physics step one. Restrict displacement to the pickup–hit interval.
            start = first_pickup['step'] - 1
            end = pickup_hit['step'] - 1
            require(0 <= start <= end < len(frames), 'event is outside the frame log')
            origin = frames[start]['p']
            maximum = max(dist(origin, frame['p']) for frame in frames[start:end + 1])
            elapsed = pickup_hit['t'] - first_pickup['t']
            features['pickup_then_hit_s'] = elapsed
            features['pickup_to_hit_max_displacement_m'] = maximum
            if maximum >= RELOCATION_M:
                features['pickup_then_relocate_and_hit_s'] = elapsed
    if split:
        features['split_s'] = split['t']
        hit = next((event for event in hits if event['sequence'] > split['sequence']
                    and event['data']['phase'] == 2), None)
        if hit:
            features['split_then_phase2_hit_s'] = hit['t'] - split['t']
    return features


def audited_cohort(manifest_path, expected_hash, layout_hash, reference_recipe):
    require(file_hash(manifest_path) == expected_hash, f'manifest hash mismatch: {manifest_path}')
    manifest = read(manifest_path)
    require(manifest['complete'], f'incomplete manifest: {manifest_path}')
    recipe = manifest['recipe']
    for key in ('backend', 'godot_sha256', 'combat', 'ability', 'policies', 'implementation',
                'project_settings_sha256', 'decision_variant', 'layout_scale'):
        require(recipe[key] == reference_recipe[key], f'cohort mismatch in {key}: {manifest_path}')
    case_ids = {f'{policy}_{seed}' for policy, seed in product(recipe['policies'], recipe['scenario_seeds'])}
    require(case_ids == set(manifest['episode_hashes']) == set(manifest['outcomes']),
            f'unexpected cases: {manifest_path}')
    data = {}
    for key in sorted(case_ids):
        path = manifest_path.with_name(f'{key}.json')
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == manifest['episode_hashes'][key], f'episode hash mismatch: {path}')
        episode = json.loads(raw)
        require(episode['case_id'] == key and episode['layout_hash'] == layout_hash
                and episode['layout_scale'] == recipe['layout_scale']
                and episode['package_hash'] == recipe['package_hash']
                and episode['result'] == manifest['outcomes'][key]['result'], f'episode identity mismatch: {path}')
        require(episode['physics_hz'] == 60 and len(episode['frames']) == round(60 * episode['duration_s']),
                f'invalid frame timebase: {path}')
        data[key] = episode_features(episode)
    return data


def compare(control, edited):
    require(control.keys() == edited.keys(), 'scenario IDs differ between layouts')

    def paired(test, keys=control):
        counts = Counter((test(control[key]), test(edited[key])) for key in keys)
        return {'baseline': counts[True, False] + counts[True, True],
                'edited': counts[False, True] + counts[True, True],
                'gained': counts[False, True], 'lost': counts[True, False]}

    metrics = {'victory': paired(lambda row: row['result'] == 'victory'),
               'picked_up': paired(lambda row: row['first_pickup_s'] is not None),
               'split': paired(lambda row: row['split_s'] is not None)}
    for name in ('pickup_then_hit_s', 'pickup_then_relocate_and_hit_s', 'split_then_phase2_hit_s'):
        metrics[name] = {}
        for seconds in WINDOWS_S:
            metrics[name][str(seconds)] = paired(lambda row: row[name] is not None and row[name] <= seconds)
    both_split = [key for key, row in control.items() if row['split_s'] is not None and edited[key]['split_s'] is not None]
    metrics['phase2_hit_given_both_split'] = {'matched_splits': len(both_split), 'windows': {
        str(seconds): paired(lambda row: row['split_then_phase2_hit_s'] is not None
                             and row['split_then_phase2_hit_s'] <= seconds, both_split) for seconds in WINDOWS_S}}
    pickup_deltas = [edited[key]['first_pickup_s'] - row['first_pickup_s'] for key, row in control.items()
                     if row['first_pickup_s'] is not None and edited[key]['first_pickup_s'] is not None]
    metrics['first_pickup_delta_s'] = {'matched_pickups': len(pickup_deltas),
                                       'median': median(pickup_deltas) if pickup_deltas else None}
    return metrics


def audit_pairs(source, output):
    registration_path = source / 'registration.json'
    report_path = source / 'summary.json'
    registration = read(registration_path)
    summary = read(report_path)
    require(registration['schema'] == 'phase4-extra-perturbations/1'
            and summary['registration_sha256'] == file_hash(registration_path), 'wrong source registration')
    reference = read(Path(registration['groups'][0]['layouts']['parent']['manifest']))['recipe']
    results = {group['id']: group for group in summary['pairs']}
    groups = []
    for group in registration['groups']:
        matches = results[group['id']]['layouts']
        data = {'id': group['id'], 'cohorts': {name: {} for name in ('original', 'extra')}}
        for role in ROLES:
            member = group['layouts'][role]
            original = Path(member['manifest'])
            certificate_path = original.parent.parent / 'certificate.json'
            require(file_hash(certificate_path) == member['certificate_sha256'], 'source certificate mismatch')
            proof = read(certificate_path)
            manifest_hashes = [hash_value for key, hash_value in proof['files'].items()
                               if original.as_posix().endswith('/' + key) and key.endswith('/episodes/manifest.json')]
            require(len(manifest_hashes) == 1, 'expected one source manifest in the certificate')
            additional = matches[role]['extra']
            extra = Path(additional['report']).parent / 'episodes' / 'manifest.json'
            require(not additional['violations'], f'archived rule violations: {extra}')
            for label, path, sha in (('original', original, manifest_hashes[0]),
                                     ('extra', extra, additional['manifest_sha256'])):
                cohort = data['cohorts'][label]
                cohort[role] = {'manifest': str(path), 'sha256': sha,
                                'episodes': audited_cohort(path, sha, member['layout_hash'], reference)}
        for cohort in data['cohorts'].values():
            cohort['comparisons'] = {f'{before}_to_{after}': compare(cohort[before]['episodes'], cohort[after]['episodes'])
                                     for before, after in (('parent', 'ordinary'), ('parent', 'novel'), ('ordinary', 'novel'))}
        require(not (data['cohorts']['original']['parent']['episodes'].keys()
                     & data['cohorts']['extra']['parent']['episodes'].keys()), 'original and extra cases overlap')
        groups.append(data)
        print(f"Audited {group['id']}", flush=True)
    write(output, {'schema': 'phase4-tactical-evidence/1', 'registration_sha256': file_hash(registration_path),
                        'source_summary_sha256': file_hash(report_path), 'window_seconds': WINDOWS_S,
                        'relocation_m': RELOCATION_M, 'new_battles': 0, 'optimization_requests': 0, 'groups': groups})


def audit_g20(runs, output):
    # Before opening episode logs, take three complete, new layouts per 4-generation block and arm.
    # Choose by deterministic hash order without using objective values or episode outcomes.
    arms = {'genetic': 'shell_sampling_focused_g20_v1', 'random': 'shell_sampling_random_g20_v1'}
    seen = set()
    reference = None
    selected = []
    for arm, run in arms.items():
        root = runs / run
        for first in range(1, 21, 4):
            proposals = []
            for generation in range(first, first + 4):
                path = root / arm / f'generation_{generation:02}.json'
                proposals.extend((path, row) for row in read(path)['requests']
                                 if row['status'] == 'COMPLETE_DRAFT' and row['evidence_origin'] == 'evaluation'
                                 and not row['duplicate_layout'])
            count = 0
            for path, row in sorted(proposals, key=lambda entry: entry[1]['layout_hash']):
                layout = row['layout_hash']
                if layout in seen:
                    continue
                seen.add(layout)
                evidence = root / 'evaluation' / str(row['seed']) / layout
                manifest = evidence / 'episodes' / 'manifest.json'
                certificate = evidence / 'certificate.json'
                sha = read(certificate)['files'][manifest.relative_to(root).as_posix()]
                recipe = read(manifest)['recipe']
                if reference is None:
                    reference = recipe
                require(recipe['scenario_seeds'] == reference['scenario_seeds'], 'G20 scenario seeds differ')
                episodes = audited_cohort(manifest, sha, layout, reference)
                require(Counter(value['result'] for value in episodes.values()) == Counter(row['outcomes']),
                        f"G20 archived outcome mismatch: {row['id']}")
                cohorts = [set(recipe['scenario_seeds'][offset::2]) for offset in (0, 1)]
                require(len(episodes) == 12 and len(cohorts[0]) == len(cohorts[1]) == 2, 'expected two 6-case subsets')
                subsets = [list(value for key, value in episodes.items() if int(key.rsplit('_', 1)[1]) in seeds)
                           for seeds in cohorts]
                features = []
                for subset in subsets:
                    features.append({'win': sum(row['result'] == 'victory' for row in subset),
                                     'split': sum(row['split_s'] is not None for row in subset),
                                     'relocate_hit': {str(width): sum((time := row['pickup_then_relocate_and_hit_s'])
                                                                      is not None and time <= width for row in subset)
                                                      for width in WINDOWS_S}})
                selected.append({'arm': arm, 'run': run, 'id': row['id'], 'layout_hash': layout,
                                 'generation_file': str(path), 'generation_sha256': file_hash(path),
                                 'manifest': str(manifest), 'manifest_sha256': sha,
                                 'subsets': [sorted(seeds) for seeds in cohorts], 'counts': features, 'episodes': episodes})
                count += 1
                if count == 3:
                    break
            require(count == 3, f'{run} block {first} lacks three new complete layouts')
            print(f'Audited {run} generations {first}–{first + 3}', flush=True)
    write(output, {'schema': 'phase4-g20-tactical-screen/1', 'selection': '3 lowest unique layout hashes per arm and four generations',
                   'window_seconds': WINDOWS_S, 'relocation_m': RELOCATION_M, 'new_battles': 0,
                   'optimization_requests': 0, 'layouts': selected})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--source', type=Path, default=EXTRA, help='registered paired archive')
    inputs.add_argument('--g20-runs', type=Path, help='sample the historical genetic and random G20 runs')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.g20_runs:
        audit_g20(args.g20_runs, args.output)
    else:
        audit_pairs(args.source, args.output)


if __name__ == '__main__':
    main()
