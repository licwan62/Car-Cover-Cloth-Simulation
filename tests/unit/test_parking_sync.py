from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from scripts.automation import parking_sync as sync


class ParkingSync(unittest.TestCase):
    def test_new_model_resorts_on_same_floor(self):
        previous = dict(
            rows=[["H", "PK", "皮卡", "Pickup", "PK-L"]],
            cars=[
                dict(
                    id="old",
                    name="old",
                    sha="old",
                    row="H",
                    slot="H01",
                    dims=[5900, 2000, 2000],
                )
            ],
            examples=["H01"],
        )
        info = dict(
            review="待核",
            note="",
            label="new",
            mesh=dict(
                file="a.blend",
                length_mm=5800,
                width_mm=2000,
                height_mm=2000,
                vertices=30,
                faces=50,
            ),
        )
        new = dict(
            info,
            file_sha256="new",
            spec=dict(size="PK-L", market="US", id="ref", length_mm=5800),
        )
        out = sync.plan_for(
            previous, {"old": dict(info, file_sha256="old"), "new": new}
        )
        self.assertEqual(
            [(c["id"], c["slot"], c["y"]) for c in out["cars"]],
            [("new", "H01", 0), ("old", "H02", 0)],
        )
        self.assertEqual(out["examples"], ["H02"])
        with self.assertRaises(ValueError):
            sync.plan_for(
                previous,
                {"old": dict(info, file_sha256="old"), "new": dict(new, spec=None)},
            )

    def test_failed_install_restores_old_pair(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("lite", "html", "new"):
                (root / name).write_text(name)
            with self.assertRaises(FileNotFoundError):
                sync.replace_all(
                    [(root / "new", root / "lite"), (root / "missing", root / "html")],
                    root / "backup",
                )
            self.assertEqual((root / "lite").read_text(), "lite")
            self.assertEqual((root / "html").read_text(), "html")
