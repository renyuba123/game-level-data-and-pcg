"""Offline audit of the archived probes and the isolated Boss navigation candidate."""

from collections import Counter, defaultdict
from hashlib import sha256
from math import dist, isclose

import numpy as np
from shapely.geometry import Point, Polygon

from combat_pcg.contracts import hash_field, require
from combat_pcg.godot_batch import BACKEND, file_hash
from full_pcg.common import ROOT, digest, read
from ...bandit.trial import publish
from .fixed_input_metrics import portal_crossings
from .navigation_probe import HZ, MAX_FRAMES, OUTPUT, PROBE_LEVEL, RUNNER, SCHEMA, SOURCE_RUN


IMPLEMENTATION = 'godot-boss-navigation/2'
CANDIDATE = 'full_pcg/godot/navigation_v2/combat_navigation_level.gd'
OLD_FACTOR, BOSS_FACTOR = .1, .01
CELL_SIZE = .01  # Effective minimum read back from the archived Godot binary.


def candidate_identity(recipe, scoring_hash, source_hash):
    require(recipe['backend'] == BACKEND, 'expected a frozen historical recipe')
    hash_field(scoring_hash, 'scoring_hash')
    hash_field(source_hash, 'navigation_source_sha256')
    key_data = {'backend': 'combat-batch/godot-nav2', 'navigation_implementation': IMPLEMENTATION,
                'boss_merge_factor': BOSS_FACTOR, 'source_sha256': source_hash,
                'input_battle_recipe_hash': digest(recipe), 'scoring_hash': scoring_hash}
    return key_data | {'cache_key': digest(key_data), 'admitted_for_evaluation': False,
                       'admitted_for_training': False}


def region_edges(triangles, layout_scale, merge_factor=None):
    vertices = np.asarray(triangles) * layout_scale
    if merge_factor is not None:
        raster_size = np.float32(CELL_SIZE) * np.float32(merge_factor)
        vertices = np.floor(vertices.astype(np.float32) / raster_size).astype(np.int64)
    pairs = defaultdict(list)
    for index, directions in enumerate(vertices.tolist()):
        for start, end in zip(directions, directions[1:] + directions[:1], strict=True):
            key = tuple(sorted((tuple(start), tuple(end))))
            pairs[key].append(index)
    retained = {tuple(sorted(owners[:2])) for owners in pairs.values() if len(owners) >= 2}
    discarded = sum(max(0, len(owners) - 2) for owners in pairs.values())
    return retained, discarded


def reaches(probe):
    return bool(probe['path']) and dist(probe['path'][-1], probe['projected_to']) < .001


