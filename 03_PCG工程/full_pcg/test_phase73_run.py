import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .common import read
from . import phase73_run


class RunTest(unittest.TestCase):
    def test_all_slots_and_resume_without_replacing_failures(self):
        from learning_pcg.pcgrl.v2 import multiscale_nav4
        from . import phase73_nav4

        calls = []

        def rejected(slot, *args):
            calls.append(slot)
            return None, None, {"status": "geometry_constraint", "attempts": 1,
                                "planned_operator": slot["operator"], "planned_scale":slot["scale"],
                                "used_directions": [], "actual_operator": slot["operator"]}

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(phase73_run, "OUT", Path(tmp)), \
             patch.object(phase73_run, "verify_initial"), \
             patch.object(phase73_run, "find_engine"), \
             patch.object(multiscale_nav4, "frozen_base", return_value={}), \
             patch.object(phase73_nav4, "Nav4Evaluator"), \
             patch.object(phase73_run, "dispatch", side_effect=rejected):
            phase73_run.run()
            self.assertEqual(len(calls), 72)
            phase73_run.run()
            self.assertEqual(len(calls), 72)
            for arm in "ABC":
                final = read(Path(tmp) / arm / "generation_03.json")
                self.assertEqual(len(final["requests"]), 8)
                self.assertEqual(len(final["survivors"]), 8)
