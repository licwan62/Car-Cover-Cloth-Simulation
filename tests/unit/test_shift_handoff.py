"""Offline handoff checks. No network access or production file changes."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/tools"))
import handoff
sys.path.pop(0)


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.files = {"illustrator/a.ai": [10, "a"], "blender/a.blend": [20, "b"]}
        self.receipt = dict(time="yesterday", host="source", head="abc",
                            files=self.files.copy(), ok=True)
        self.stubs = {}
        for name, value in {
            "scan": (self.files, self.files.copy()), "previous": self.receipt,
            "editor_info": (True, []), "git_info": ("abc", "main", "abc", [], 0),
            "save_receipt": None,
        }.items():
            self.stubs[name] = self.enterContext(patch.object(handoff, name, return_value=value))
        self.enterContext(patch.object(handoff, "ROOT", Path(__file__).resolve().parents[2]))
        self.enterContext(patch.object(Path, "is_dir", return_value=True))

    def check_mode(self, mode):
        return handoff.run(mode, None, [], [])

    def test_clean_start_never_writes(self):
        self.assertEqual(self.check_mode("start"), 0)
        self.stubs["save_receipt"].assert_not_called()

    def test_first_start_and_incomplete_receipt(self):
        self.receipt["ok"] = False
        self.assertEqual(self.check_mode("start"), 1)
        self.stubs["previous"].return_value = None
        self.assertEqual(self.check_mode("start"), 1)

    def test_both_sides_changed_since_finish(self):
        self.receipt["files"]["illustrator/a.ai"] = [10, "other"]
        self.assertEqual(self.check_mode("start"), 1)

    def test_finish_with_same_size_different_hash(self):
        self.stubs["scan"].return_value[1]["illustrator/a.ai"] = [10, "other"]
        self.assertEqual(self.check_mode("finish"), 1)
        self.assertFalse(self.stubs["save_receipt"].call_args.args[0]["ok"])

    def test_failed_scan_does_not_record_success(self):
        self.stubs["scan"].side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            self.check_mode("finish")
        self.stubs["save_receipt"].assert_not_called()

    def test_dirty_git_and_editor(self):
        self.stubs["git_info"].return_value = ("abc", "main", "xyz", [" M x"], 0)
        self.assertEqual(self.check_mode("finish"), 1)
        self.stubs["git_info"].return_value = ("abc", "main", "abc", [], 0)
        self.stubs["editor_info"].return_value = (True, ["blender *"])
        self.assertEqual(self.check_mode("finish"), 1)


if __name__ == "__main__":
    unittest.main()
