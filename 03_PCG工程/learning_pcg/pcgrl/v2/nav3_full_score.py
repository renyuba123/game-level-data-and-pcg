"""Apply the frozen scoring formula to six complete, isolated nav3 battle matrices."""

from collections import Counter
from pathlib import Path

from combat_pcg.battle_report import observation
from combat_pcg.contracts import SCHEMA, canonical_hash, require, validate_episode
from combat_pcg.godot_batch import file_hash
from combat_pcg.godot_measurements import phases_from_godot, world_route_packet
from combat_pcg.scoring import default_config, score
from full_pcg.common import ROOT, read
from ...bandit.trial import publish
from ...evidence import AXES, verify_evidence
from . import nav3_battle_metrics as metrics
from .nav3_generalization import NEW_NODES, NODES, OUTPUT, PROTOCOL, freeze_or_check
from .nav3_battle_pilot import SOURCE_RUN


def freeze_protocol(plan):
    require(read(OUTPUT/'generalization.json')['mechanism_pilot_passed'], 'mechanism gate not passed')
    config = read(SOURCE_RUN/'config_snapshot.json')
    registration = read(SOURCE_RUN/'registration.json')
    nodes = {node['id']: node for node in read(SOURCE_RUN/'edit_tree.json')['nodes']}
    scoring_paths = ('combat_pcg/godot_measurements.py', 'combat_pcg/godot_batch.py', 'combat_pcg/battle_report.py',
                     'combat_pcg/scoring.py', 'combat_pcg/tactical_routes.py', 'combat_pcg/contracts.py',
                     'evolution/metrics.py')
    scoring_files = {path:file_hash(ROOT/path) for path in scoring_paths}
    require(all(registration['implementation'].get(k) == v for k,v in scoring_files.items()),
            'one or more live scoring implementations differ from the historical formula')
    spatial, complete = {}, {}
    identity = None
    for node in NODES:
        previous = verify_evidence(SOURCE_RUN, nodes[node], registration, config, identity, full_episodes=True)
        identity = previous['identity']
        layout_hash = previous['layout']['layout_hash']
        path = SOURCE_RUN/'space'/layout_hash/'comparison.json'
        spatial[node] = {'path':path.relative_to(SOURCE_RUN).as_posix(), 'sha256':file_hash(path),
                         'layout_hash':layout_hash, 'historical_certificate_sha256':previous['certificate_sha256']}
        complete[node] = {'votes':previous['episode_count'], 'historical_status':nodes[node]['status']}
    require(len(spatial) == 6 and all(row['votes'] == 12 for row in complete.values()), 'expected six historical matrices')
    protocol = {'schema':PROTOCOL, 'backend':plan['backend'], 'navigation_implementation':plan['navigation_implementation'],
                'navigation_sha256':plan['implementation_sha256'], 'godot_sha256':plan['godot_sha256'],
                'registration_sha256':file_hash(OUTPUT/'registration.json'), 'gate_sha256':file_hash(OUTPUT/'generalization.json'),
                'combat_hash':plan['combat_hash'], 'scoring_hash':plan['scoring_hash'], 'scoring_files':scoring_files,
                'scoring_config_sha256':file_hash(ROOT/'combat_pcg/scoring_config.json'),
                'scorer_adapter_sha256':file_hash(Path(__file__)),
                'spatial_source':identity['space'], 'spatial_evidence':spatial, 'historical_protocol':complete,
                'episode_fields':{'telemetry':'godot-score/1','controls_version':'direction-aim/2','battles_per_layout':12,
                                  'cases':[p['case']['id'] for p in plan['pairs'] if p['node'] == NODES[0]],
                                  'layout_scale':plan['layout_scale'],'physics_hz':plan['physics_hz'],
                                  'minimum_winning_routes':default_config()['minimum_wins_for_diversity']},
                'display_weights':default_config()['display_weights'],
                'formal_selection_allowed':False, 'training_labels_generated':False}
    freeze_or_check(OUTPUT/'nav3_evaluation_protocol.json', protocol)
    return protocol


