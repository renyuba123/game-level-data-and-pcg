"""Keep all path-stability launches and evidence in a separate 20-start ledger."""

from argparse import ArgumentParser
from collections import Counter
from math import dist, isclose
import os
from pathlib import Path
import subprocess

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.godot_measurements import audit_resources
from full_pcg.common import ROOT, digest, read
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.trial import publish
from . import nav3_battle_metrics as metrics
from . import nav3_generalization as previous
from . import navigation_acceptance as matrix
from . import navigation_waypoints as nav3_matrix
from .nav3_battle_pilot import SOURCE_RUN


OUTPUT = previous.OUTPUT.with_name('phase68_path_stability_v1')
SUBDIR = 'full_pcg/godot/navigation_v4/'
RUNNER = SUBDIR+'path_probe.gd'
PROBE = SUBDIR+'path_probe_level.gd'
POLICY = SUBDIR+'target_projection.gd'
MECHANISM_RUNNER = SUBDIR+'acceptance.gd'
MECHANISM_LEVEL = SUBDIR+'mechanism_level.gd'
IMPLEMENTATION = 'godot-boss-navigation/4'
MAX_STARTS = 20
CASE = 'root-07.1/output_2'
WINDOWS = ({'first':1086, 'last':1149}, {'first':3090, 'last':3153})


def registration():
    frozen = read(previous.OUTPUT/'registration.json')
    protocol = read(previous.OUTPUT/'nav3_evaluation_protocol.json')
    halt = read(previous.OUTPUT/'completion_halt.json')
    require(halt['id'] == CASE, 'unexpected source incident')
    pair = next(row for row in frozen['pairs'] if row['id'] == CASE)
    archive = previous.OUTPUT/'attempts/29/episode.json'
    require(file_hash(archive) == halt['episode_sha256'], 'archived failing episode changed')
    require(all(file_hash(ROOT/k) == h for k,h in protocol['navigation_sha256'].items()), 'archived nav3 code changed')
    require(all(file_hash(ROOT/k) == h for k,h in read(SOURCE_RUN/'registration.json')['implementation'].items()
                if k in ('project.godot', 'full_pcg/godot/combat_level.gd', 'full_pcg/godot/layout_decoder.gd',
                         'full_pcg/godot/auto_combat_level.gd', 'full_pcg/godot/replay_combat_level.gd')),
            'shared engine differs from the certified replay')
    package = SOURCE_RUN/pair['package']
    return {'case':CASE, 'archive_sha256':file_hash(archive), 'package':pair['package'], 'package_sha256':file_hash(package),
            'prior_protocol_sha256':file_hash(previous.OUTPUT/'nav3_evaluation_protocol.json'),
            'godot_sha256':frozen['godot_sha256'], 'layout_scale':frozen['layout_scale'],
            'hz':frozen['physics_hz'], 'windows':list(WINDOWS), 'start_cap':MAX_STARTS}


