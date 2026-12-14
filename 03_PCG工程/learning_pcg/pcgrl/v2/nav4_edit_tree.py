"""Evaluate the four registered root-01 endpoints under the frozen Nav4 protocol."""

from argparse import ArgumentParser
from pathlib import Path

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from ...evidence import verify_evidence
from . import nav4_evaluation as nav4
from .nav4_scores import layout_score


OUTPUT = nav4.OUTPUT.with_name('phase68_nav4_single_tree_v1')
ROOT_ID = 'root-01'
SINGLES = ('root-01.1','root-01.2')
REUSED = (ROOT_ID,*SINGLES)
ENDPOINTS = ('root-01.1.1','root-01.1.2','root-01.2.1','root-01.2.2')
NODES = (*REUSED,*ENDPOINTS)
CAP = 48


def register_tree():
    frozen_file = nav4.OUTPUT/'evaluation_protocol.json'
    frozen = read(frozen_file)
    live,_ = nav4.prepare()
    live['initial_reuse'] = frozen['initial_reuse']
    live['budget']['max_new_effective_battles'] = nav4.CAP-int(frozen['initial_reuse']['eligible'])
    require(live == frozen, 'current evaluator differs from 6.8.2k Nav4')
    comparison_file = nav4.OUTPUT/'comparison.json'
    comparison = read(comparison_file)
    require(comparison['six_layout_evaluation_complete'], 'six-layout baseline incomplete')
    archive = nav4.SOURCE_RUN
    tree_file = archive/'edit_tree.json'
    tree_plan_file = archive/'plan.json'
    tree = {n['id']:n for n in read(tree_file)['nodes']}
    planned = {n['id']:n for n in read(tree_plan_file)['nodes']}
    source_registration = read(archive/'registration.json')
    config = read(archive/'config_snapshot.json')
    cohort = nav4.register(ENDPOINTS,tuple(frozen['seeds']))
    require(all(cohort[k] == frozen[k] for k in ('godot_sha256','combat_hash','scoring_hash')),
            'endpoint battle envelopes differ from frozen Nav4')
    pairs = cohort['pairs']
    reference, spatial, nodes = None, {}, []
    for node in NODES:
        row = tree[node]
        expected_parent = node.rsplit('.',1)[0] if node != ROOT_ID else None
        fields = ('id','layout_hash','seed','depth','parent_id','action','root_id')
        require(all(row.get(k) == planned[node].get(k) for k in fields) and row['parent_id'] == expected_parent
                and row['depth'] == node.count('.') and row['root_id'] == ROOT_ID
                and (node == ROOT_ID or bool(row['action'])),
                f'{node}: original edit identity differs from the registered tree')
        evidence = verify_evidence(archive,row,source_registration,config,reference,full_episodes=True)
        reference = evidence['identity']
        require(reference['space'] == frozen['spatial_source'], f'{node}: spatial evidence differs from Nav4 baseline')
        layout_hash = evidence['layout']['layout_hash']
        space = archive/'space'/layout_hash/'comparison.json'
        info = {'path':space.relative_to(archive).as_posix(),'sha256':file_hash(space),'layout_hash':layout_hash,
                'historical_certificate_sha256':evidence['certificate_sha256']}
        if node in REUSED:
            require(info == frozen['spatial_evidence'][node], f'{node}: reused spatial certificate changed')
        spatial[node] = info
        nodes.append({k:row.get(k) for k in fields})
    require(len(pairs) == CAP and len({row['layout_hash'] for row in nodes}) == 7,
            'tree and battle budgets do not match the registered scope')
    protocol = frozen | {'scope':'phase68-nav4-single-tree/1',
                         'base_protocol_sha256':file_hash(frozen_file),
                         'base_comparison_sha256':file_hash(comparison_file),
                         'source_tree_sha256':file_hash(tree_file),'source_tree_plan_sha256':file_hash(tree_plan_file),
                         'nodes':nodes,'reused_nodes':list(REUSED),'endpoint_nodes':list(ENDPOINTS),
                         'pairs':pairs,'spatial_evidence':spatial,'initial_reuse':{'eligible':False},
                         'analysis':{'normalization_divisor':100,'hv_reference':[0,0,0,0],
                                     'greedy_branch':SINGLES[0],'non_greedy_branch':SINGLES[1]},
                         'budget':{'max_new_effective_battles':CAP,'max_starts_including_retries':CAP+4,
                                   'reused_nav4_battles':36,'depthmap_calls':0,'evolution_requests':0,
                                   'training_requests':0,'new_layouts':0}}
    del protocol['first_layout']
    del protocol['cache_namespace_sha256']
    protocol['cache_namespace_sha256'] = digest(protocol)
    return protocol,frozen


def reuse_root_tree(frozen, nodes=REUSED):
    results = nav4.collect(frozen,nodes=nodes)
    require(len(results) == 12*len(nodes) and all(not row['mechanism_issues'] for _,row in results.values()),
            'frozen root and first-step battle matrices must each pass')
    comparison = {r['node']:r for r in read(nav4.OUTPUT/'comparison.json')['maps']}
    summaries = {}
    for node in nodes:
        expected = {p['id']:p for p in frozen['pairs'] if p['node'] == node}
        score_path = nav4.OUTPUT/'scoring'/node/'score.json'
        score = read(score_path)
        summary = read(nav4.OUTPUT/'scoring'/node/'summary.json')
        episodes = {p['case']['id']:results[key][1]['sha256'] for key,p in expected.items()}
        require(len(episodes) == 12 and episodes == score['episode_sha256']
                and score['backend'] == frozen['backend']
                and score['nav4_protocol_sha256'] == file_hash(nav4.OUTPUT/'evaluation_protocol.json')
                and summary == comparison[node]['nav4']
                and episodes == {p['case']:p['nav4_sha256'] for p in comparison[node]['episodes']},
                f'{node}: archived score receipt differs from the certified battle matrix')
        summaries[node] = (summary,score)
    return results,summaries


def run(action, godot):
    with writer_lock(OUTPUT):
        protocol,frozen = register_tree()
        prior,summaries = reuse_root_tree(frozen)
        publish(OUTPUT/'evaluation_protocol.json',protocol)
        if action == 'register':
            return
        if action == 'run':
            require(godot.is_file() and file_hash(godot) == protocol['godot_sha256'],'wrong Godot binary')
        results = nav4.collect(protocol,output=OUTPUT)
        gates = {}
        for node in ENDPOINTS:
            pairs = [p for p in protocol['pairs'] if p['node'] == node]
            if action == 'run':
                nav4.fill(protocol,pairs,results,godot,output=OUTPUT)
            gate = nav4.layout_gate(node,pairs,results)
            gates[node] = gate
            publish(OUTPUT/'scoring'/node/'mechanism_gate.json',gate)
            if gate['passed']:
                summary = layout_score(protocol,node,results,output=OUTPUT)
                summaries[node] = (summary,read(OUTPUT/'scoring'/node/'score.json'))
                print(f"{node}: {summary['wins']}/12 wins, Q={summary['Q']}",flush=True)
            else:
                print(f"{node}: research score withheld, {gate['findings']}",flush=True)
        require(len(results) == CAP and len(prior | results) == 84, 'incomplete or duplicated single-tree evidence')
        from .nav4_tree_value import report_tree

        publish(OUTPUT/'analysis.json',report_tree(protocol,prior | results,summaries,gates))
        print('48 new and 36 reused Nav4 battles verified',flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('register','run','verify'))
    parser.add_argument('--godot',type=Path,default=Path(read(ROOT/'configs/phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    run(args.action,args.godot)