def calculate(packet, space_path, raw_episodes, recipe, protocol_key):
    """Mirror godot_report's observation adapter, with a distinct recipe identity."""
    layout = packet['layout']
    space = read(space_path)
    layout_hash = layout['layout_hash']
    require(space['layout_hash'] == layout_hash and space['source_dxf_sha256'] == layout['source_dxf_sha256'],
            'space/Layout mismatch')
    config = default_config()
    recipe_hash = canonical_hash({'protocol':protocol_key, 'recipe':recipe})
    episodes = []
    for raw in raw_episodes:
        split = next((e['t'] for e in raw['events'] if e['kind'] == 'split'), None)
        duration = raw['duration_s']
        first = split if split is not None else duration
        events = [dict(e, t=min(e['t'], duration)) for e in raw['events']]
        episodes.append(validate_episode(dict(schema_version=SCHEMA, layout_schema_version=5, episode_id=raw['case_id'],
            individual_id=layout_hash[:16], layout_hash=layout_hash, combat_config_hash=recipe_hash,
            policy=raw['case']['policy'], scenario_seed=raw['case']['seed'], outcome=raw['result'], duration_s=duration,
            phase2_reached=split is not None, phase_durations_s=dict(phase1=min(first, duration), phase2=max(0, duration-first)),
            events=events)))
    states = layout['validation']['states']
    reach = all(len(states[k]['rooms_reached']) == states[k]['total']
                for k in ('initial_player', 'all_open_player', 'all_open_boss'))
    route_packet = world_route_packet(packet, recipe['layout_scale'])
    measurements = dict(schema_version=SCHEMA, evidence_kind='simulation', layout_hash=layout_hash,
                        combat_config_hash=recipe_hash,
                        checks=dict(geometry='VALID' if packet['floor_faces'] else 'ERROR',
                                    topology='VALID' if reach else 'INVALID', combat_rules='UNCERTAIN'),
                        episodes=episodes, phases=phases_from_godot(raw_episodes, episodes, route_packet, recipe['combat']),
                        space={k:observation(space[k],2,[str(space_path)],'baseline_scale')
                               for k in ('global_distance','regional_distance')})
    result = score(measurements, config)
    require(result['status'] != 'ERROR', f'{layout_hash} scoring system error: {result["reasons"]}')
    subs = result['subscores']
    result['available_scores'] = {axis:sum(subs[key]*weight for key,weight in weights.items())
                                  if all(subs.get(key) is not None for key in weights) else None
                                  for axis,weights in config['weights'].items()}
    result.update(backend=recipe['backend'], nav3_protocol_sha256=protocol_key,
                  space_file_sha256=file_hash(space_path), formal_selection_allowed=False)
    return result


def score_view(report, episodes, minimum_wins):
    axes = report['available_scores']
    complete = all(axes[axis] is not None for axis in AXES)
    outcomes = Counter(episode['result'] for episode in episodes)
    wins = outcomes['victory']
    eligible = complete and wins >= minimum_wins
    return {'axes':axes,'complete_axes':complete, 'rank_eligible':eligible, 'wins':wins, 'outcomes':outcomes,
            'phase2':sum(e['phase'] == 2 for e in episodes), 'Q':report['display_Q'] if eligible else None,
            'score_status':report['status'], 'missing_measurements':report['missing_measurements'],
            'status_reasons':report['reasons']}


def q_ranks(rows, version, common_only=False):
    eligible = [row for row in rows if row[version]['Q'] is not None and (
        not common_only or all(row[v]['Q'] is not None for v in ('historical','nav3')))]
    # Equal Q shares the same competition rank.
    return {r['node']:1+sum(other[version]['Q'] > r[version]['Q'] for other in eligible) for r in eligible}


