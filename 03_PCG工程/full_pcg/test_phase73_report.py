import unittest
from .phase73_report import independent, volume


class Audit(unittest.TestCase):
    def test_boxes(self):
        def point(name, values, status='COMPLETE_DRAFT'):
            return dict(id=name,layout_hash=name,status=status,scores=dict(zip('SFPD',values)))
        rows=[point('a',[100,50,100,100]),point('b',[50,100,100,100]),
              point('c',[20,20,20,20]),point('missing',[100,100,100,None],'UNCERTAIN'),
              point('rejected',[100]*4,'MECHANISM_INVALID')]
        self.assertEqual(independent(rows),(['a','b'],.75))
        self.assertAlmostEqual(volume(rows),.75)
        self.assertEqual(independent([]),([],0.))

