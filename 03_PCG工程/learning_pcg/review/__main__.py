"""Recompute Phase 6.6 admission from archived Phase 6 trial evidence."""

from combat_pcg.godot_batch import file_hash
from full_pcg.common import read
from ..__main__ import OUTPUT
from ..bandit.trial import publish


RUNS = {'6.2': 'phase6_surrogate_offline_v1', '6.3': 'phase6_paired_edits_measured_v1',
        '6.4': 'phase6_contextual_bandit_v1', '6.5': 'phase6_pcgrl_two_step_v1'}


def compare_inputs(results):
    screening = results['6.2']['gate']['passed']
    edit = results['6.3']['gate']['passed']
    bandit, trajectories = results['6.4']['passed'], results['6.5']['passed']
    gates = {'D': {'6.2 score surrogate': screening}, 'E': {'6.3 edit model or 6.4 bandit': edit or bandit},
             'F': {'6.5 PCGRL': trajectories}, 'G': {'6.2 score surrogate': screening, '6.5 PCGRL': trajectories}}
    return {'B': {'state': 'historical_baseline', 'experiment_launched': False}, **{
        group: {'state': 'ready_for_G0_G2' if all(checks.values()) else 'blocked_by_component_gate',
                'checks': checks, 'experiment_launched': False,
                'failed': [name for name, value in checks.items() if not value]}
        for group, checks in gates.items()}}


def main():
    origin = OUTPUT / 'learning'
    results, files, budgets = {}, {}, {}
    for stage, name in RUNS.items():
        path = origin / name / 'metrics.json'
        results[stage] = read(path)
        files[stage] = {'run': name, 'metrics_sha256': file_hash(path)}
        runtime = path.parent / 'runtime' / 'summary.json'
        counts = read(runtime)['counts'] if runtime.exists() else {}
        budgets[stage] = {'godot_battles': counts.get('godot_episodes_certified', 0),
                          'depthmap_cli': counts.get('depthmap:complete', 0), 'official_requests': 0}
    baseline_name = 'shell_sampling_focused_g20_v1'
    baseline = OUTPUT / 'runs' / baseline_name / 'overview.json'
    track = {'schema': 'phase6-comparison-review/1', 'sources': files,
             'baseline': {'run': baseline_name, 'overview_sha256': file_hash(baseline)},
             'component_budgets': budgets, 'comparison_admission': compare_inputs(results),
             'prospective_generation_requests': 0, 'official_requests': 0,
             'equal_total_compute_experiment_executed': False}
    publish(origin / 'phase6_comparison_v1' / 'summary.json', track)
    print(f"Phase 6.6 admission saved | {', '.join(group for group, row in track['comparison_admission'].items() if row['state'] == 'ready_for_G0_G2') or 'no new eligible group'}")


if __name__ == '__main__':
    main()
