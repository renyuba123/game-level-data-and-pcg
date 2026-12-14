import unittest
from .phase81_learning import OUT,read,unpack,validate,check,events


class DataQuality(unittest.TestCase):
    def test_match_archive(self):
        summary,plans=check()
        quality=read(OUT/'quality.json')
        rows=unpack(OUT/'learning.json.gz',quality['sha256'])
        archive=unpack(OUT/'generations.json.gz',read(OUT/'bundle.json')['generations'])
        self.assertEqual(list(events(summary,plans,archive)),rows)
        self.assertEqual(validate(rows,summary)|dict(sha256=quality['sha256'],
                         registration=summary['registration']),quality)
        self.assertEqual(quality['records'],256)
        for changes in (dict(state=rows[0]['state']|dict(future=[])),
                        dict(action=rows[0]['action']|dict(operator='invented')),
                        dict(family='another-root'),
                        dict(result=rows[0]['result']|dict(marginal_hv=2))):
            with self.assertRaises(ValueError):
                validate([rows[0]|changes]+rows[1:],summary)
        with self.assertRaises(ValueError):
            validate(rows[1:],summary)
