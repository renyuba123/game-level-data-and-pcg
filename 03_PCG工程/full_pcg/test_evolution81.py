import unittest
from .phase81_bundle import check
from .viewer.evolution73 import pedigree, status
from .viewer.evolution81 import PATTERNS
from .viewer.multiscale_maps import plan_diff


class PairedViewer(unittest.TestCase):
    def test_runs(self):
        s,plans=check()
        seen=set()
        for seed,p in s['pairs'].items():
            groups=p['groups']
            for j,diff in enumerate(p['deltas']):
                self.assertAlmostEqual(diff,groups['C']['generations'][j]['cumulative_hv']-
                                      groups['B']['generations'][j]['cumulative_hv'])
            for arm,g in groups.items():
                for gen in (0,8):
                    fig=pedigree(g,plans,gen,g['generations'][gen]['front'][0])
                    ids=fig.data[-1].customdata
                    self.assertEqual(len(ids),8*(1+gen))
                    self.assertEqual(len(fig.layout.images),sum(bool(g['nodes'][k]['layout_hash']) for k in ids))
                for key,r in g['nodes'].items():
                    self.assertTrue(status(r))
                    seen.add(r['status'])
                    if not r['gen'] or not r['layout_hash']:
                        continue
                    parent=g['nodes'][r['parents'][0]]
                    self.assertEqual(parent['layout_hash'],r['parent_layout_hash'])
                    delta=plan_diff(plans[parent['layout_hash']],plans[r['layout_hash']])
                    self.assertAlmostEqual(sum(delta.patches[k].area for k in ('new_floor','old_floor')),
                                           r['geometry']['symmetric_difference_m2'],places=3)
                for pattern in list(PATTERNS)[1:]:
                    self.assertEqual({v['chain'][-1] for v in g['chains'][pattern]},
                                     {i for i,n in g['nodes'].items() if n['pattern'].endswith(pattern)
                                      and n['layout_hash']})
        self.assertEqual(seen,{'INVALID','MECHANISM_INVALID','COMPLETE_DRAFT','UNCERTAIN'})
