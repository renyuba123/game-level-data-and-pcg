"""Check the archive export rules that can bias downstream model evaluation."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from combat_pcg.contracts import ContractError

from .__main__ import write_dataset
from .dataset import baseline_splits, evidence_labels, isolate, operation_grain, split_for
from .evidence import evaluator_identity


class DatasetTest(unittest.TestCase):
    def test_baseline_partition_reserves_two_test_roots_without_labels(self):
        seeds = [177, 6, 84, 78, 44, 48, 4, 37]
        split = baseline_splits(seeds, "phase6-root-split/1")
        self.assertEqual(split, baseline_splits(reversed(seeds), "phase6-root-split/1"))
        self.assertEqual(list(split.values()).count("test"), 2)
        self.assertEqual(list(split.values()).count("validation"), 1)

    def test_isolated_donor_and_descendants_including_repeated_layout(self):
        salt = "test-split"
        seeds = {split_for(seed, salt): seed for seed in range(40)}
        layouts = {key: {"seed": seeds["test"]} for key in ("root", "borrowed", "later", "second_donor")}
        root = {"row": {"layout_hash": "root"}, "parent": None, "donor_seed": None}
        borrowed = {"row": {"layout_hash": "borrowed", "archive_reference": {"layout_hash": "foreign"}},
                    "parent": root, "donor_seed": seeds["train"]}
        repeated = borrowed | {"donor_seed": None}
        later = {"row": {"layout_hash": "later"}, "parent": repeated, "donor_seed": None}
        second_donor = {"row": {"layout_hash": "second_donor", "archive_reference": {"layout_hash": "borrowed"}},
                        "parent": root, "donor_seed": seeds["test"]}
        splits, blocked = isolate(layouts, [root, repeated, later, borrowed, second_donor], salt)
        self.assertEqual(set(splits.values()), {"test"})
        self.assertEqual(blocked, {"borrowed": "cross_split_reference_donor",
                                   "later": "descendant_of_cross_split_reference",
                                   "second_donor": "descendant_of_cross_split_reference"})

    def test_partial_labels_remain_partial(self):
        scores = {"S": 70, "F": 0, "P": 45, "D": None}
        summary = {"scores": scores, "outcomes": {"victory": 1, "death": 11},
                   "missing": ["route_difference"], "violations": {}}
        row = {"id": "x", "status": "UNCERTAIN", **summary}
        score = {"available_scores": scores, "display_Q": None, "status": "UNCERTAIN"}
        labels = evidence_labels(row, {"summary": summary, "score": score, "episode_count": 12})
        self.assertEqual(labels["F"], 0)
        self.assertIsNone(labels["D"])
        self.assertIsNone(labels["Q"])
        self.assertAlmostEqual(labels["win_rate"], 1 / 12)
        with self.assertRaises(ContractError):
            evidence_labels(row | {"scores": scores | {"D": 0}},
                            {"summary": summary, "score": score, "episode_count": 12})

    def test_single_edit_is_not_a_macro_or_sequence(self):
        opening = {"kind": "shift_opening"}
        self.assertEqual(operation_grain({"operations": [opening]}), "single")
        self.assertEqual(operation_grain({"operations": [opening, opening]}), "sequence")
        self.assertEqual(operation_grain({"operations": [{"kind": "rewrite_region"}]}), "macro")
        self.assertEqual(operation_grain({"operations": []}), "none")

    def test_optimizer_difference_is_not_an_evaluator_match_for_godot_change(self):
        config = {"schema": "test", "layout_scale": 1.5}
        reg = {"implementation": {"full_pcg/single_parent/experiment.py": "a", "full_pcg/godot/auto_combat_level.gd": "x"}}
        optimizer = reg["implementation"] | {"full_pcg/single_parent/experiment.py": "b"}
        godot = optimizer | {"full_pcg/godot/auto_combat_level.gd": "y"}
        self.assertEqual(evaluator_identity(reg, config), evaluator_identity({"implementation": optimizer}, config))
        self.assertNotEqual(evaluator_identity(reg, config), evaluator_identity({"implementation": godot}, config))

    def test_export_can_reproduce_without_overwriting_changed_version(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "test-dataset"
            write_dataset(output, {"table.csv": "a\n1\n"})
            write_dataset(output, {"table.csv": "a\n1\n"})
            with self.assertRaises(ContractError):
                write_dataset(output, {"table.csv": "a\n2\n"})
            self.assertEqual((output / "table.csv").read_bytes(), b"a\n1\n")


if __name__ == "__main__":
    unittest.main()
