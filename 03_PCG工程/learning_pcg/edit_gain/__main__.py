"""Register and execute paired edit trials without changing the optimizer."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import csv
from importlib.metadata import version
from pathlib import Path
import platform
from random import Random
import subprocess

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.protocol import formal_preflight
from combat_pcg.scoring import default_config
from full_pcg.common import ROOT, digest, read, write
from full_pcg.shell_genome import apply_edit, initial, proposals, realize
from full_pcg.shell_pilot import evaluate_packet
from full_pcg.single_parent.experiment import (BASE, RunLog, implementation, resolve,
                                               runtime_summary, writer_lock)
from full_pcg.single_parent.operators import describe_edit
from full_pcg.single_parent.reference_cache import bind, load, seed_reference
from ..__main__ import OUTPUT
from ..evidence import SCHEMA, evaluator_identity, trial_header, verify_evidence


def registration(config_path, config, lineage):
    require(config['schema'] == 'phase6-edit-trial/1', 'unsupported edit trial schema')
    manifest = lineage / 'dataset_manifest.json'
    table = lineage / 'dataset_layouts.csv'
    require(file_hash(manifest) == config['dataset_manifest_sha256'] and
            file_hash(table) == read(manifest)['output_sha256'][table.name], 'lineage audit source changed')
    spec = read(BASE) | {'schema': config['schema'], 'run_id': config['run_id']}
    scoring = default_config()
    gate = formal_preflight(spec['combat'], scoring)
    require((spec['source_candidate'], spec['layout_scale'], spec['grid']) == ('near_1_-1', 1.5, 400)
            and not gate['allowed'] and len(spec['scenario_seeds']) * len(spec['policies']) == 12,
            'expected the original locked draft scenarios and scoring scale')
    tools = {name: resolve(config[name], config_path.parent) for name in ('godot', 'depthmap')}
    require(all(path.is_file() for path in tools.values()), 'Godot or DepthmapX executable missing')
    archives = OUTPUT / 'runs' / 'shell_sampling_focused_g20_v1'
    _, _, historical = trial_header(archives.resolve())
    source = ROOT.parent / '02_鼠王关研究' / 'source'
    inputs = [source / 'cad' / '鼠王关.dxf', source / 'depthmap' / 'shuwang.graph']
    record = {'run_id': spec['run_id'], 'config_sha256': file_hash(config_path), 'snapshot_hash': digest(spec),
              'tools': {name: file_hash(path) for name, path in tools.items()} | {'python': platform.python_version(),
                         'packages': {name: version(name) for name in historical['tools']['packages']}},
              'combat_hash': digest(spec['combat']), 'scoring_hash': digest(scoring), 'implementation': implementation(),
              'collector_sha256': file_hash(Path(__file__)), 'dataset_manifest_sha256': file_hash(manifest),
              'source_sha256': {path.name: file_hash(path) for path in inputs}, 'formal_preflight': gate,
              'git_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'official_requests': 0}
    current = evaluator_identity(record, spec | {'schema': SCHEMA})
    record['historical_evaluator_differences'] = {
        'fields': [name for name in current if name != 'evaluator' and current[name] != historical[name]],
        'implementation': [name for name in sorted(current['evaluator'].keys() | historical['evaluator'].keys())
                           if current['evaluator'].get(name) != historical['evaluator'].get(name)]}
    # Share only fixed DXF point tables. The analyzer checks the full DXF/engine recipe before reuse.
    first = read(archives / 'genetic' / 'generation_00.json')['requests'][0]
    record['fixed_reference'] = bind(archives, first['seed'], first['layout_hash'], tools['depthmap'], spec['grid'])
    with table.open(encoding='utf-8', newline='') as stream:
        roots = {int(row['root_seed']) for row in csv.DictReader(stream)}
    return record, spec, tools, roots


def draw_parent(row, packet, config):
    genome, layout = row['genome'], packet['layout']
    actions = proposals(genome, layout)
    trial = []
    for arm, kinds in config['arms'].items():
        options = sorted(action for action in actions if action[0] in kinds)
        action_seed = int(digest([config['seed'], row['seed'], arm])[:16], 16)
        if options:
            action = Random(action_seed).choice(options)
        else:
            action = None
        trial.append({'id': f"{row['id']}-{arm}", 'arm': arm, 'parent_id': row['id'], 'seed': row['seed'],
                      'split': row['split'], 'action': action, 'offer_count': len(options), 'action_seed': action_seed})
    return trial


def plan(config, spec, historical_roots):
    draws = Random(config['seed']).sample(range(100000, 2**31), config['maximum_parent_attempts'])
    group_labels = [split for split in ('train', 'validation', 'test') for _ in range(config['parents'][split])]
    Random(config['seed'] + 1).shuffle(group_labels)
    rejected, parents = [], []
    blocked = historical_roots | set(spec['excluded_layout_seeds'])
    for seed in draws:
        if len(parents) == len(group_labels):
            break
        if seed in blocked:
            rejected.append({'seed': seed, 'reason': 'historical_or_formal_root'})
            continue
        try:
            genome = initial(seed)
            packet = realize(genome)
        except ValueError as exc:
            rejected.append({'seed': seed, 'reason': str(exc)})
            continue
        row = {'id': f'root-{len(parents):02d}', 'seed': seed, 'split': group_labels[len(parents)], 'genome': genome,
               'layout_hash': packet['layout']['layout_hash']}
        row['children'] = draw_parent(row, packet, config)
        parents.append(row)
        print(f"registered geometry {row['id']} {seed} {row['split']}", flush=True)
    require(len(parents) == len(group_labels), 'parent screening budget exhausted')
    return {'parent_screen_failures': rejected, 'parents': parents,
            'registered_requests': len(parents) * (1 + len(config['arms']))}


def child_packet(parent, base, candidate):
    action = candidate['action']
    if action is None:
        return candidate | {'status': 'UNAVAILABLE', 'issue': 'no_operator_offer'}, None
    try:
        child = apply_edit(parent['genome'], action, Random(candidate['action_seed'] + 1))
        packet = realize(child)
        if packet['layout']['layout_hash'] == parent['layout_hash']:
            raise ValueError('layout_unchanged')
    except ValueError as exc:
        return candidate | {'status': 'INVALID', 'issue': str(exc)}, None
    op = describe_edit(parent['genome'], child, base['layout'], packet['layout'], action)
    return candidate | {'genome': child, 'layout_hash': packet['layout']['layout_hash'], 'realized': op}, packet


def collect(config_path, output, workers, limit=None):
    config = read(config_path)
    lineage = OUTPUT / 'learning' / config['dataset_id']
    registry, spec, tools, excluded = registration(config_path, config, lineage)
    reference = load(registry['fixed_reference'])
    with writer_lock(output):
        regfile, planfile = output / 'registration.json', output / 'plan.json'
        if regfile.exists():
            saved = read(regfile)
            require({key: saved[key] for key in registry if key != 'git_commit'} ==
                    {key: registry[key] for key in registry if key != 'git_commit'}, 'registered trial inputs changed')
        else:
            write(output / 'config_snapshot.json', spec)
            write(regfile, registry)
        require(read(output / 'config_snapshot.json') == spec, 'registered snapshot changed')
        if not planfile.exists():
            write(planfile, plan(config, spec, excluded))
        schedule = read(planfile)
        plan_hashfile = output / 'plan_hash.json'
        if not plan_hashfile.exists():
            write(plan_hashfile, {'sha256': file_hash(planfile)})
        require(read(plan_hashfile)['sha256'] == file_hash(planfile), 'stored proposal schedule changed')
        log = RunLog(output)

        def measure(record, packet):
            files = output / 'requests' / f"{record['id']}.json"
            core = {k: v for k, v in record.items() if k != 'children'}
            if packet is None:
                result = core | {'layout_hash': None, 'scores': None}
                if files.exists():
                    require(read(files) == result, f'failed request changed: {files.stem}')
            else:
                require(packet['layout']['layout_hash'] == record['layout_hash'], 'registered layout changed')
                with log.span('paired_request', request=record['id']):
                    if seed_reference(output / 'space' / record['layout_hash'], reference):
                        log.event('fixed_reference', 'seeded', layout_hash=record['layout_hash'])
                    summary = evaluate_packet(output, tools['godot'], packet, spec, depthmap=tools['depthmap'], trace=log.span)
                if summary['violations']:
                    status = 'INVALID'
                elif summary['missing'] or summary['outcomes'].get('victory', 0) < 2:
                    status = 'UNCERTAIN'
                else:
                    status = 'COMPLETE_DRAFT'
                result = core | {k: summary[k] for k in ('scores', 'outcomes', 'missing', 'violations')} | {'status': status}
                proof = verify_evidence(output, result, registry, spec, None, full_episodes=True)
                result['certificate_sha256'] = proof['certificate_sha256']
                result['conditions_hash'] = digest(proof['identity'])
                if files.exists():
                    require(read(files) == result, f'certified request changed: {files.stem}')
            write(files, result)
            print(f"{record['id']} {result['status']}", flush=True)

        # Parent and child jobs are independent measurements with identical conditions.
        # The main thread creates packets in fixed order, and archives worker results by ID.
        def jobs():
            for parent in schedule['parents'][:limit]:
                base = realize(parent['genome'])
                require(draw_parent(parent, base, config) == [row | {'action': tuple(row['action']) if row['action'] else None}
                                                               for row in parent['children']], 'operator offers changed')
                yield parent, base
                seen = {parent['layout_hash']}
                for candidate in parent['children']:
                    row, packet = child_packet(parent, base, candidate)
                    key = row.get('layout_hash')
                    require(key is None or key not in seen, f'duplicate layout within {parent["id"]}')
                    seen.add(key)
                    yield row, packet

        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = set()
            for row, packet in jobs():
                pending.add(pool.submit(measure, row, packet))
                if len(pending) >= workers:
                    completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for item in completed:
                        item.result()
            for item in pending:
                item.result()
        write(output / 'runtime' / 'summary.json', runtime_summary(output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('collect', 'analyze'))
    parser.add_argument('--config', type=Path, default=ROOT / 'configs' / 'phase6_edits_v1.json')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=8)
    parser.add_argument('--limit-parents', type=int)
    args = parser.parse_args()
    output = args.output or OUTPUT / 'learning' / read(args.config)['run_id']
    if args.mode == 'collect':
        collect(args.config.resolve(), output.resolve(), args.workers, args.limit_parents)
    else:
        from .analysis import analyze
        analyze(output.resolve(), args.config.resolve())


if __name__ == '__main__':
    main()