def launch(godot, runner, spec, kind, inputs, *, output=OUTPUT, start_cap=MAX_STARTS):
    launches = sorted(output.glob('attempts/*/launch.json'))
    require(len(launches) < start_cap, 'Godot startup cap reached')
    number = len(launches)+1
    folder = output/'attempts'/f'{number:02d}'
    folder.mkdir(parents=True, exist_ok=False)
    request = folder/'request.json'
    mechanism = kind.startswith('mechanism:')
    result = folder/('observation.json' if mechanism else 'result.json')
    publish(request, spec | {'output':str(result)})
    if mechanism:
        publish(folder/'attempt.json', {'case':spec['case'], 'request_sha256':file_hash(request)})
    source_files = {}
    for item in inputs:
        filename = Path(item).name
        copy = folder/'scripts'/filename
        copy.parent.mkdir(exist_ok=True)
        copy.write_bytes((ROOT/item).read_bytes())
        source_files[filename] = file_hash(copy)
    publish(folder/'launch.json', {'number':number, 'kind':kind, 'request_sha256':file_hash(request),
                                  'scripts':source_files, 'godot_sha256':file_hash(godot)})
    env = dict(os.environ, APPDATA=str(folder/'appdata'), XDG_DATA_HOME=str(folder/'appdata'),
               RATKING_PATH_STABILITY=str(request), RATKING_NAV_ACCEPT=str(request))
    cmd = [str(godot), '--headless', '--fixed-fps', '60', '--script', 'res://'+runner]
    frames = matrix.MAX_FRAMES if mechanism else spec['last_step']+360 if spec['mode'] == 'fixed' else 12000
    cmd.extend(('--quit-after', str(frames)))
    print(f'Godot {number}/{start_cap} {kind}', flush=True)
    with (folder/'godot.log').open('w', encoding='utf8') as log:
        try:
            code = subprocess.run(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=180).returncode
            receipt = {'returncode':code}
        except (OSError, subprocess.TimeoutExpired) as exc:
            receipt = {'returncode':None,'error':type(exc).__name__}
    publish(folder/'exit.json', receipt)
    log = (folder/'godot.log').read_text(encoding='utf8', errors='replace')
    require(receipt['returncode'] == 0 and result.is_file() and 'SCRIPT ERROR:' not in log
            and 'Parse Error:' not in log, f'{kind} failed; see attempt {number:02d}')
    return result


def replay_spec(plan):
    return {'mode':'fixed', 'replay':str(previous.OUTPUT/'attempts/29/episode.json'), 'windows':plan['windows'],
            'package':str(SOURCE_RUN/plan['package']), 'last_step':plan['windows'][-1]['last'],
            'implementation':'godot-boss-navigation/3', 'cache_key':digest(plan)}


def latest(kind, *, optional=False):
    for path in reversed(sorted(OUTPUT.glob('attempts/*/launch.json'))):
        if read(path)['kind'] != kind:
            continue
        result = path.parent/('observation.json' if kind.startswith('mechanism:') else 'result.json')
        if read(path.parent/'exit.json')['returncode'] == 0 and result.is_file():
            return result
    require(optional, f'missing accepted observation: {kind}')
    return None


def check_launches(plan):
    rows = []
    for path in sorted(OUTPUT.glob('attempts/*/launch.json')):
        folder = path.parent
        receipt = read(path)
        request = folder/'request.json'
        require(receipt['number'] == len(rows)+1 and receipt['godot_sha256'] == plan['godot_sha256']
                and receipt['request_sha256'] == file_hash(request)
                and all(file_hash(folder/'scripts'/name) == h for name,h in receipt['scripts'].items()),
                'Godot launch ledger or script snapshot changed')
        result = Path(read(request)['output'])
        require(result.parent == folder, 'result is outside its launch directory')
        log = folder/'godot.log'
        source = log.read_text(encoding='utf8', errors='replace')
        rc = read(folder/'exit.json')['returncode']
        status = 'completed' if result.exists() and rc == 0 else 'startup_error' if 'Parse Error:' in source else 'failed'
        rows.append(receipt | {'status':status,'godot_log_sha256':file_hash(log),'returncode':rc,
                               'result_sha256':file_hash(result) if result.exists() else None})
    require(len(rows) <= MAX_STARTS, 'Godot launch cap exceeded')
    return {'start_cap':MAX_STARTS, 'start_count':len(rows),'launches':rows,
            'depthmap_calls':0,'evolution_requests':0,'training_requests':0}


def path_switches(rows, query):
    # The incident separates into <5 m and >20 m branches. 8 m is a
    # descriptive jump counter only, not a new physical acceptance threshold.
    lengths = [row[query]['length_m'] for row in rows]
    return {'min_m':min(lengths), 'max_m':max(lengths), 'jumps':sum(abs(a-b)>8 for a,b in zip(lengths,lengths[1:]))}