def summarize_case(case, package, plan):
    folder = OUTPUT / 'raw' / case['case']
    request, record, log = (folder / name for name in ('request.json', 'observation.json', 'godot.log'))
    require(read(folder/'attempt.json')['request_sha256'] == file_hash(request), 'probe request receipt differs')
    inputs = read(request)
    require(all(inputs[key] == case[key] for key in ('portal', 'case', 'package_hash', 'boss_xz', 'player_xz',
                                                    'query_shift_xz', 'layout_scale')), 'probe inputs differ')
    require(inputs['combat'] == read(SOURCE_RUN/'config_snapshot.json')['combat'], 'probe combat settings differ')
    result = read(record)
    require(result['schema'] == SCHEMA and result['case'] == case['case'] and result['portal'] == case['portal']
            and result['package_hash'] == case['package_hash'] and result['physics_hz'] == HZ
            and result['combat_ticks'] + 2 <= plan['max_physics_frames'], 'probe provenance or frame budget differs')
    beginning, command, settled = (result['checks'][name] for name in ('closed', 'open_command', 'after_1'))
    require(not beginning['opened'] and command['opened'] and settled['opened'] and beginning['anchor_sweep']['blocked']
            and not command['anchor_sweep']['blocked'] and not settled['anchor_sweep']['blocked']
            and all(settled['shape_disabled'].values()), 'gate collision observations disagree')
    closed_hit = beginning['anchor_sweep']['collision']['bodies']
    require(any(hit['body'] == case['portal']+'_boss' and hit['layer'] == 4 for hit in closed_hit),
            'closed gate did not block the Boss capsule')
    before, immediate, after = (row['roles']['boss'] for row in (beginning, command, settled))
    require(all(isclose(row['cell_size'], CELL_SIZE, abs_tol=1e-8) and
                isclose(row['merge_factor'], OLD_FACTOR, abs_tol=1e-8) for row in (before, immediate, after))
            and not before['server_enabled'] and immediate['node_enabled'] and not immediate['server_enabled']
            and after['server_enabled'] and after['link_iteration'] > immediate['link_iteration']
            and after['map_iteration'] > immediate['map_iteration'], 'unexpected gate synchronization')
    require(all(settled[name]['uses_gate_link'] and reaches(settled[name])
                for name in ('anchors_forward', 'anchors_reverse')), 'gate anchors do not connect')
    frames = result['trace']
    require([r['tick'] for r in frames] == list(range(result['open_tick']+1, result['combat_ticks']+1)),
            'probe movement frames are incomplete')
    track = np.array([frames[0]['before'], *[frame['after'] for frame in frames]])
    crossings = [item | {'t': item['t']+result['open_tick']/HZ} for item in
                 portal_crossings(package['layout'], track, case['layout_scale'], HZ) if item['portal'] == case['portal']]
    contact_counts = Counter(body['body'] for frame in frames for collision in frame['chase']['contacts']
                             for body in collision['bodies'])
    checkpoint_keys = ('actual', 'shifted', 'anchors_forward', 'anchors_reverse')
    checkpoints = {label: {key: phase[key] for key in ('tick', 'opened', 'roles', 'shape_disabled', 'anchor_sweep',
                                                        'actual_sweep', *checkpoint_keys)}
                   for label, phase in result['checks'].items() if label in ('closed', 'open_command', 'after_1', 'final')}
    return {'case': case['case'], 'portal': case['portal'], 'engine': result['engine'], 'package_hash': case['package_hash'],
            'source_frame_zero_based': case['source_frame_zero_based'], 'boss_xz': case['boss_xz'],
            'player_xz': case['player_xz'], 'boss_anchor_fixture': case['boss_anchor_fixture'],
            'raw_sha256': {item.name: file_hash(item) for item in (request, record, log)},
            'physics_hz': HZ, 'combat_ticks': result['combat_ticks'], 'open_tick': result['open_tick'],
            'checkpoints': checkpoints, 'navigation_warnings': log.read_text(encoding='utf8').count(
                'Navigation region synchronization had'), 'crossings': crossings, 'chase_ticks': len(frames),
            'motion_m': sum(dist(frame['before'], frame['after']) for frame in frames),
            'first_chase': frames[0], 'last_chase': frames[-1], 'contact_counts': contact_counts,
            'zero_waypoint_ticks': sum(frame['chase']['selected_waypoint'] == frame['before'] for frame in frames)}


def probe_evidence(plan):
    attempts = len(list(OUTPUT.glob('raw/*/attempt.json')))
    require(plan['schema'] == SCHEMA and plan['godot_budget'] == 2 and plan['max_physics_frames'] == MAX_FRAMES,
            'unexpected probe registration')
    require(attempts == len(plan['cases']) == plan['godot_budget'], 'probe budget records are incomplete')
    require(all(file_hash(ROOT/path) == value for path, value in plan['engine_implementation'].items()),
            'historical source changed')
    # After execution the scripts moved out of the legacy evaluator's file glob.
    # Reconstruct the recorded runner bytes by reversing the single preload path change.
    old_runner, old_level = (f'full_pcg/godot/{path.rsplit("/", 1)[-1]}' for path in (RUNNER, PROBE_LEVEL))
    original_runner = (ROOT/RUNNER).read_bytes().replace(PROBE_LEVEL.encode(), old_level.encode())
    require(sha256(original_runner).hexdigest() == plan['probe_implementation'][old_runner]
            and file_hash(ROOT/PROBE_LEVEL) == plan['probe_implementation'][old_level], 'probe source differs')
    cases = []
    packages = []
    for case in plan['cases']:
        require(all(file_hash(SOURCE_RUN/case[key]) == case[f'{key}_sha256'] for key in ('package', 'episode')),
                'probe frozen inputs changed')
        package = read(SOURCE_RUN/case['package'])
        packages.append(package)
        cases.append(summarize_case(case, package, plan))
    affected, control = cases
    settled = affected['checkpoints']['after_1']
    triangles = [Polygon(np.array(t)*plan['cases'][0]['layout_scale']) for t in packages[0]['navigation']['boss']]
    nearest = {key: min(range(len(triangles)), key=lambda i: triangles[i].distance(Point(settled[key]['projected_from'])))
               for key in ('actual', 'shifted')}
    require(nearest == {'actual': 107, 'shifted': 112}
            and not reaches(settled['actual']) and not settled['actual']['uses_gate_link']
            and reaches(settled['shifted']) and settled['shifted']['uses_gate_link']
            and affected['motion_m'] == 0 and affected['zero_waypoint_ticks'] == affected['chase_ticks']
            and set(affected['contact_counts']) <= {'Floor'} and not affected['crossings']
            and len(control['crossings']) == 1 and affected['navigation_warnings'] == 1
            and control['navigation_warnings'] == 0, 'causal gate failed: keep historical navigation')
    return {'schema': 'phase68-navigation-probe-evidence/1', 'case_count': len(cases), 'cases': cases,
            'nearest_package_triangle_to_engine_projection': nearest,
            'cause_confirmed': True, 'godot_attempts': attempts,
            'depthmap_calls': 0, 'evaluation_requests': 0}


