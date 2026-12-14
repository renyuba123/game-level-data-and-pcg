"""Execute the frozen six-layout Nav4 scoring trial with isolated case receipts."""

from argparse import ArgumentParser
from math import isclose
from pathlib import Path

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.godot_measurements import audit_resources
from combat_pcg.scoring import default_config
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from . import nav3_battle_metrics as metrics
from . import nav3_full_score as scoring
from . import nav3_generalization as prior
from . import path_stability as nav4
from .nav3_battle_pilot import SOURCE_RUN, register


OUTPUT = prior.OUTPUT.with_name('phase68_nav4_evaluation_v1')
PROTOCOL = 'phase68-nav4-frozen-evaluation/1'
FIRST_NODE = 'root-07.1'
ORIGINAL = nav4.OUTPUT/'attempts/11/result.json'
CAP = 72
LAUNCH_CAP = 78
ENGINE = (nav4.RUNNER, nav4.PROBE, nav4.POLICY)
SCREEN = 'learning_pcg/pcgrl/v2/nav3_battle_metrics.py'
PASSAGE = 'learning_pcg/pcgrl/v2/fixed_input_metrics.py'


def prepare():
    candidate_path = nav4.OUTPUT/'candidate_protocol.json'
    candidate = read(candidate_path)
    nav_plan = nav4.registration()
    require(candidate == nav4.candidate_protocol(nav_plan), 'Nav4 implementation differs from mechanism acceptance')
    require(read(nav4.OUTPUT/'window_check.json')['passed'] and read(nav4.OUTPUT/'mechanism_check.json')['passed'],
            'Nav4 mechanism acceptance missing')
    old_protocol_path = prior.OUTPUT/'nav3_evaluation_protocol.json'
    old = read(old_protocol_path)
    old_registration = read(prior.OUTPUT/'registration.json')
    historical = register(prior.NODES, prior.SEEDS)
    require(historical['pairs'] == old_registration['pairs'] and len(historical['pairs']) == CAP,
            'historical evaluation cohort differs')
    require(all(file_hash(ROOT/path) == checksum for path,checksum in old['scoring_files'].items())
            and file_hash(ROOT/'combat_pcg/scoring_config.json') == old['scoring_config_sha256']
            and file_hash(Path(scoring.__file__)) == old['scorer_adapter_sha256'],
            'scoring code differs from the certified comparison')
    for info in old['spatial_evidence'].values():
        require(file_hash(SOURCE_RUN/info['path']) == info['sha256'], 'certified DepthmapX evidence changed')
    pairs = sorted(historical['pairs'], key=lambda p: p['node'] != FIRST_NODE)
    protocol = {'schema':PROTOCOL,'backend':candidate['backend'],'navigation_implementation':candidate['implementation'],
                'navigation_candidate_sha256':file_hash(candidate_path),'navigation_namespace':candidate['cache_namespace_sha256'],
                'godot_sha256':nav_plan['godot_sha256'],
                'engine_scripts':{k: candidate['scripts_sha256'][k] for k in ENGINE},
                'combat_hash':historical['combat_hash'],'scoring_hash':historical['scoring_hash'],
                'scoring_files':old['scoring_files'],'scoring_config_sha256':old['scoring_config_sha256'],
                'scorer_adapter_sha256':old['scorer_adapter_sha256'],
                'mechanism_screen_sha256':{p:file_hash(ROOT/p) for p in (SCREEN,PASSAGE)},
                'spatial_source':old['spatial_source'],'spatial_evidence':old['spatial_evidence'],
                'historical_nav3_protocol_sha256':file_hash(old_protocol_path),'nav3_reference_battles':38,
                'case_parameters':old['episode_fields'],'policies':['output','occlusion','supply'],'seeds':list(prior.SEEDS),
                'first_layout':FIRST_NODE,'pairs':pairs,
                'budget':{'max_new_effective_battles':CAP,'max_starts_including_retries':LAUNCH_CAP,'depthmap_calls':0,
                          'evolution_requests':0,'training_requests':0}}
    protocol['cache_namespace_sha256'] = digest(protocol)
    return protocol, nav_plan


