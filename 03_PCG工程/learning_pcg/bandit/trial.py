"""New parent cohort and reusable evaluator for the prospective Bandit comparison."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read, write
from full_pcg.shell_genome import initial, realize
from full_pcg.shell_pilot import evaluate_packet
from full_pcg.single_parent.experiment import RunLog, runtime_summary, writer_lock
from full_pcg.single_parent.reference_cache import load, seed_reference
from ..__main__ import OUTPUT
from ..edit_gain.__main__ import child_packet, draw_parent, registration
from ..evidence import SCHEMA, evaluator_identity, verify_evidence


EDIT_CONFIG = ROOT / 'configs' / 'phase6_edits_v1.json'
METHODS = ('random', 'action_mean', 'bandit')


def publish(path, document):
    # Canonicalize tuples to their JSON representation for deterministic resume.
    if path.exists():
        require(digest(read(path)) == digest(document), f'preregistered record differs: {path.name}')
    else:
        write(path, document)


def setup(config_path, config, output):
    require(config['schema'] == 'phase6-contextual-trial/1', 'wrong trial schema')
    source = OUTPUT / 'learning' / config['source_trial']
    require(file_hash(source / 'registration.json') == config['source_registration_sha256'] and
            file_hash(source / 'plan.json') == config['source_plan_sha256'], 'Phase 6.3 archive inputs changed')
    editing = read(EDIT_CONFIG)
    lineage = OUTPUT / 'learning' / editing['dataset_id']
    current, spec, tools, blocked = registration(EDIT_CONFIG, editing, lineage)
    prior, old_spec = read(source / 'registration.json'), read(source / 'config_snapshot.json')
    require(evaluator_identity(current, spec | {'schema': SCHEMA}) ==
            evaluator_identity(prior, old_spec | {'schema': SCHEMA}), 'Phase 6.3 evaluator incompatible')
    blocked.update(p['seed'] for p in read(source / 'plan.json')['parents'])
    blocked.update(spec['excluded_layout_seeds'])
    spec = spec | {'schema': config['schema'], 'run_id': config['run_id']}
    new = current | {'run_id': config['run_id'], 'snapshot_hash': digest(spec),
                     'config_sha256': file_hash(config_path), 'trial_code_sha256': file_hash(Path(__file__)),
                     'warm_source_sha256': config['source_registration_sha256'],
                     'warm_schedule_sha256': config['source_plan_sha256'], 'official_requests': 0}
    path = output / 'registration.json'
    if path.exists():
        new['git_commit'] = read(path)['git_commit']
    publish(output / 'config_snapshot.json', spec)
    publish(path, new)
    return new, spec, tools, blocked, source, editing['arms']


def enroll(config, arms, blocked):
    limit = config['rounds'] * config['parents_per_round']
    picks = Random(config['seed']).sample(range(100000, 2**31), config['maximum_parent_attempts'])
    parents, refused = [], []
    for seed in picks:
        if len(parents) == limit:
            break
        if seed in blocked:
            refused.append({'seed': seed, 'reason': 'reserved_or_seen_seed'})
            continue
        try:
            genome = initial(seed)
            base = realize(genome)
        except ValueError as exc:
            refused.append({'seed': seed, 'reason': str(exc)})
            continue
        i = len(parents)
        root = {'id': f'root-{i:02d}', 'split': 'prospective', 'round': i // config['parents_per_round'],
                'seed': seed, 'genome': genome, 'layout_hash': base['layout']['layout_hash']}
        root['children'] = draw_parent(root, base, config | {'arms': arms})
        parents.append(root)
        print(f"enrolled {root['id']} seed {seed}", flush=True)
    require(len(parents) == limit, 'fixed enrollment budget exhausted')
    return {'parents': parents, 'enrollment_failures': refused,
            'max_parent_requests': limit, 'max_logical_child_requests': limit * len(METHODS)}


class Evaluator:
    def __init__(self, output, registry, spec, tools):
        self.output, self.registry, self.spec, self.tools = output, registry, spec, tools
        self.reference = load(registry['fixed_reference'])
        self.log = RunLog(output)

    def one(self, record, packet):
        output = self.output
        key = record['layout_hash']
        path = output / 'requests' / f"{record['id']}.json"
        require(key == packet['layout']['layout_hash'], 'requested layout changed')
        core = {k: v for k, v in record.items() if k != 'children'}
        if path.exists():
            receipt = read(path)
            require(all(digest(receipt[k]) == digest(v) for k, v in core.items()), 'cached request differs')
            proof = verify_evidence(output, receipt, self.registry, self.spec, None)
            require(receipt['certificate_sha256'] == proof['certificate_sha256'] and
                    all(receipt[k] == proof['summary'][k] for k in ('scores', 'outcomes', 'missing', 'violations')) and
                    receipt['conditions_hash'] == digest(proof['identity']) and
                    receipt['status'] == evidence_status(proof['summary']), 'cached evidence receipt mismatch')
            self.log.event('receipt_hit', 'complete', request=record['id'])
            return receipt
        with self.log.span('bandit_request', request=record['id']):
            seed_reference(output / 'space' / key, self.reference)
            summary = evaluate_packet(output, self.tools['godot'], packet, self.spec,
                                      depthmap=self.tools['depthmap'], trace=self.log.span)
            receipt = core | {k: summary[k] for k in ('scores', 'outcomes', 'missing', 'violations')}
            receipt['status'] = evidence_status(receipt)
            proof = verify_evidence(output, receipt, self.registry, self.spec, None, full_episodes=True)
            receipt['certificate_sha256'] = proof['certificate_sha256']
            receipt['conditions_hash'] = digest(proof['identity'])
            publish(path, receipt)
        print(f"{record['id']} {receipt['status']}", flush=True)
        return read(path)

    def batch(self, jobs, workers):
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {row['id']: pool.submit(self.one, row, packet) for row, packet in jobs}
            return {key: future.result() for key, future in futures.items()}


def evidence_status(summary):
    if summary['violations']:
        return 'INVALID'
    if summary['missing'] or summary['outcomes'].get('victory', 0) < 2:
        return 'UNCERTAIN'
    return 'COMPLETE_DRAFT'


def offers(parent, base, arms, config):
    current = draw_parent(parent, base, config | {'arms': arms})
    require(digest(current) == digest(parent['children']), 'common operator offers changed')
    pack, trace = {}, []
    seen = set()
    for candidate in current:
        row, child = child_packet(parent, base, candidate)
        key = row.get('layout_hash')
        if key is not None and key in seen:
            row, child = candidate | {'status': 'DUPLICATE', 'issue': 'same_layout_as_other_arm'}, None
        result = {k: row.get(k) for k in ('id', 'arm', 'action', 'action_seed', 'offer_count', 'layout_hash', 'issue')}
        result['status'] = 'OFFERED' if child is not None else row['status']
        if child is not None:
            seen.add(key)
            pack[row['arm']] = (row, child)
        trace.append(result)
    return pack, trace


def registered_plan(output, config, arms, blocked):
    filename, checksum = output / 'plan.json', output / 'plan_hash.json'
    if not filename.exists():
        publish(filename, enroll(config, arms, blocked))
    publish(checksum, {'sha256': file_hash(filename)})
    return read(filename)


def prepare(config_path, output, workers):
    config = read(config_path)
    with writer_lock(output):
        registry, spec, tools, blocked, _, arms = setup(config_path, config, output)
        plan = registered_plan(output, config, arms, blocked)
        evaluator = Evaluator(output, registry, spec, tools)
        evaluator.batch(((parent, realize(parent['genome'])) for parent in plan['parents']), workers)
        write(output / 'runtime' / 'summary.json', runtime_summary(output))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs' / 'phase6_bandit_v1.json')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=8)
    args = parser.parse_args()
    output = args.output or OUTPUT / 'learning' / read(args.config)['run_id']
    prepare(args.config.resolve(), output.resolve(), args.workers)
