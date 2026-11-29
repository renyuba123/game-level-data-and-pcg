import unittest

from .pcgrl.v2.edit_tree import summarize


def node(name, depth, parent, value, score=True):
    return {'id': name, 'parent_id': parent, 'depth': depth, 'root_id': 'root', 'seed': 1,
            'marginal_hv': value, 'status': 'COMPLETE_DRAFT' if score else 'UNCERTAIN',
            'scores': dict.fromkeys('SFPD', 70 if score else None)}


class TreeGateTest(unittest.TestCase):
    settings = {'gate': {'improved_roots': 1, 'mean_extra_hv': .001,
                         'meaningful_nongreedy_hv': .001, 'max_completeness_drop': 0}}

    def test_non_greedy_first_step_can_have_a_larger_complete_terminal(self):
        rows = [node('root', 0, None, 0), node('left', 1, 'root', .006), node('right', 1, 'root', .003),
                node('left2', 2, 'left', .007), node('right2', 2, 'right', .009)]
        result = summarize(rows, self.settings)
        self.assertTrue(result['passed'])
        self.assertEqual(result['roots'][0]['best_two'], 'right2')
        self.assertAlmostEqual(result['roots'][0]['signed_extra_hv'], .003)

    def test_missing_intermediate_cannot_supply_certified_long_term_value(self):
        rows = [node('root', 0, None, 0), node('left', 1, 'root', .006), node('right', 1, 'root', None, False),
                node('left2', 2, 'left', .005), node('right2', 2, 'right', .009)]
        result = summarize(rows, self.settings)
        self.assertFalse(result['passed'])
        self.assertEqual(result['roots'][0]['best_two'], 'left2')
        self.assertAlmostEqual(result['roots'][0]['signed_extra_hv'], -.001)
