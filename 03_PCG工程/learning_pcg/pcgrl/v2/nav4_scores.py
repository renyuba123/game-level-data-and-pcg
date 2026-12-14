"""Score accepted Nav4 layouts and compare historical evidence without mixing protocols."""

from collections import Counter

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read
from ...bandit.trial import publish
from ...evidence import AXES
from . import nav3_battle_metrics as metrics
from . import nav3_battle_pilot as pilot
from . import nav3_full_score as scoring
from . import nav3_generalization as prior
from .nav4_evaluation import OUTPUT, PROTOCOL, SOURCE_RUN


def layout_score(protocol, node, results, *, output=OUTPUT):
    pairs = [p for p in protocol['pairs'] if p['node'] == node]
    require(len(pairs) == 12 and all(p['id'] in results and not results[p['id']][1]['mechanism_issues'] for p in pairs),
            'layout must pass all twelve battles before scoring')
    spatial = protocol['spatial_evidence'][node]
    space_path = SOURCE_RUN/spatial['path']
    require(file_hash(space_path) == spatial['sha256'], 'reused spatial evidence changed')
    packet = read(SOURCE_RUN/pairs[0]['package'])
    recipe = {'backend':protocol['backend'],'layout_scale':protocol['case_parameters']['layout_scale'],
              'layout_hash':spatial['layout_hash'],'package_hash':packet['package_hash'],
              'cases':{p['case']['id']:results[p['id']][1]['sha256'] for p in pairs}}
    # Godot may serialize registered integer seeds as JSON floating point
    # values. Use the certified case identity checked against each raw result.
    new = [read(results[p['id']][0]) | {'case':p['case']} for p in pairs]
    recipe['combat'] = new[0]['combat']
    key = file_hash(output/'evaluation_protocol.json')
    score = scoring.calculate(packet,space_path,new,recipe,key)
    del score['nav3_protocol_sha256']
    score.update(nav4_protocol_sha256=key,episode_sha256=recipe['cases'])
    minimum = protocol['case_parameters']['minimum_winning_routes']
    baseline_file = (SOURCE_RUN/pairs[0]['historical']).parent.parent/'score.json'
    historical = read(baseline_file)
    require(score['available_scores']['S'] == historical['available_scores']['S'], 'S changed on identical spatial evidence')
    # Preserve the scorer's original measurements and suppress D/Q in the
    # comparison if the required number of winning routes is unavailable.
    new_summary = scoring.score_view(score,new,minimum)
    if new_summary['wins'] < minimum:
        new_summary['axes'] = new_summary['axes'] | {'D':None}
        new_summary['complete_axes'] = False
    publish(output/'scoring'/node/'score.json',score)
    publish(output/'scoring'/node/'summary.json',new_summary)
    return new_summary


def behavior(aggregate):
    return {'battles':len(aggregate),'outcomes':Counter(row['result'] for row in aggregate),
            'phase2':sum(row['end_phase'] == 2 for row in aggregate),
            'boss_crossings':sum(len(row['door_crossings']['boss']) for row in aggregate),
            'boss_hp_depleted':sum(row['boss_hp_depleted'] for row in aggregate),
            'duration_s':sum(row['duration_s'] for row in aggregate),
            'stall_s':sum(row['stall_s'] for row in aggregate),'oscillation_s':sum(row['oscillation_s'] for row in aggregate)}


def paired_report(protocol, results, first_gate):
    previous = read(prior.OUTPUT/'registration.json')
    _, nav3_later = pilot.ledger(previous,prior.OUTPUT)
    _, nav3_early = pilot.ledger(read(pilot.OUTPUT/'registration.json'))
    nav3 = nav3_early | nav3_later
    require(len(nav3) == 38, 'Nav3 historical reference differs')
    layouts = []
    for node in dict.fromkeys(p['node'] for p in protocol['pairs']):
        pairs = [p for p in protocol['pairs'] if p['node'] == node]
        packet = read(SOURCE_RUN/pairs[0]['package'])
        old_raw = [read(SOURCE_RUN/p['historical']) for p in pairs]
        old = [metrics.evidence(r,packet,None)[0] for r in old_raw]
        old_score = read((SOURCE_RUN/pairs[0]['historical']).parent.parent/'score.json')
        baseline = scoring.score_view(old_score,old_raw,protocol['case_parameters']['minimum_winning_routes'])
        match_nav3, match_nav4, observations = [], [], []
        for pair, before in zip(pairs, old):
            case = pair['id']
            if case not in results:
                continue
            after = results[case][1]['metrics']
            local = {'case':pair['case']['id'], 'historical_result':before['result'], 'nav4_result':after['result'],
                     'historical_phase':before['end_phase'],'nav4_phase':after['end_phase'],
                     'historical_boss_hp':before['boss_hp_end'],'nav4_boss_hp':after['boss_hp_end'],
                     'historical_duration_s':before['duration_s'],'nav4_duration_s':after['duration_s'],
                     'nav4_boss_passages':len(after['door_crossings']['boss']),'nav4_stall_s':after['stall_s'],
                     'nav4_oscillation_s':after['oscillation_s'],'nav4_sha256':results[case][1]['sha256'],
                     'mechanism_issues':results[case][1]['mechanism_issues']}
            if case in nav3:
                middle = metrics.evidence(read(nav3[case]),packet,None)[0]
                local['nav3_result'] = middle['result']
                match_nav3.append(middle)
                match_nav4.append(after)
            observations.append(local)
        scores_path = OUTPUT/'scoring'/node/'summary.json'
        current = read(scores_path) if scores_path.is_file() else None
        layouts.append({'node':node,'historical':baseline,'nav4':current,'original_behavior':behavior(old),
                        'nav4_behavior':behavior([results[p['id']][1]['metrics'] for p in pairs if p['id'] in results]),
                        'nav3_paired':behavior(match_nav3),'nav4_paired':behavior(match_nav4),'episodes':observations,
                        'deltas':{axis:current['axes'][axis]-baseline['axes'][axis] if current is not None
                                  and current['axes'][axis] is not None and baseline['axes'][axis] is not None else None
                                  for axis in AXES}})
    def ranks(arm, common=False):
        eligible = {r['node']:r[arm]['Q'] for r in layouts if r[arm] and r[arm]['Q'] is not None and
                    (not common or all(r[v] and r[v]['Q'] is not None for v in ('historical','nav4')))}
        return {k:1+sum(other > q for other in eligible.values()) for k,q in eligible.items()}

    return {'schema':PROTOCOL+'/comparison','first_gate':first_gate,'maps':layouts,
            'complete_axes':{v:sum(bool(r[v] and r[v]['complete_axes']) for r in layouts) for v in ('historical','nav4')},
            'q_ranks':{v:ranks(v) for v in ('historical','nav4')},'q_ranks_common':{v:ranks(v,True) for v in ('historical','nav4')},
            'six_layout_evaluation_complete':len(results)==72 and all(r['nav4'] for r in layouts),
            'new_battles':len(results)-int(protocol['initial_reuse']['eligible']),
            'reused_nav4_battles':int(protocol['initial_reuse']['eligible']),'nav3_reference_battles':38,
            'depthmap_calls':0,'evolution_requests':0,'training_requests':0}