def offline_diff(plan):
    candidate_sha256 = file_hash(ROOT/CANDIDATE)
    require(f'const NAVIGATION_IMPLEMENTATION := "{IMPLEMENTATION}"' in (ROOT/CANDIDATE).read_text(encoding='utf8')
            and f'const BOSS_MERGE_FACTOR := {BOSS_FACTOR}' in (ROOT/CANDIDATE).read_text(encoding='utf8'),
            'candidate is not the audited implementation')
    layout_scale = read(SOURCE_RUN/'config_snapshot.json')['layout_scale']
    require(layout_scale == 1.5, 'archived navigation scale differs')
    rows = []
    for node in read(SOURCE_RUN/'edit_tree.json')['nodes']:
        seed, key = node['seed'], node['layout_hash']
        package_path = SOURCE_RUN/'packages'/key/f'{seed}.json'
        package = read(package_path)
        roles = {}
        for role, triangles in package['navigation'].items():
            exact, _ = region_edges(triangles, layout_scale)
            old, old_excess = region_edges(triangles, layout_scale, OLD_FACTOR)
            new, new_excess = region_edges(triangles, layout_scale, BOSS_FACTOR if role == 'boss' else OLD_FACTOR)
            roles[role] = {'triangle_count': len(triangles), 'old_discarded_edges': old_excess,
                           'new_discarded_edges': new_excess, 'adjacency_matches_exact': new == exact,
                           'added_pairs': sorted(new-old), 'removed_pairs': sorted(old-new)}
            require(new == exact and new_excess == 0 and (role == 'boss' or new == old),
                    f"adjacency regression on {node['id']}/{role}")
        manifest = read(SOURCE_RUN/'evaluation'/str(seed)/key/'episodes'/'manifest.json')
        recipe = manifest['recipe']
        require(file_hash(package_path) == recipe['package_file_sha256'] and recipe['godot_sha256'] == plan['godot_sha256'],
                'offline package differs from the archived evaluation')
        candidate = candidate_identity(recipe, plan['scoring_hash'], candidate_sha256)
        require(candidate['cache_key'] != digest(recipe) and candidate['backend'] != recipe['backend'],
                'navigation revisions share a recipe identity')
        rows.append({'node': node['id'], 'package_sha256': recipe['package_file_sha256'],
                     'old_battle_recipe_hash': digest(recipe), 'candidate_cache_key': candidate['cache_key'], 'roles': roles})
    root = next(row for row in rows if row['node'] == 'root-01')
    require((107, 112) in root['roles']['boss']['added_pairs'], 'root-01 adjacency is not restored offline')
    return {'schema': 'phase68-navigation-offline-diff/1', 'candidate_source_sha256': candidate_sha256,
            'navigation_implementation': IMPLEMENTATION, 'evaluation_admitted': False, 'training_admitted': False,
            'source': SOURCE_RUN.name, 'scoring_hash': plan['scoring_hash'], 'layout_scale': layout_scale,
            'old_merge_factor': OLD_FACTOR, 'candidate_boss_merge_factor': BOSS_FACTOR, 'effective_cell_size_m': CELL_SIZE,
            'packages': len(rows), 'boss_packages_changed': sum(bool(row['roles']['boss']['old_discarded_edges']) for row in rows),
            'rows': rows}


def main():
    plan = read(OUTPUT/'registration.json')
    evidence = probe_evidence(plan)
    delta = offline_diff(plan)
    publish(OUTPUT/'probe_evidence.json', evidence)
    publish(OUTPUT/'navigation_diff.json', delta)
    print(f"{evidence['godot_attempts']} archived probes verified; {delta['packages']} packages checked, "
          f"{delta['boss_packages_changed']} Boss meshes differ, zero additional Godot calls.")


if __name__ == '__main__':
    main()
