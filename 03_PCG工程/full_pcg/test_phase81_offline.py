"""No engines: incident controls, bundle integrity, family and time boundaries."""
from pathlib import Path
import tempfile
import unittest
from .phase81_doors import overlaps
from .phase81_resume import exposure
from .phase81_analysis import lineage, pool_summary
from .phase81_bundle import pack,unpack,validate,OUT
from .common import read,digest


class Offline(unittest.TestCase):
    def test_window(self):
        def event(g,step,kind='squeeze_end'):
            return dict(data={'id':g},step=step,kind=kind)
        a=event('a',10)
        b=event('b',93)
        self.assertFalse(overlaps([a,event('b',101)]))
        self.assertTrue(exposure([a,b]))
        self.assertFalse(exposure([a,b,event('a',99,'portal_open')]))
        self.assertTrue(exposure([a,b,event('a',102,'portal_open')]))
        self.assertFalse(overlaps([a,event('a',53)]))

    def test_portable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'test.gz'
            h=pack(path,[1,2])
            self.assertEqual(unpack(path,h),[1,2])
            with self.assertRaises(ValueError):
                unpack(path,'bogus')

    def test_g0(self):
        spec=read(OUT/'registration.json')
        roots=read(OUT/'initial.json')
        from .phase81 import generation
        records={r['id']:r for r in roots}
        b=generation(0,list(records),records,{},8)
        validate(b,{},spec,'7212027','B',0,None)
        b['current_hv']+=.01
        with self.assertRaises(ValueError):
            validate(b,{},spec,'7212027','B',0,None)

    def test_jump_and_shared_benefit(self):
        seq=['a','b','c','d']
        nodes={i:dict(id=i,chain=seq[:j+1],gen=g,layout_hash=i,scores=dict.fromkeys('SFPD',j*10),
                      Q=j*10,eligible=True,status='COMPLETE_DRAFT',entered=True,final=True,
                      survived=True,marginal_hv=.01) for j,(i,g) in enumerate(zip(seq,[0,1,4,5]))}
        lineage(nodes,[dict(front=['d'],cumulative_hv=.0081)]*9)
        self.assertEqual(nodes['b']['future']['follow'][0]['depth'],1)
        self.assertEqual(nodes['b']['future']['follow'][0]['generation'],4)
        combined=pool_summary([nodes['b'],nodes['c']],nodes)
        self.assertAlmostEqual(combined['descendant_gain'],.02)
        self.assertEqual(combined['matched_requests'],2)

    def test_paired_archive(self):
        from .phase81_bundle import check, independent
        s,plans=check()
        self.assertEqual(len(plans),233)
        for pair in s['pairs'].values():
            for a,g in pair['groups'].items():
                rows=list(g['nodes'].values())
                self.assertAlmostEqual(sum(r['marginal_hv'] for r in rows),g['net_hv'])
                for i,v in g['sensitivity']['branches'].items():
                    keep=[r for r in rows if i not in r['chain']]
                    self.assertEqual(len(keep)+v['size'],len(rows))
                    self.assertAlmostEqual(independent(keep)[1],v['without'])
                for pattern,edges in g['chains'].items():
                    for x in edges:
                        path=x['chain']
                        self.assertEqual(path,g['nodes'][path[-1]]['chain'][-len(pattern)-1:])
                        self.assertTrue(g['nodes'][path[-1]]['pattern'].endswith(pattern))