def score_maps(plan, protocol, attempts, raw):
    require(len(raw) == 72 and set(raw) == {p['id'] for p in plan['pairs']}, 'full score requires all 72 nav3 episodes')
    protocol_key = file_hash(OUTPUT/'nav3_evaluation_protocol.json')
    config = read(SOURCE_RUN/'config_snapshot.json')
    rows = []
    for node in NODES:
        pairs = [p for p in plan['pairs'] if p['node'] == node]
        source = protocol['spatial_evidence'][node]
        space_path = SOURCE_RUN/source['path']
        require(file_hash(space_path) == source['sha256'], 'frozen spatial evidence changed')
        packet = read(SOURCE_RUN/pairs[0]['package'])
        new, old, episode_rows = [], [], []
        for pair in pairs:
            path = raw[pair['id']]
            new.append(read(path))
            source_path = SOURCE_RUN/pair['historical']
            require(file_hash(source_path) == pair['historical_sha256'], 'historical episode changed')
            old.append(read(source_path))
            diagnostic = metrics.evidence(new[-1], packet, (path.parent/'godot.log').read_text(encoding='utf8'))[0]
            issues = metrics.check_mechanism(diagnostic, plan['physics_hz'])
            require(not issues, f'{pair["id"]} has mechanism findings: {issues}')
            episode_rows.append(dict(case=pair['case']['id'], historical_result=old[-1]['result'], nav3_result=new[-1]['result'],
                historical_phase=old[-1]['phase'], nav3_phase=new[-1]['phase'],
                historical_boss_hp=old[-1]['frames'][-1]['hp'], nav3_boss_hp=new[-1]['frames'][-1]['hp'],
                historical_duration_s=old[-1]['duration_s'], nav3_duration_s=new[-1]['duration_s'],
                historical_sha256=pair['historical_sha256'], nav3_sha256=file_hash(path),
                nav3_boss_passages=len(diagnostic['door_crossings']['boss']), nav3_stall_s=diagnostic['stall_s'],
                nav3_oscillation_s=diagnostic['oscillation_s'], nav3_positive_closure_m=diagnostic['boss_positive_closure_m'],
                nav3_boss_hits=diagnostic['boss_hits']))
        historical = read((SOURCE_RUN/pairs[0]['historical']).parent.parent/'score.json')
        recipe = {'backend':plan['backend'],'combat':config['combat'],'layout_scale':plan['layout_scale'],
                  'layout_hash':source['layout_hash'],'package_hash':packet['package_hash'],
                  'cases':{row['case']:row['nav3_sha256'] for row in episode_rows}}
        candidate = calculate(packet, space_path, new, recipe, protocol_key)
        candidate['episode_sha256'] = recipe['cases']
        require(candidate['available_scores']['S'] == historical['available_scores']['S'],
                f'{node} spatial score changed despite frozen input and scorer')
        publish(OUTPUT/'scoring'/node/'score.json', candidate)
        history, nav3 = (score_view(report, episodes, protocol['episode_fields']['minimum_winning_routes'])
                         for report,episodes in ((historical,old),(candidate,new)))
        rows.append({'node':node,'historical':history,'nav3':nav3, 'episodes':episode_rows,
                     'historical_aim_score_status':protocol['historical_protocol'][node]['historical_status'],
                     'score_sha256':file_hash(OUTPUT/'scoring'/node/'score.json'),
                     'deltas':{axis:nav3['axes'][axis]-history['axes'][axis] if nav3['axes'][axis] is not None
                               and history['axes'][axis] is not None else None for axis in AXES}})
    return {'schema':'phase68-nav3-score-comparison/1', 'protocol_sha256':protocol_key,'new_battles':len(raw)-9,
            'reused_nav3_battles':9,'historical_battles':72,'depthmap_calls':0, 'godot_launches':len(attempts),
            'evolution_requests':0, 'training_requests':0, 'formal_selection_allowed':False, 'maps':rows,
            'generalization_nodes':list(NEW_NODES),
            'complete_axes':{v:sum(row[v]['complete_axes'] for row in rows) for v in ('historical','nav3')},
            'q_ranks':{v:q_ranks(rows,v) for v in ('historical','nav3')},
            'q_ranks_common':{v:q_ranks(rows,v,True) for v in ('historical','nav3')}}