def check_case(protocol, pair, path, key, *, reference=None, packet=None):
    raw = read(path)
    historical = read(SOURCE_RUN/pair['historical']) if reference is None else reference
    require(raw['schema'] == protocol['backend'] and raw['navigation_implementation'] == protocol['navigation_implementation']
            and raw['mode'] == 'auto' and raw['cache_key'] == key and raw['case'] == pair['case']
            and raw['case_id'] == pair['case']['id']
            and all(raw[k] == historical[k] for k in ('package_hash','layout_hash','physics_hz','layout_scale','ability',
                                                      'combat','telemetry','controls_version'))
            and raw['events'][0] == historical['events'][0], f'{pair["id"]}: wrong battle identity')
    n = len(raw['frames'])
    require(n > 0 and n == len(raw['inputs']) == len(raw['navigation'])
            and all(row['step'] == i and row['boss_after'] == frame['b']
                    for i,(frame,row) in enumerate(zip(raw['frames'],raw['navigation']),1))
            and raw['result'] in ('victory','death','timeout') and raw['result'] == raw['events'][-1]['kind']
            and raw['events'][-1]['step'] == n and isclose(raw['duration_s'],n/raw['physics_hz'])
            and n <= round(raw['combat']['simulation']['time_limit_s']*raw['physics_hz'])+2
            and isclose(raw['boss_merge_factor'],.01,abs_tol=1e-7) and isclose(raw['player_merge_factor'],.1,abs_tol=1e-7),
            f'{pair["id"]}: incomplete battle or invalid navigation settings')
    if packet is None:
        packet = read(SOURCE_RUN/pair['package'])
    audit_resources(raw,raw['combat'],packet)
    proof = metrics.evidence(raw,packet,(path.parent/'godot.log').read_text(encoding='utf8'))[0]
    return {'case':pair['id'],'sha256':file_hash(path),'mechanism_issues':metrics.check_mechanism(proof,raw['physics_hz']),
            'metrics':proof}


def admit_previous(protocol, nav_plan):
    pair = next(p for p in protocol['pairs'] if p['id'] == nav4.CASE)
    candidate = read(nav4.OUTPUT/'candidate_protocol.json')
    key = nav4.candidate_spec(nav_plan,candidate,nav4.CASE)['cache_key']
    try:
        proof = read(nav4.OUTPUT/'full_check.json')
        receipt = read(ORIGINAL.parent/'launch.json')
        require(proof['passed'] and proof['nav4_sha256'] == file_hash(ORIGINAL)
                and receipt['godot_sha256'] == protocol['godot_sha256']
                and receipt['request_sha256'] == file_hash(ORIGINAL.parent/'request.json'),
                'the existing complete battle did not match its run receipt')
        nav4.check_candidate_sources(ORIGINAL,ENGINE)
        validated = check_case(protocol,pair,ORIGINAL,key)
        require(not validated['mechanism_issues'], 'the existing complete battle did not pass the unchanged screen')
    except (OSError, ValueError, KeyError) as exc:
        return {'eligible':False, 'case':pair['id'], 'reason':str(exc)}
    return {'eligible':True,'case':pair['id'],'sha256':validated['sha256'],'original_cache_key':key,
            'candidate_receipt_sha256':file_hash(ORIGINAL.parent/'launch.json')}


def engine_spec(protocol, pair, *, output=OUTPUT):
    # The accepted runner uses the certified old case as its combat and setup
    # envelope. In auto mode it chooses all control input live under Nav4.
    envelope = read(SOURCE_RUN/pair['historical'])
    fields = ('combat','layout_scale','case_id','ability','controls_version','telemetry','package_hash')
    require(envelope['case_id'] == pair['case']['id'] and envelope['ability'] == pair['case']['ability'],
            f'{pair["id"]}: historical envelope mismatches the registered case')
    virtual_input = output/'inputs'/pair['node']/f'{envelope["case_id"]}.json'
    publish(virtual_input,{k:envelope[k] for k in fields} | {'case':pair['case']})
    return {'mode':'auto','windows':[],'replay':str(virtual_input),'envelope_sha256':file_hash(virtual_input),
            'package':str(SOURCE_RUN/pair['package']),'implementation':protocol['navigation_implementation'],
            'policy_script':'res://'+nav4.POLICY,
            'cache_key':digest({'namespace':protocol['cache_namespace_sha256'],'id':pair['id'],
                                'inputs':pair['historical_sha256']})}


