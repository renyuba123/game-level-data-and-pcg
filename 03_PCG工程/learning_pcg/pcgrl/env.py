"""Masked Gymnasium wrapper around the current shell geometry operators."""

from collections import Counter

import gymnasium as gym
import numpy as np

from full_pcg.common import digest
from ..bandit.trial import offers
from ..dataset import layout_features
from ..edit_gain.__main__ import draw_parent


def potential(geometry, scoring):
    return (scoring['cycles'] * min(1., geometry['f_cycle_count'] / 4) +
            scoring['boss_reach'] * max(0., 1 - abs(geometry['f_initial_boss_reach_ratio'] -
                                                   scoring['boss_reach_target']) / scoring['boss_reach_tolerance']) +
            scoring['portal_density'] * min(1., geometry['f_portal_count'] / (2 * geometry['f_room_count'])))


class ShellEditEnv(gym.Env):
    metadata = {'render_modes': []}

    def __init__(self, settings, arms, capture=None):
        self.settings, self.arms, self.capture = settings, arms, capture
        self.keys = ('stop', *sorted(arms))
        self.action_space = gym.spaces.Discrete(len(self.keys))
        self.observation_space = gym.spaces.MultiDiscrete([settings['budget']+1, 5, 3, 3, 5, 16])
        self.cache = {}
        self.count = Counter()
        self.done = True

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if not options or 'start' not in options:
            raise ValueError('reset requires a certified or validated start packet')
        self.parent, self.packet = options['start']
        self.remaining, self.previous, self.done = self.settings['budget'], len(self.keys), False
        self.steps = []
        return self.state()

    def state(self):
        geometry = layout_features(self.packet['layout'])
        value = potential(geometry, self.settings['geometry_proxy'])
        if self.done:
            candidates, trace = {}, []
        else:
            key = digest(self.parent['genome'])
            if key not in self.cache:
                salt = int(digest([self.settings['seed'], key])[:16], 16)
                opts = draw_parent(self.parent, self.packet, {'seed': salt, 'arms': self.arms})
                candidates, trace = offers(self.parent | {'children': opts}, self.packet, self.arms, {'seed': salt})
                self.cache[key] = candidates, trace
                self.count['geometry_checks'] += sum(entry['action'] is not None for entry in trace)
                self.count['masked_failed'] += sum(entry['status'] in ('INVALID', 'DUPLICATE') for entry in trace)
            else:
                candidates, trace = self.cache[key]
                self.count['state_cache_hits'] += 1
        self.candidates = candidates
        stop = not self.done and (self.remaining < self.settings['budget'] or not candidates)
        mask = np.array([stop, *(k in candidates for k in self.keys[1:])], dtype=np.int8)
        obs = np.array([self.remaining, min(4, geometry['f_cycle_count']),
                        min(2, int(3 * geometry['f_initial_boss_reach_ratio'])),
                        min(2, int(geometry['f_portal_count'] / geometry['f_room_count'])), self.previous,
                        sum(int(bit) << i for i, bit in enumerate(mask))], dtype=np.int64)
        self.info = {'action_mask': mask, 'proxy': value, 'attempts': trace,
                     'layout_hash': self.parent['layout_hash'], 'genome_hash': digest(self.parent['genome'])}
        return obs, self.info

    def greedy(self, action):
        if action == 0:
            return 0.
        _, packet = self.candidates[self.keys[action]]
        return (potential(layout_features(packet['layout']), self.settings['geometry_proxy']) - self.info['proxy'] -
                self.settings['edit_cost'])

    def step(self, action):
        if self.done:
            raise RuntimeError('reset environment before starting a new editing trajectory')
        before = self.info
        if action < 0 or action >= len(self.keys) or not before['action_mask'][action]:
            score, operation, reason = -self.settings['invalid_cost'], None, 'invalid_action'
        elif action == 0:
            score, operation, reason = 0., None, 'stop'
        else:
            score = self.greedy(action)
            row, self.packet = self.candidates[self.keys[action]]
            self.parent = self.parent | {'genome': row['genome'], 'layout_hash': row['layout_hash']}
            operation = row['realized']
            self.remaining -= 1
            self.previous = int(action)
            reason = None if self.remaining else 'budget_exhausted'
            if self.capture:
                self.capture(self.packet['layout'])
        self.done = reason is not None
        obs, info = self.state()
        self.steps.append({'action': self.keys[action] if 0 <= action < len(self.keys) else None,
                           'before': before['layout_hash'], 'after': info['layout_hash'], 'operation': operation,
                           'mask': before['action_mask'].tolist(), 'attempts': before['attempts'],
                           'proxy_before': before['proxy'], 'proxy_after': info['proxy'], 'proxy_reward': score,
                           'reward_source': 'geometry_only', 'termination': reason})
        return obs, float(score), self.done, False, info
