import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock
from pathlib import Path
from collections import Counter
from . import phase81 as e
from .phase81_gate import recurrence
from .common import read, write


class Smoke(unittest.TestCase):
    def setUp(self):
        self.cfg=read(e.CONFIG)

    def test_plan(self):
        table=e.plan(self.cfg)
        self.assertNotEqual(*table.values())
        for pair in table.values():
            for arm,rows in pair.items():
                self.assertEqual(Counter(sum(rows,[])),dict(large=18,medium=22,small=24))
                if arm=='C':
                    self.assertEqual([r.count("large") for r in rows],[5,5,2,2,2,1,1,0])

    def test_reservation(self):
        used=dict(new=255,godot=3060,depthmap=2550)
        pending=dict(godot=3,depthmap=10)
        self.assertEqual(e.allocate(self.cfg,used,[pending]),[12])
        for k in used:
            with self.assertRaises(ValueError):
                e.allocate(self.cfg,used|{k:used[k]+1},[pending])

    def test_contact_is_not_a_waiver(self):
        f=dict(nav=dict(selection=dict(reason='player_contact_stop',safe_prefix_m=0),
                        collisions=[dict(body='Player',layer=16)],smashing='x'),
               active_target_delta=0,radial_cos=1,motion=.8704*.101,overlap=.1)
        self.assertTrue(recurrence(f,{'x':'through'}))
        self.assertFalse(recurrence(f,{'x':'break'}))
        self.assertFalse(recurrence(f|dict(active_target_delta=.01),{'x':'through'}))

    def test_exact_cache(self):
        with TemporaryDirectory() as tmp:
            pool=Mock()
            pool.submit.return_value.result.return_value=dict(status='COMPLETE_DRAFT',cost=dict(godot=12,depthmap=10))
            s=e.Evaluations(Path(tmp),self.cfg,pool)
            row=dict(id='B-1-00',seed=55,layout_hash='fake')
            s.batch([row])
            s.batch([row|dict(seed=56)])
            self.assertEqual(s.used,dict(new=1,godot=12,depthmap=10))
            self.assertEqual([c.args[-1] for c in pool.submit.call_args_list],[False,True])
            with self.assertRaises(ValueError):
                write(Path(tmp)/'attempts/0002/launch.json',dict(number=2))
                e.counts(Path(tmp))

    def test_replay(self):
        calls=[]
        def mutate(intent,*_):
            k=intent['key']
            calls.append(k)
            return k,dict(layout_hash=k,package_hash=k),dict(status='valid',signature=k,attempts=1)
        init=[dict(id=str(i),parents=[],genome=str(i),layout_hash=str(i),status='COMPLETE_DRAFT',
                   scores=dict.fromkeys('SFPD',i+1)) for i in range(8)]
        class Fake:
            used={}
            stop=True
            def batch(self,rows):
                for j,row in enumerate(rows):
                    if self.stop and row['id']=='B-2-00':
                        self.stop=False
                        raise InterruptedError
                    row.update(status='MECHANISM_INVALID' if j==0 else 'COMPLETE_DRAFT',
                               scores=None if j==0 else dict.fromkeys('SFPD',10+j))
            def restore(self,rows):
                assert next(iter(rows))['status']=='MECHANISM_INVALID'
        with TemporaryDirectory() as tmp, patch.object(e,'dispatch',mutate), \
             patch.object(e,'realize',lambda x:dict(layout=x)), patch.object(e,'layout_signature',lambda x,_:x), \
             patch.object(e,'applicability',return_value={}):
            folder=Path(tmp)
            seed=self.cfg['seeds'][0]
            schedule=e.plan(self.cfg)[str(seed)]['B']
            def run():
                e.search(folder,self.cfg,seed,'B',schedule,init,fake)
            fake=Fake()
            with self.assertRaises(InterruptedError):
                run()
            run()
            run()
            self.assertEqual(len(calls),64)
            prior=set(str(i) for i in range(8))
            for g in range(1,9):
                d=read(folder/str(seed)/'B'/f'generation_{g:02}.json')
                self.assertEqual(sum(r['branch']=='focus' for r in d['requests']),6)
                self.assertTrue(all(r['parents'][0] in prior for r in d['requests']))
                self.assertNotIn(f'B-{g}-00',d['cumulative_pareto'])
                prior.update(r['id'] for r in d['requests'][1:])
