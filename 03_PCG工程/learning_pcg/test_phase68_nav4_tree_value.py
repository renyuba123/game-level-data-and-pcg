import unittest

from .pcgrl.v2.nav4_tree_value import AXES, compare_tree


class Nav4TreeValueTests(unittest.TestCase):
    def tree(self):
        scores = {'root-01':25,'root-01.1':80,'root-01.2':35,
                  'root-01.1.1':70,'root-01.1.2':None,'root-01.2.1':75,'root-01.2.2':50}
        return [{'id':key,'depth':key.count('.'),'parent_id':key.rsplit('.',1)[0] if '.' in key else None,
                 'scores':dict.fromkeys(AXES,s),'research_comparable':s is not None,
                 'status':'COMPLETE_DRAFT' if s is not None else 'UNCERTAIN'} for key,s in scores.items()]

    def test_stop_keeps_the_better_single_step_and_missing_is_not_zero(self):
        rows = self.tree()
        result = compare_tree(rows)
        self.assertEqual(result['best_single']['id'],'root-01.1')
        self.assertEqual(result['best_forced_two']['id'],'root-01.2.1')
        self.assertAlmostEqual(result['forced_two_minus_single'],.75**4-.8**4)
        self.assertEqual(result['with_stop_minus_single'],0)
        self.assertEqual(result['pareto_ids'],['root-01.1'])
        missing = next(r for r in rows if r['id'] == 'root-01.1.2')
        self.assertIsNone(missing['marginal_hv'])
        self.assertIsNone(missing['pareto_front'])

    def test_replacing_parent_may_lose_value_while_adding_to_archive_cannot(self):
        rows = self.tree()
        compare_tree(rows)
        ancestor_regression = next(r for r in rows if r['id'] == 'root-01.1.1')
        self.assertAlmostEqual(ancestor_regression['signed_hv_from_parent'],.7**4-.8**4)
        self.assertAlmostEqual(ancestor_regression['add_hv_to_parent_front'],0)
