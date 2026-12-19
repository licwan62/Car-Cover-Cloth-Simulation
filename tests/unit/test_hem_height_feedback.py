"""Exercise the feedback controller without requiring Blender."""

import ast
import math
from pathlib import Path
import unittest


class HemHeightFeedbackTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "scripts/blender/003_cloth_setup.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {"HEM_EQUAL_HEIGHT_TOLERANCE_MM", "HEM_HEIGHT_FEEDBACK_GAIN",
                 "MAX_HEM_FRONT_EXTRA_MM"}
        nodes = [node for node in tree.body if
                 (isinstance(node, ast.FunctionDef) and node.name == "hem_front_extra_mm")
                 or (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                     and node.targets[0].id in names)]
        namespace = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
        self.adjust = namespace["hem_front_extra_mm"]

    def test_aligned_hem_retains_correction(self):
        for gap in (-20, 0, 20):
            self.assertEqual(self.adjust(40, gap), 40)

    def test_high_front_adds_bounded_pull(self):
        self.assertEqual(self.adjust(0, 120), 50)
        self.assertEqual(self.adjust(240, 120), 250)

    def test_overshoot_releases_only_extra_pull(self):
        self.assertEqual(self.adjust(80, -100), 40)
        self.assertEqual(self.adjust(0, -100), 0)


class PerVertexLevelTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "scripts/blender/003_cloth_setup.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants = {"OBJECT_COLLISION_DISTANCE_MM", "HEM_PULL_EXTRA_MM", "HEM_PULL_LIMIT_MM"}
        nodes = [n for n in tree.body if
                 (isinstance(n, ast.FunctionDef) and n.name == "hem_pull_targets")
                 or (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                     and n.targets[0].id in constants)]
        namespace = {"math": math}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
        self.target = namespace["hem_pull_targets"]

    def test_outliers_do_not_drive_the_perimeter(self):
        heights = dict(enumerate([0.04, 0.20, 0.38, 0.9] + [0.32] * 17))
        target, goals = self.target(heights, 0)
        self.assertAlmostEqual(target, 0.18)
        self.assertEqual(goals[0], heights[0])
        self.assertAlmostEqual(goals[3], 0.67)
        self.assertTrue(all(goals[i] == target for i in heights if i not in (0, 3)))

    def test_vehicle_base_follows_world_offset_and_never_lifts(self):
        target, goals = self.target({1: 9.99, 2: 10.15}, 10)
        self.assertAlmostEqual(target, 10.01)
        self.assertEqual(goals, {1: 9.99, 2: target})

    def test_bad_samples_are_rejected(self):
        for heights in ({}, {0: math.nan}, {0: math.inf}):
            with self.assertRaises(RuntimeError):
                self.target(heights, 0)


if __name__ == "__main__":
    unittest.main()