def collect(protocol, *, output=OUTPUT, nodes=None):
    pairs = {p['id']:p for p in protocol['pairs']}
    results = {}
    for i,record in enumerate(sorted((output/'attempts').glob('*/launch.json')),1):
        row = read(record)
        case = row['kind']
        require(row['number'] == i and row['godot_sha256'] == protocol['godot_sha256']
                and row['request_sha256'] == file_hash(record.parent/'request.json')
                and case in pairs, 'launch ledger or inputs changed')
        if nodes is not None and pairs[case]['node'] not in nodes:
            continue
        path = record.parent/'result.json'
        if not path.is_file():
            continue
        require(case not in results and case != (protocol['initial_reuse']['case'] if protocol['initial_reuse']['eligible'] else None),
                'duplicate complete battle')
        saved = read(record.parent/'request.json')
        require(saved == engine_spec(protocol,pairs[case],output=output) | {'output':str(path)}, 'archived request differs')
        nav4.check_candidate_sources(path,ENGINE)
        require(read(record.parent/'exit.json')['returncode'] == 0, 'battle process exited unsuccessfully')
        diag = check_case(protocol,pairs[case],path,saved['cache_key'])
        publish(record.parent/'case_evidence.json',diag)
        results[case] = (path,diag)
    require(len(results) <= protocol['budget']['max_new_effective_battles'], 'effective battle budget exceeded')
    reuse = protocol['initial_reuse']
    if reuse['eligible'] and (nodes is None or pairs[reuse['case']]['node'] in nodes):
        diag = check_case(protocol,pairs[reuse['case']],ORIGINAL,reuse['original_cache_key'])
        require(diag['sha256'] == reuse['sha256'], 'reused battle changed')
        results[reuse['case']] = (ORIGINAL,diag)
    return results


def fill(protocol, pairs, results, godot, *, output=OUTPUT):
    for pair in pairs:
        if pair['id'] in results:
            continue
        require(len(results)-int(protocol['initial_reuse']['eligible']) < protocol['budget']['max_new_effective_battles'],
                'effective battle budget exhausted')
        spec = engine_spec(protocol,pair,output=output)
        path = nav4.launch(godot,nav4.RUNNER,spec,pair['id'],ENGINE,output=output,
                           start_cap=protocol['budget']['max_starts_including_retries'])
        report = check_case(protocol,pair,path,spec['cache_key'])
        publish(path.parent/'case_evidence.json',report)
        results[pair['id']] = (path,report)
        print(f"{pair['id']} {report['metrics']['result']} {report['mechanism_issues']}",flush=True)


def layout_gate(node, pairs, results):
    require(len(pairs) == 12 and all(p['id'] in results for p in pairs), f'{node}: battle matrix incomplete')
    found = {p['id']:results[p['id']][1]['mechanism_issues'] for p in pairs if results[p['id']][1]['mechanism_issues']}
    return {'passed':not found,'layout':node,'battles':len(pairs),'findings':found,
            'episode_hashes':{p['id']:results[p['id']][1]['sha256'] for p in pairs}}


def run(command, godot):
    with writer_lock(OUTPUT):
        protocol, nav_plan = prepare()
        reused = admit_previous(protocol,nav_plan)
        protocol['initial_reuse'] = reused
        protocol['budget']['max_new_effective_battles'] = CAP-int(reused['eligible'])
        publish(OUTPUT/'evaluation_protocol.json',protocol)
        if command == 'register':
            print(f'Registered Nav4: archived battle eligible={reused["eligible"]}',flush=True)
            return
        if command != 'verify':
            require(godot.is_file() and file_hash(godot) == protocol['godot_sha256'], 'wrong Godot version')
        from .nav4_scores import layout_score, paired_report

        results = collect(protocol)
        first = [p for p in protocol['pairs'] if p['node'] == FIRST_NODE]
        if command == 'first':
            fill(protocol,first,results,godot)
        gate = layout_gate(FIRST_NODE,first,results)
        publish(OUTPUT/'first_gate.json',gate)
        if gate['passed']:
            first_score = layout_score(protocol,FIRST_NODE,results)
            print(f"First layout passed. Nav4 axes={first_score['axes']}, Q={first_score['Q']}",flush=True)
        else:
            print(f"First layout withheld: {gate['findings']}",flush=True)
        if command == 'first' and gate['passed']:
            return
        if gate['passed']:
            for node in dict.fromkeys(p['node'] for p in protocol['pairs'] if p['node'] != FIRST_NODE):
                pairs = [p for p in protocol['pairs'] if p['node'] == node]
                if command == 'remaining':
                    fill(protocol,pairs,results,godot)
                if not all(p['id'] in results for p in pairs):
                    continue
                check = layout_gate(node,pairs,results)
                publish(OUTPUT/'scoring'/node/'mechanism_gate.json',check)
                if check['passed']:
                    layout_score(protocol,node,results)
                else:
                    print(f"{node} withheld: {check['findings']}",flush=True)
        if gate['passed'] and len(results) != CAP:
            print(f'Nav4 verified {len(results)}/72 retained episodes; full comparison is pending.',flush=True)
            return
        comparison = paired_report(protocol,results,gate)
        publish(OUTPUT/'comparison.json',comparison)
        print(f"Nav4 {len(results)}/72 complete episodes, "
              f"experiment complete={comparison['six_layout_evaluation_complete']}",flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('first','remaining','register','verify'))
    parser.add_argument('--godot',type=Path,default=Path(read(ROOT/'configs/phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    run(args.command,args.godot)
