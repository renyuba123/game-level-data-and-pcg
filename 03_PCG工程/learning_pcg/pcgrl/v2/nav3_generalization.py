"""Run the isolated 6.8.2i budget, with a mechanism gate before full scoring."""

from argparse import ArgumentParser
from pathlib import Path

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from . import nav3_battle_metrics as metrics
from . import nav3_battle_pilot as pilot


OUTPUT = pilot.OUTPUT.with_name('phase68_nav3_generalization_v1')
NEW_NODES = ('root-01.1', 'root-01.2', 'root-07.1')
NODES = (*NEW_NODES, *pilot.NODES)
SEEDS = (0, 1, 2, 3)
MAX_NEW = 63
PROTOCOL = 'phase68-nav3-frozen-evaluation/1'


def prepare():
    plan = pilot.register(NODES, SEEDS)
    config = read(pilot.SOURCE_RUN/'config_snapshot.json')
    require(tuple(config['policies']) == pilot.POLICIES and tuple(config['scenario_seeds']) == SEEDS,
            'historical scenario matrix changed')
    previous_file = pilot.OUTPUT/'registration.json'
    previous = read(previous_file)
    require(previous == pilot.register(), '6.8.2h registration no longer matches live implementation')
    _, raw = pilot.ledger(previous)
    old = {pair['id']: pair for pair in previous['pairs']}
    matching = {pair['id']: pair for pair in plan['pairs'] if pair['id'] in old}
    require(len(raw) == len(matching) == 9 and old == matching, 'cannot reuse all nine nav3 pilot cases')
    require(len(plan['pairs'])-len(raw) == MAX_NEW, 'new evaluation would exceed budget')
    plan.update(schema='phase68-nav3-generalization/1', nodes=list(NODES), generalization_nodes=list(NEW_NODES),
                stage1_ids=[pair['id'] for pair in plan['pairs']
                            if pair['node'] in NEW_NODES and pair['case']['seed'] == 0],
                pilot_registration_sha256=file_hash(previous_file),
                prior_battles={pair: file_hash(path) for pair, path in raw.items()},
                space_identity={k: config[k] for k in ('grid', 'layout_scale', 'decision_variant')},
                budget={'effective_battles': MAX_NEW, 'godot_launches': MAX_NEW+6, 'depthmap_calls': 0,
                        'evolution_requests': 0, 'training_requests': 0})
    return plan, raw


def freeze_or_check(path, value):
    if path.exists():
        require(read(path) == value, f'frozen evidence changed: {path.name}')
    else:
        publish(path, value)


def observed(pair, path):
    return metrics.evidence(read(path), read(pilot.SOURCE_RUN/pair['package']),
                            (path.parent/'godot.log').read_text(encoding='utf8'))[0]


def gate(plan, attempts, raw):
    ids = plan['stage1_ids']
    pairs = [pair for pair in plan['pairs'] if pair['id'] in ids]
    require(len(pairs) == 9 and set(ids) <= raw.keys(), 'generalization matrix incomplete')
    summary, view = metrics.produce(plan | {'pairs': pairs}, [a for a in attempts if a['pair'] in ids],
                                    {case_id:raw[case_id] for case_id in ids}, require_focal_gate=False)
    summary['schema'] = 'phase68-nav3-generalization-gate/1'
    freeze_or_check(OUTPUT/'generalization.json', summary)
    freeze_or_check(OUTPUT/'viewer.json', view)
    return summary


def execute(godot, plan, cases, present, number, *, stop_on_defect):
    for pair in cases:
        case_id = pair['id']
        if case_id not in present:
            number += 1
            pilot.launch(godot, plan, number, pair, OUTPUT)
            path = OUTPUT/'attempts'/f'{number:02}'/'episode.json'
            require(path.is_file(), 'Godot did not produce a complete battle. See archived log before retrying.')
            episode = pilot.validate_episode(plan, pair, path)
            present[case_id] = path
            print(case_id, episode['result'], flush=True)
        if stop_on_defect:
            issues = metrics.check_mechanism(observed(pair, present[case_id]), plan['physics_hz'])
            if issues:
                finding = {'id': case_id, 'issues': issues, 'episode_sha256': file_hash(present[case_id])}
                freeze_or_check(OUTPUT/'completion_halt.json', finding)
                return finding
    return None


def run(command, godot):
    with writer_lock(OUTPUT):
        plan, prior = prepare()
        freeze_or_check(OUTPUT/'registration.json', plan)
        attempts, new = pilot.ledger(plan, OUTPUT)
        require(not (prior.keys() & new.keys()), 'reused pilot case was launched again')
        if command in ('generalize', 'complete'):
            require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'wrong Godot version')
        if command == 'generalize':
            execute(godot, plan, [pair for pair in plan['pairs'] if pair['id'] in plan['stage1_ids']],
                    new, len(attempts), stop_on_defect=False)
            attempts, new = pilot.ledger(plan, OUTPUT)
        summary = gate(plan, attempts, new)
        print(f"Generalization: {summary['nav3_battles']} paired battles, "
              f"{len(summary['mechanism_issues'])} mechanism findings.", flush=True)
        if command == 'generalize' or not summary['mechanism_pilot_passed']:
            return
        from .nav3_full_score import freeze_protocol, score_maps

        protocol = freeze_protocol(plan)
        halt_path = OUTPUT/'completion_halt.json'
        if halt_path.exists():
            from .nav3_halt import publish_halt

            report = publish_halt(plan, read(halt_path), attempts, prior, new)
            print(f"Completion halted at {report['halt']['id']}: {len(new)} new battles, "
                  f"{len(prior | new)}/72 available. Scores withheld.", flush=True)
            return
        if command == 'complete':
            pending = [pair for pair in plan['pairs'] if pair['id'] not in prior and pair['id'] not in plan['stage1_ids']]
            finding = execute(godot, plan, pending, new, len(attempts), stop_on_defect=True)
            if finding:
                from .nav3_halt import publish_halt

                attempts, new = pilot.ledger(plan, OUTPUT)
                publish_halt(plan, finding, attempts, prior, new)
                print(f'Completion stopped: {finding}. Scores withheld.', flush=True)
                return
            attempts, new = pilot.ledger(plan, OUTPUT)
        combined = prior | new
        if len(combined) != len(plan['pairs']):
            print(f'Full score withheld: {len(new)} new battles, {len(combined)}/72 available.', flush=True)
            return
        comparison = score_maps(plan, protocol, attempts, combined)
        freeze_or_check(OUTPUT/'score_comparison.json', comparison)
        print(f"Scored {len(comparison['maps'])}/6 layouts with {len(new)} new battles.", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('generalize', 'complete', 'verify'))
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    run(args.command, args.godot)


if __name__ == '__main__':
    main()
