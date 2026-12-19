import json
import runpy
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

JOB = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/blender/batch_views/job.py"))


@contextmanager
def resolve(item):
    item["vehicle"] = "Truck"
    yield lambda path: {}


class BatchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def batch(self):
        items = [{"cloth": "HAIL", "frame": 15}, {"cloth": "B", "frame": 15}]
        job = JOB["Batch"](self.root, items, {"mode": "SKIP", "timeout": 1}, "blender", resolve)
        self.addCleanup(lambda: None if job.finished else job.finish())
        return job

    def test_path_keeps_both_names_and_distinguishes_unsafe_characters(self):
        def name(item):
            return JOB["folder_name"](dict({"frame": 15}, **item))

        self.assertEqual(name({"cloth": "HAIL A", "vehicle": "宝马"}), "HAIL A_宝马_第15帧")
        a = name({"cloth": "HAIL A", "vehicle": "Ford F-250/F-350 SuperCrew LB8.001"})
        self.assertIn("HAIL A_Ford F-250_F-350 SuperCrew LB8.001", a)
        self.assertNotIn("/", a)
        self.assertNotEqual(a, name({"cloth": "HAIL A", "vehicle": "Ford F-250_F-350 SuperCrew LB8.001"}))
        shared = name({"cloth": "共用", "vehicle": "A", "shared": True, "scene": "场景一"})
        self.assertEqual(shared, "共用_A_场景一_第15帧")
        self.assertLess(len(name({"cloth": "衣" * 100, "vehicle": "车" * 100}).encode()), 255)

    def test_rollback_when_install_fails(self):
        target = self.root / "existing"
        target.mkdir()
        (target / "old").write_text("old")
        with self.assertRaises(OSError):
            JOB["publish"](self.root / "missing", target, self.root / "previous", "REPLACE")
        self.assertEqual((target / "old").read_text(), "old")

    def test_concurrent_job_is_blocked_and_cancel_releases_lock(self):
        job = self.batch()
        with self.assertRaises(RuntimeError):
            self.batch()
        with patch("subprocess.Popen") as popen:
            popen.return_value.poll.return_value = None
            job.tick()
            job.cancelled = True
            job.tick()
            popen.return_value.kill.assert_called_once()
        self.assertTrue(job.finished)
        self.assertFalse(list(job.report.glob(".six-*")))
        self.assertEqual(job.counts, {"cancelled": 2})
        self.batch().finish()

    def test_crash_and_timeout_do_not_publish_partial_files(self):
        job = self.batch()
        with patch("subprocess.Popen") as popen:
            popen.return_value.poll.return_value = 9
            job.tick()
            (job.work / "output").mkdir()
            job.tick()
            self.assertIn("异常退出", job.items[0]["error"])
            popen.return_value.poll.return_value = None
            job.tick()
            job.launched -= 61
            job.tick()
            popen.return_value.kill.assert_called_once()
        self.assertTrue(job.finished)
        report = json.loads((job.report / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual(report["counts"], {"failed": 2})
        self.assertIn("超时", report["items"][1]["error"])
        self.assertFalse((self.root / "HAIL_Truck_第15帧.zip").exists())
        self.assertFalse((self.root / "B_Truck_第15帧.zip").exists())


if __name__ == "__main__":
    unittest.main()
