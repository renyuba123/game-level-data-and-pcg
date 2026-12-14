"""Compare real Nav4 tree endpoints on the registered four-objective reference."""

from math import isfinite

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.shell_pilot import dominates
from ...bandit.policy import EPS, reward
from ...evidence import AXES
from .nav4_edit_tree import ENDPOINTS, OUTPUT, ROOT_ID, SINGLES
from .nav4_scores import behavior


def node_result(node, results, summaries, gates):
    key = node['id']
    cases = sorted((diag for case,(_,diag) in results.items() if case.startswith(key+'/')), key=lambda d:d['case'])
    require(len(cases) == 12, f'{key}: wrong number of Nav4 battles')
    summary, score = summaries.get(key, (None,None))
    gate = gates.get(key)
    passed = gate['passed'] if gate else all(not case['mechanism_issues'] for case in cases)
    axes = summary['axes'] if summary else dict.fromkeys(AXES)
    research = bool(passed and summary and summary['complete_axes'] and summary['rank_eligible'] and
                    all(isinstance(axes[k],(float,int)) and isfinite(axes[k]) and 0 <= axes[k] <= 100 for k in AXES))
    admission = score['raw']['checks'] if score else None
    return node | {'scores':axes,'Q':summary['Q'] if research else None,
                   'behavior':behavior([row['metrics'] for row in cases]),
                   'mechanism_passed':passed,
                   'mechanism_findings':gate['findings'] if gate else {},
                   'research_comparable':research,
                   'formal_selection_allowed':bool(score and score['formal_selection_allowed']),
                   'score_status':summary['score_status'] if summary else None,
                   'score_reasons':summary['status_reasons'] if summary else [],
                   'missing_measurements':summary['missing_measurements'] if summary else [],
                   'input_checks':admission,
                   # The existing HV utility expects the research adapter's
                   # completeness flag. The source scorer's status is kept above.
                   'status':'COMPLETE_DRAFT' if research else 'UNCERTAIN',
                   'episodes':[{'id':case['case'],'sha256':case['sha256'],
                                'result':case['metrics']['result'],'phase':case['metrics']['end_phase'],
                                'duration_s':case['metrics']['duration_s'],'mechanism_issues':case['mechanism_issues']}
                               for case in cases]}


def compare_tree(nodes):
    by_id = {r['id']:r for r in nodes}
    root = by_id[ROOT_ID]
    comparable = [r for r in nodes if r['research_comparable']]
    for row in nodes:
        research = row['research_comparable']
        row['marginal_hv'] = reward([root],row) if research and root['research_comparable'] else None
        row['dominates'] = sorted(r['id'] for r in comparable if research and dominates(row,r))
        row['dominated_by'] = sorted(r['id'] for r in comparable if research and dominates(r,row))
        row['pareto_front'] = not row['dominated_by'] if research else None

    for row in nodes:
        parent = by_id.get(row['parent_id'])
        edge_comparable = parent is not None and row['marginal_hv'] is not None and parent['marginal_hv'] is not None
        row['signed_hv_from_parent'] = row['marginal_hv']-parent['marginal_hv'] if edge_comparable else None
        row['add_hv_to_parent_front'] = reward([root,parent],row) if edge_comparable else None
        row['axis_deltas_from_parent'] = {k:row['scores'][k]-parent['scores'][k]
                                          if parent and row['scores'][k] is not None and parent['scores'][k] is not None
                                          else None for k in AXES}

    single = [by_id[k] for k in SINGLES if by_id[k]['marginal_hv'] is not None]
    second = [by_id[k] for k in ENDPOINTS if by_id[k]['signed_hv_from_parent'] is not None]

    def best(rows):
        row = max(rows,key=lambda r:(r['marginal_hv'],-r['depth'],r['id']),default=None)
        return {'id':row['id'],'hv':row['marginal_hv']} if row is not None else None

    def delta(after, before):
        return after['hv']-before['hv'] if after and before else None

    best_single, best_two = best(single), best(second)
    greedy = best([r for r in second if r['parent_id'] == SINGLES[0]])
    non_greedy = best([r for r in second if r['parent_id'] == SINGLES[1]])
    stop = best([*single,*second])
    forced_gain = delta(best_two,best_single)
    return {'best_single':best_single,'best_greedy_two':greedy,'best_nongreedy_two':non_greedy,'best_forced_two':best_two,
            'best_with_stop':stop,'forced_two_minus_single':forced_gain,
            'with_stop_minus_single':delta(stop,best_single),
            'non_greedy_minus_best_single':delta(non_greedy,best_single),
            'non_greedy_minus_greedy_two':delta(non_greedy,greedy),
            'greedy_minus_best_single':delta(greedy,best_single),
            'any_observed_two_step_uplift':forced_gain is not None and forced_gain > EPS,
            'comparable_single_count':len(single),'comparable_two_count':len(second),
            'pareto_ids':sorted(row['id'] for row in comparable if row['pareto_front'])}


def report_tree(protocol, results, summaries, gates):
    require(protocol['analysis']['hv_reference'] == [0,0,0,0]
            and protocol['analysis']['normalization_divisor'] == 100
            and (protocol['analysis']['greedy_branch'],protocol['analysis']['non_greedy_branch']) == SINGLES,
            'recorded comparison settings changed')
    rows = [node_result(node,results,summaries,gates) for node in protocol['nodes']]
    comparison = compare_tree(rows)
    return {'schema':'phase68-nav4-single-tree/analysis-1',
            'protocol_sha256':file_hash(OUTPUT/'evaluation_protocol.json'),
            'budget':protocol['budget'],'new_battles':48,'reused_battles':36,
            'nodes':rows,'comparison':comparison,
            'godot_launches':len(list(OUTPUT.glob('attempts/*/launch.json')))}
