"""Masked randomized operator selection with fixed-front measured rewards."""

from collections import Counter
from math import sqrt
from random import Random

import networkx as nx
import numpy as np
from pymoo.indicators.hv import HV

from full_pcg.shell_pilot import eligible, pareto
from ..dataset import layout_features
from ..evidence import AXES


EPS = 1e-12
DIMENSION = 15


def front(rows):
    by_id = {row['id']: row for row in rows}
    return [by_id[key] for key in pareto(by_id.values())]


def volume(rows):
    points = [[row['scores'][axis] for axis in AXES] for row in rows if eligible(row)]
    return float(HV(ref_point=np.ones(4))(1 - np.array(points) / 100)) if points else 0.0


def reward(anchors, child):
    if not eligible(child):
        return 0.0
    return max(0., volume([*anchors, child]) - volume(anchors))


def context(parent, layout, offer, geometry=None):
    geo = layout_features(layout) if geometry is None else geometry
    _, a, b = offer['action']
    areas = {r['id']: r['area'] for r in layout['rooms']}
    portals = [p for p in layout['portals'] if {p['a'], p['b']} == {a, b}]
    genome = parent['genome']
    return [1., geo['f_room_count'] / 12, geo['f_cycle_count'] / 5, geo['f_hall_aspect'] / 5,
            geo['f_initial_boss_reach_ratio'], geo['f_player_supply_nearest_m'] / 10,
            *[(parent['scores'][axis] - 50) / 50 for axis in AXES],
            areas[a] / 25, areas.get(b, 0.) / 25, sum(p['width'] for p in portals) / 4,
            (len(genome['opening_shifts']) + len(genome['closed_pairs'])) / 5,
            float(a.startswith('east') or a.startswith('right'))]


class OperatorModel:
    def __init__(self, arms, settings):
        self.settings = settings
        self.gram = {arm: settings['ridge'] * np.eye(DIMENSION) for arm in arms}
        self.vector = {arm: np.zeros(DIMENSION) for arm in arms}
        self.count = Counter()
        self.total = Counter()

    def record(self, arm, feature, observed):
        x = np.asarray(feature)
        self.gram[arm] += np.outer(x, x)
        self.vector[arm] += x * observed / self.settings['reward_scale']
        self.count[arm] += 1
        self.total[arm] += observed

    def estimate(self, arm, feature):
        x = np.asarray(feature)
        direction = np.linalg.solve(self.gram[arm], x)
        scale = self.settings['reward_scale']
        return {'mean': float(direction @ self.vector[arm]) * scale,
                'bonus': self.settings['ucb'] * sqrt(max(0., float(direction @ x))) * scale}

    def mean(self, arm):
        # Two zero-reward pseudo-counts limit very small historical samples.
        return self.total[arm] / (2 + self.count[arm])


def choose(method, features, arms, model, prior, config, round_id, parent_id):
    options = sorted(features)
    if not options:
        return {'arm': None, 'probabilities': dict.fromkeys(arms, 0.), 'mode': 'no_legal_offer'}
    rng = Random(f"{config['seed']}:{round_id}:{parent_id}:decision")
    draw, explorer = rng.random(), rng.choice(options)
    if method == 'random':
        predictions, greedy = {}, None
    elif method == 'action_mean':
        predictions = {arm: {'mean': prior.mean(arm), 'bonus': 0.} for arm in options}
        greedy = min(options, key=lambda arm: (-predictions[arm]['mean'], arm))
    else:
        predictions = {arm: model.estimate(arm, features[arm]) for arm in options}
        greedy = min(options, key=lambda arm: (-(predictions[arm]['mean'] + predictions[arm]['bonus']), arm))
    epsilon = 1. if method == 'random' else config['exploration']
    probability = {arm: (epsilon / len(options) + (1 - epsilon if arm == greedy else 0.))
                   if arm in options else 0. for arm in arms}
    selected = explorer if draw < epsilon else greedy
    return {'arm': selected, 'probability': probability[selected], 'probabilities': probability,
            'mode': 'forced' if len(options) == 1 else 'explore' if draw < epsilon else 'exploit',
            'exploration_draw': draw, 'random_offer': explorer, 'estimates': predictions}


def novelty_count(graphs):
    distinct = []
    for graph in graphs:
        if not any(nx.is_isomorphic(graph, prior) for prior in distinct):
            distinct.append(graph)
    return len(distinct)
