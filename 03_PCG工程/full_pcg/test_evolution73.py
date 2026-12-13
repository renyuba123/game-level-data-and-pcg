import unittest
from .phase73_bundle import check
from .viewer.evolution73 import pedigree, status
from .viewer.multiscale_archive import OUTPUT
from .viewer.multiscale_maps import plan_diff


@unittest.skipUnless((OUTPUT/'runs/phase73_coarse_v1/summary.json').exists(), 'portable archive required')
class EvolutionViewer(unittest.TestCase):
    def test_every_cutoff_and_archived_pair(self):
        summary,plans=check()
        self.assertEqual(len(plans),72)
        for arm,g in summary['groups'].items():
            for gen in range(4):
                fig=pedigree(g,plans,gen,g['best']['Q'])
                ids=fig.data[-1].customdata
                self.assertEqual(set(ids),{i for i,n in g['nodes'].items() if n['gen']<=gen})
                self.assertEqual(len(fig.data)-1,8*gen)
                self.assertEqual(len(fig.layout.images),sum(bool(g['nodes'][i]['layout_hash']) for i in ids))
            for n in g['nodes'].values():
                self.assertTrue(status(n))
                if n['gen'] and n['layout_hash']:
                    d=plan_diff(plans[n['parent_layout_hash']],plans[n['layout_hash']])
                    xor=sum(d.patches[k].area for k in ('new_floor','old_floor'))
                    self.assertAlmostEqual(n['geometry']['symmetric_difference_m2'],xor,places=3)
        self.assertEqual(summary['groups']['C']['nodes']['C-3-00']['chain'],['initial-03','C-1-01','C-3-00'])