def same_input(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_input(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_input(x,y) for x,y in zip(a,b))
    if type(a) in (float,int) and type(b) in (float,int):
        # Windows Godot's JSON decimal parser can round a serialized double by
        # one ULP. The simulated Nav3 frames are separately compared exactly.
        return isclose(a,b,rel_tol=1e-14,abs_tol=1e-15)
    return type(a) == type(b) and a == b


def window_summary(result, window, archived=None):
    import numpy as np

    first, last = (window[k] for k in ('first','last'))
    rows = [row for row in result['windows'] if row['window'] == first]
    require([row['step'] for row in rows] == list(range(first,last+1)), 'window frame coverage differs')
    gaps = {'from':Counter(str(row['from']['triangles']) for row in rows),
            'to':{branch:Counter(str(row['to']['triangles']) for row in rows
                                 if (row['native']['length_m'] > 10) == (branch == 'long'))
                  for branch in ('short','long')}}
    positions = np.array([result['events'][0]['data']['boss'], *[row['b'] for row in result['frames']]])
    player = np.array([result['events'][0]['data']['player'], *[row['p'] for row in result['frames']]])
    flags = metrics.tracking_flags(positions,player,result)
    motion = {k:[span for span in spans if span[0] < last and span[1] > first-1] for k,spans in flags.items()}
    return {'frames':window, 'seconds':[(first-1)/60,last/60], 'query':{q:path_switches(rows,q)
            for q in ('native','used','fixed_start','fixed_target','fixed_endpoints')},
            'triangles':gaps, 'boss_links_held':all(row['door_state_held'] for row in rows),
            'iterations_held':all(row['navigation_iteration_held'] for row in rows),
            'travel_m':sum(row['movement']['motion_m'] for row in rows),
            'net_m':dist(positions[first-1],positions[last]),
            'collision_frames':sum(bool(row['movement']['collisions']) for row in rows),
            'choices':Counter(row['repair']['choice'] for row in rows if 'repair' in row),
            'physical_flags':motion,
            'archived_prefix_equal':result['frames'][:first-2] == archived['frames'][:first-2] if archived else None}


def collect_diagnosis(plan):
    path = latest('nav3_fixed_input')
    archive = read(previous.OUTPUT/'attempts/29/episode.json')
    result = read(path)
    end = WINDOWS[-1]['last']
    require(result['frames'] == archive['frames'][:end] and same_input(result['inputs'],archive['inputs'][:end])
            and result['events'] == [row for row in archive['events'] if row['step'] <= end],
            'fixed input replay does not match archived positions, telemetry or events')
    windows = [window_summary(result, w) for w in plan['windows']]
    require(all(row['boss_links_held'] and row['iterations_held'] and
                row['query']['native']['jumps'] == row['query']['fixed_start']['jumps'] > 0 and
                row['query']['fixed_target']['jumps'] == row['query']['fixed_endpoints']['jumps'] == 0
                for row in windows), 'projection diagnosis not supported by replay controls')
    summary = {'schema':'phase68-path-diagnosis/1', 'case':CASE,'matched_archive_frames':end,
               'windows':windows,'raw_sha256':file_hash(path),'attempt':int(path.parent.name)}
    publish(OUTPUT/'diagnosis.json', summary)
    return summary


def candidate_protocol(plan):
    scripts = {f:file_hash(ROOT/f) for f in (POLICY, RUNNER, PROBE, MECHANISM_LEVEL, MECHANISM_RUNNER)}
    key = digest({'engine':plan['godot_sha256'],'implementation':IMPLEMENTATION,
                  'projection':scripts[POLICY],'nav3_protocol':plan['prior_protocol_sha256']})
    return {'schema':'phase68-nav4-evaluation/candidate-1', 'status':'mechanism_candidate',
            'backend':'combat-batch/godot-nav4','implementation':IMPLEMENTATION,
            'cache_namespace_sha256':key,'scripts_sha256':scripts,'source':plan,
            'formal_scoring_admitted':False,'depthmap_statically_reusable':True,
            'old_battles_reusable_without_equivalence_check':False}


def candidate_spec(plan, protocol, case_name):
    return replay_spec(plan) | {'policy_script':'res://'+POLICY, 'implementation':IMPLEMENTATION,
        'cache_key':digest({'namespace':protocol['cache_namespace_sha256'], 'case':case_name, 'registration':plan})}


def check_candidate_sources(path, scripts):
    receipt = read(path.parent/'launch.json')
    require(receipt['scripts'] == {Path(script).name:file_hash(ROOT/script) for script in scripts},
            'archived run did not use the current registered candidate sources')


def collect_windows(plan):
    packet = read(SOURCE_RUN/plan['package'])
    archive = read(previous.OUTPUT/'attempts/29/episode.json')
    summary = []
    for i, window in enumerate(plan['windows'], 1):
        raw_path = latest(f'window{i}')
        check_candidate_sources(raw_path, (RUNNER,PROBE,POLICY))
        result = read(raw_path)
        row = window_summary(result, window, archive)
        require(row['archived_prefix_equal'] and same_input(result['inputs'],archive['inputs'][:window['last']]),
                f'window{i} did not replay the fixed prefix and inputs')
        proof = metrics.evidence(result,packet,(raw_path.parent/'godot.log').read_text(encoding='utf8'))[0]
        # The second probe deliberately keeps the Nav3 prefix, including its
        # first incident. Evaluate motion only where the candidate was active.
        proof['oscillation_s'] = sum((b-a)/plan['hz'] for a,b in row['physical_flags']['oscillations'])
        proof['new_route_telemetry']['stalled_with_reachable_route_ticks'] = sum(
            1 for a,b in row['physical_flags']['stalls'] for frame in result['navigation'][a:b]
            if frame['route']['end_gap_m'] is not None and
            frame['route']['end_gap_m'] <= result['combat']['boss']['grab_range_m'])
        mechanics = metrics.check_mechanism(proof,plan['hz'])
        row.update(attempt=int(raw_path.parent.name), raw_sha256=file_hash(raw_path), mechanism_issues=mechanics,
                   passed=not mechanics and not any(row['physical_flags'].values()))
        summary.append(row)
    publish(OUTPUT/'window_check.json', {'windows':summary,'passed':all(row['passed'] for row in summary)})
    return summary


def run_matrix(plan, godot=None):
    manifest = nav3_matrix.register() | {'navigation_implementation':IMPLEMENTATION}
    config = read(SOURCE_RUN/'config_snapshot.json')
    results = []
    for case in manifest['cases']:
        kind = 'mechanism:'+case['case']
        raw = latest(kind, optional=godot is not None)
        if raw is None:
            spec = case | {'schema':matrix.SCHEMA,'combat':config['combat'],'layout_scale':plan['layout_scale'],
                           'package':str(SOURCE_RUN/case['package']),'boss_merge_factor':.01,'waypoint_mode':'candidate'}
            raw = launch(godot, MECHANISM_RUNNER, spec, kind, (MECHANISM_RUNNER,MECHANISM_LEVEL,POLICY))
        check_candidate_sources(raw, (MECHANISM_RUNNER,MECHANISM_LEVEL,POLICY))
        result = matrix.verify_case(manifest, case, raw.parent)
        results.append(result | {'attempt':int(raw.parent.name)})
    publish(OUTPUT/'mechanism_check.json', {'cases':results,'passed':all(r['passed'] for r in results)})
    return results


def full_check(plan, protocol, godot=None):
    kind = 'nav4_full_battle'
    raw = latest(kind, optional=godot is not None)
    spec = candidate_spec(plan, protocol, CASE) | {'mode':'auto'}
    if raw is None:
        raw = launch(godot, RUNNER, spec, kind, (RUNNER,PROBE,POLICY))
    check_candidate_sources(raw, (RUNNER,PROBE,POLICY))
    result = read(raw)
    archive = read(previous.OUTPUT/'attempts/29/episode.json')
    packet = read(SOURCE_RUN/plan['package'])
    require(result['schema'] == protocol['backend'] and result['navigation_implementation'] == IMPLEMENTATION
            and result['cache_key'] == spec['cache_key'] and all(result[k] == archive[k] for k in (
                'case','case_id','combat','physics_hz','layout_scale','ability','controls_version','telemetry',
                'layout_hash','package_hash')) and result['events'][0] == archive['events'][0],
            'full battle input/implementation differs from the registered pair')
    require(len(result['frames']) == len(result['inputs']) == len(result['navigation']) and isclose(
        result['boss_merge_factor'],.01,abs_tol=1e-6) and isclose(result['player_merge_factor'],.1,abs_tol=1e-6)
        and result['result'] in ('victory','death','timeout') and result['events'][-1]['kind'] == result['result']
        and result['events'][-1]['step'] == len(result['frames']), 'incomplete candidate battle')
    audit_resources(result,result['combat'],packet)
    log = (raw.parent/'godot.log').read_text(encoding='utf8')
    proof = metrics.evidence(result,packet,log)[0]
    issues = metrics.check_mechanism(proof,plan['hz'])
    report = {'case':CASE, 'passed':not issues,'issues':issues,'attempt':int(raw.parent.name), 'result':proof,
              'archive_sha256':plan['archive_sha256'],'nav4_sha256':file_hash(raw),'new_cache_key':spec['cache_key']}
    publish(OUTPUT/'full_check.json', report)
    return report


def run(stage, godot):
    with writer_lock(OUTPUT):
        plan = registration()
        publish(OUTPUT/'registration.json', plan)
        if stage not in ('verify','reuse'):
            require(godot.is_file() and file_hash(godot) == plan['godot_sha256'], 'wrong Godot executable')
        spec = replay_spec(plan)
        if stage == 'diagnose':
            path = latest('nav3_fixed_input', optional=True)
            if path is None:
                path = launch(godot, RUNNER, spec, 'nav3_fixed_input', (RUNNER, PROBE))
            print(path, flush=True)
            collect_diagnosis(plan)
        if stage in ('window1','window2'):
            window = plan['windows'][int(stage[-1])-1]
            candidate = spec | {'windows':[window], 'enable_at':window['first']-1, 'last_step':window['last'],
                                'policy_script':'res://'+POLICY,'implementation':IMPLEMENTATION}
            candidate['cache_key'] = digest({'registration':plan,'case':stage,'policy_sha256':file_hash(ROOT/POLICY)})
            path = latest(stage, optional=True)
            if path is None:
                path = launch(godot, RUNNER, candidate, stage, (RUNNER, PROBE, POLICY))
            print(path, flush=True)
        if stage in ('matrix','full','verify'):
            diagnosis = collect_diagnosis(plan)
            windows = collect_windows(plan)
            require(all(row['passed'] for row in windows), 'candidate did not pass both fixed-input windows')
            protocol = candidate_protocol(plan)
            publish(OUTPUT/'candidate_protocol.json', protocol)
            if stage == 'matrix':
                run_matrix(plan,godot)
            if stage in ('full','verify'):
                checks = run_matrix(plan)
                require(all(row['passed'] for row in checks), 'candidate did not pass the unchanged mechanism matrix')
                battle = full_check(plan,protocol,godot if stage == 'full' else None)
                print(f"{diagnosis['matched_archive_frames']} matched frames; {len(windows)} windows; {len(checks)} mechanism cases; "
                      f"full battle passed={battle['passed']} ({battle['issues']})", flush=True)
                publish(OUTPUT/'launch_ledger.json', check_launches(plan))
        if stage == 'reuse':
            from .path_reuse import inspect_reuse

            receipt = inspect_reuse()
            print(f"{receipt['guard_never_active']}/{receipt['total_nav3_battles']} battles have an inactive repair guard",
                  flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('diagnose','window1','window2','matrix','full','verify','reuse'))
    parser.add_argument('--godot', type=Path, default=Path(read(ROOT/'configs'/'phase6_edits_v1.json')['godot']))
    args = parser.parse_args()
    run(args.stage, args.godot)


if __name__ == '__main__':
    main()
