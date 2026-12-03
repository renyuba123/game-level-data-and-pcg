"""Conservative proof that a prior battle cannot use the alternate Nav4 goal."""

import numpy as np
from shapely import Polygon, distance, points, union_all

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from full_pcg.common import read
from ...bandit.trial import publish
from . import nav3_battle_pilot as pilot
from . import nav3_generalization as previous
from .path_stability import OUTPUT, POLICY, ROOT


ON_MESH = .01
PROJECTION_JUMP = .45
GEOMETRY_MARGIN = .001


def possible_activation(clearance, step):
    """Triangle inequality bounds the jump between two nearest mesh points."""
    clearance, step = np.asarray(clearance), np.asarray(step)
    require(len(clearance) == len(step)+1, 'player target series has missing frames')
    return ((clearance[1:] > ON_MESH-GEOMETRY_MARGIN) &
            (clearance[:-1]+step+clearance[1:] > PROJECTION_JUMP-GEOMETRY_MARGIN))


def inspect_reuse():
    plan = read(previous.OUTPUT/'registration.json')
    old_plan = read(pilot.OUTPUT/'registration.json')
    _, before = pilot.ledger(old_plan)
    _, later = pilot.ledger(plan, previous.OUTPUT)
    require(len(before) == 9 and len(later) == 29 and not (before.keys() & later.keys()), 'unexpected frozen nav3 set')
    archived = before | later
    protocol = read(OUTPUT/'candidate_protocol.json')
    policy_hash = file_hash(ROOT/POLICY)
    require(protocol['scripts_sha256'][POLICY] == policy_hash, 'reuse bound belongs to a different policy')
    policy = (ROOT/POLICY).read_text(encoding='utf8')
    require('const ON_MESH_M := 0.01\n' in policy and 'const PROJECTION_JUMP_M := 0.45\n' in policy,
            'reuse bound constants differ from Nav4')
    geometry = {}
    rows = []
    for pair in plan['pairs']:
        case = pair['id']
        path = archived.get(case)
        if path is None:
            continue
        packet_path = pilot.SOURCE_RUN/pair['package']
        raw = read(path)
        candidate_policy_observed = all(
            r.get('route', {}).get('target') == frame['p'] and len(frame['p']) == 2
            for r,frame in zip(raw['navigation'],raw['frames'],strict=True))
        positions = np.asarray([frame['p'] for frame in raw['frames']])
        if packet_path not in geometry:
            packet = read(packet_path)
            triangles = np.asarray(packet['navigation']['boss'])*raw['layout_scale']
            geometry[packet_path] = union_all([Polygon(v) for v in triangles])
        clearance = distance(points(positions), geometry[packet_path])
        require(np.isfinite(clearance).all(), 'nonfinite mesh-to-player distance')
        ambiguity = possible_activation(clearance,np.linalg.norm(np.diff(positions,axis=0),axis=1))
        exposed = int(ambiguity.sum())
        untouched = candidate_policy_observed and not exposed
        rows.append({'case':case,'nav3_episode_sha256':file_hash(path),'package_hash':raw['package_hash'],
                     'condition':'never_active_by_geometric_bound' if untouched else 'equivalence_unproven',
                     'target_matches_sample_every_frame':candidate_policy_observed,'possible_frames':exposed,
                     'first_possible_steps':(np.flatnonzero(ambiguity)[:6]+2).tolist()})
    proven = sum(row['condition'] == 'never_active_by_geometric_bound' for row in rows)
    receipt = {'schema':'phase68-nav4-reuse-assessment/1','candidate_protocol_sha256':file_hash(OUTPUT/'candidate_protocol.json'),
               'policy_sha256':policy_hash,'method':'nearest-mesh triangle inequality on certified frame targets',
               'clearance_tolerance_m':GEOMETRY_MARGIN,'total_nav3_battles':len(rows),'guard_never_active':proven,
               'transferred_as_formal_score':0,'cases':rows}
    publish(OUTPUT/'reuse_assessment.json',receipt)
    return receipt
