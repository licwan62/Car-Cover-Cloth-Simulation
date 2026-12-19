"""Local fixtures only. No access to the real asset or vehicle libraries."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.automation import catalog
from scripts.automation.catalog_patterns import _inspect_svg, scan_patterns
from scripts.automation.catalog_vehicles import build_names, match_vehicle

CAR = {
    "id": "car-a",
    "market": "US",
    "make": "Toyota",
    "model": "Prius",
    "years": "2016-2022",
    "body": "Hatchback",
    "version": "",
    "cab": "",
    "bed": "",
    "length_mm": 4646,
    "width_mm": 1760,
    "height_mm": 1470,
    "size": "3XL",
}
MODEL = {
    "name": "Toyota Prius 2020.001",
    "file": "blender/collection/a.blend",
    "collections": ["3XL"],
    "length_mm": 4646,
    "width_mm": 1890,
    "height_mm": 1450,
    "sha256": "mesh",
}
SVG = """<svg xmlns="http://www.w3.org/2000/svg">
<path id="PANEL_ONE" d="M0,0H5V3H0Z"/><path id="PANEL_TWO" d="M0,0H4V4H0Z"/>
<path id="S001_ONE" d="M0,0H5"/><path id="S001_TWO" d="M0,0H4"/>
<path id="HEM_LEFT" d="M0,0H5"/><path id="HEM_RIGHT" d="M0,0H5"/>
<path id="HEM_TOP_FRONT" d="M0,0H5"/><path id="HEM_TOP_REAR" d="M0,0H5"/>
</svg>"""


class CandidateTests(unittest.TestCase):
    def test_same_trim_in_model_and_version_and_explicit_door_count(self):
        variant = CAR | {"version": "Type R"}
        named = CAR | {"id": "car-b", "model": "Prius Type R"}
        index = build_names({"car-a": variant, "car-b": named})
        rows, selected, _ = match_vehicle(
            MODEL | {"name": "2020 Toyota Prius Type R"}, index
        )
        self.assertEqual(len(rows), 2)
        self.assertIsNone(selected)
        two = CAR | {"id": "two", "model": "Prius 2dr"}
        four = CAR | {"id": "four", "version": "4dr"}
        rows, selected, _ = match_vehicle(
            MODEL | {"name": "2020 Toyota Prius Limited 2dr"},
            build_names({"two": two, "four": four}),
        )
        self.assertEqual(rows, [two])
        self.assertIsNone(selected)

    def test_reference_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = "US/全量/全量表.json"
            node = {"id": "size-calculation", "outputs": [file]}
            (root / "pipeline.json").write_text(
                json.dumps({"nodes": [node]}), encoding="utf8"
            )
            (root / "lib").mkdir()
            (root / "lib/node_paths.py").write_text(
                "import json\ndef node_output(root, node): return root\n"
                "def load_record(path, root): return json.loads(path.read_bytes())\n",
                encoding="utf8",
            )
            manifest = {
                "version": "1",
                "deliverables": [{"file": file, "sha256": "wrong"}],
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
            (root / file).parent.mkdir(parents=True)
            (root / file).write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "清单"):
                catalog.read_reference(root, "US")

    def test_longest_whole_model_name(self):
        sub = CAR | {"id": "car-b", "model": "Prius C"}
        index = build_names({"car-a": CAR, "car-b": sub})
        rows, selected, _ = match_vehicle(
            MODEL | {"name": "2020 Toyota Prius C"}, index
        )
        self.assertEqual(rows, [sub])
        self.assertEqual(selected, "car-b")
        self.assertFalse(
            match_vehicle(MODEL | {"name": "2020 Toyota PriusXX"}, index)[0]
        )

    def test_year_and_size_are_required(self):
        index = build_names({"car-a": CAR})
        self.assertEqual(match_vehicle(MODEL, index)[1], "car-a")
        for change in (
            {"name": "Toyota Prius"},
            {"name": "Toyota Prius 2024"},
            {"name": "2015-2019 Toyota Prius"},
            {"length_mm": 4700},
            {"name": "Toyota Prius 2020 GT"},
            {"width_mm": 2300},
        ):
            with self.subTest(change=change):
                rows, selected, _ = match_vehicle(MODEL | change, index)
                self.assertEqual(rows, [CAR])
                self.assertIsNone(selected)

    def test_pickup_and_version_ambiguities(self):
        extra = CAR | {"id": "car-b", "version": "Limited"}
        index = build_names({"car-a": CAR, "car-b": extra})
        self.assertIsNone(match_vehicle(MODEL, index)[1])
        picked = MODEL | {"name": "2020 Toyota Prius Limited"}
        self.assertEqual(match_vehicle(picked, index)[1], "car-b")
        pickup = CAR | {"body": "Pickup", "cab": "Crew", "bed": "5.5"}
        self.assertIsNone(match_vehicle(MODEL, build_names({"car-a": pickup}))[1])

    def test_semantic_paths(self):
        self.assertEqual(_inspect_svg(SVG)["seam_count"], 1)
        for bad in (
            SVG.replace("S001_TWO", "S002_TWO"),
            SVG.replace("PANEL_TWO", "PANEL_ONE"),
            SVG.replace("HEM_LEFT", "NO_HEM"),
            SVG.replace("H0Z", "H0"),
            SVG.replace("</svg>", '<circle id="S001_ONE_A"/></svg>'),
        ):
            with self.subTest(svg=bad), self.assertRaises(ValueError):
                _inspect_svg(bad)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dir = self.root / "SVG/缝纫版型"
        self.dir.mkdir(parents=True)
        self.svg = self.dir / "3XL_0915_sewing.svg"
        self.svg.write_text(SVG, encoding="utf8")
        self.blend = self.root / MODEL["file"]
        self.blend.parent.mkdir(parents=True)
        self.blend.write_bytes(b"fixture")
        stat = self.blend.stat()
        self.scan = {
            "models": [MODEL.copy()],
            "issues": [],
            "blender": "fixture",
            "blends": [
                {
                    "file": MODEL["file"],
                    "bytes": stat.st_size,
                    "mtime_ns": str(stat.st_mtime_ns),
                }
            ],
        }
        self.vehicles = {"car-a": CAR.copy()}
        source = {"market": "US", "tables": []}
        for name, value in {
            "ROOT": self.root,
            "INDEX": self.root / "output/catalog.json",
            "LINKS": self.root / "config/links.json",
            "_scan": lambda _: self.scan,
            "read_reference": lambda *_: (self.vehicles, [], source),
        }.items():
            override = patch.object(catalog, name, value)
            override.start()
            self.addCleanup(override.stop)

    def test_mixed_drawing_registration(self):
        initial = catalog.refresh()
        mid = initial["models"][0]["id"]
        initial["drawings"] = [
            {
                "id": "GEN-3XL",
                "type": "通用",
                "edition": "1",
                "fitment_status": "通用版型图纸",
                "pending": [],
            },
            {
                "id": "PAT-test",
                "type": "定制",
                "edition": "2",
                "make": "Toyota",
                "model": "Prius",
                "doors": None,
                "year_ranges": [],
            },
        ]
        catalog._replace(catalog.INDEX, initial)
        self.assertEqual(
            catalog.load_catalog()["models"][0]["drawing_ids"], ["GEN-3XL"]
        )
        catalog.confirm(mid, drawing_ids=["GEN-3XL", "PAT-test"])
        saved = catalog.load_catalog()["models"][0]
        self.assertEqual(saved["drawing_ids"], ["GEN-3XL", "PAT-test"])
        self.assertEqual(len(saved["pattern_ids"]), 1)
        catalog.confirm(mid, drawing_ids=None)
        self.assertEqual(
            catalog.load_catalog()["models"][0]["drawing_ids"], ["GEN-3XL"]
        )

    def test_multi_sewing_and_stale(self):
        extra = self.dir / "3M_1013_sewing.svg"
        extra.write_text(SVG, encoding="utf8")
        initial = catalog.refresh()
        mid = initial["models"][0]["id"]
        ids = [p["id"] for p in initial["patterns"]]
        catalog.confirm(mid, pattern_ids=ids)
        self.assertEqual(catalog.load_catalog()["models"][0]["pattern_ids"], ids)
        self.assertEqual(catalog.refresh()["models"][0]["pattern_ids"], ids)
        extra.write_text(SVG + " ", encoding="utf8")
        model = catalog.refresh()["models"][0]
        self.assertEqual(model["pattern_status"], "stale")
        self.assertEqual(model["pattern_ids"], [])
        catalog.confirm(mid, pattern_ids=None)
        self.assertEqual(len(catalog.load_catalog()["models"][0]["pattern_ids"]), 1)

    def test_conflicts_and_archived_versions(self):
        old = self.dir / "旧"
        old.mkdir()
        (old / self.svg.name).write_text(SVG, encoding="utf8")
        (self.dir / "3XL_HAIL_sewing.svg").write_text(SVG, encoding="utf8")
        first = catalog.refresh()
        self.assertEqual(first["models"][0]["pattern_status"], "automatic")
        (self.dir / "3XL_0915_sewing(Conflicted copy).svg").write_text(
            SVG, encoding="utf8"
        )
        same = catalog.refresh()
        self.assertEqual(same["models"][0]["pattern_status"], "automatic")
        self.assertEqual(sum(bool(p.get("duplicate_of")) for p in same["patterns"]), 1)
        (self.dir / "3XL_0915_sewing(Conflicted copy).svg").write_text(
            SVG + " ", encoding="utf8"
        )
        second = catalog.refresh()
        self.assertEqual(len({p["id"] for p in second["patterns"]}), 4)
        self.assertEqual(second["models"][0]["pattern_status"], "review")
        self.assertIsNone(second["models"][0]["pattern_id"])
        self.assertEqual(sum(p["conflict"] for p in second["patterns"]), 2)

    def test_legacy_aliases_are_ambiguous(self):
        (self.dir / "PK-M_1024_sewing.svg").write_text(SVG, encoding="utf8")
        aliases = [{"尺码": "PK-M", "新通用尺码": "PK-S", "尺码代码": "P0"}]
        patterns = scan_patterns(self.root, aliases, {"PK-M", "PK-S"})
        pattern = next(p for p in patterns if p["token"] == "PK-M")
        self.assertEqual(pattern["size_candidates"], ["PK-M", "PK-S"])
        self.assertFalse(pattern["size"])

    def test_collection_conflict(self):
        self.vehicles["car-b"] = CAR | {"id": "car-b", "model": "Corolla", "size": "3M"}
        self.scan["models"][0]["collections"] = ["3M"]
        m = catalog.refresh()["models"][0]
        self.assertEqual(m["vehicle_id"], "car-a")
        self.assertEqual(m["pattern_status"], "review")

    def test_confirmation_survives_rescan_and_detects_edited_file(self):
        m = catalog.refresh()["models"][0]
        mid, pid = m["id"], m["pattern_id"]
        catalog.confirm(mid, vehicle_id="car-a", pattern_id=pid)
        m = catalog.refresh()["models"][0]
        self.assertEqual(
            (m["vehicle_status"], m["pattern_status"]), ("confirmed", "confirmed")
        )
        self.svg.write_text(SVG + "\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "版型已变化"):
            catalog.confirm(mid, pattern_id=pid)
        m = catalog.refresh()["models"][0]
        self.assertEqual((m["pattern_status"], m["pattern_id"]), ("stale", None))
        m = catalog.confirm(mid, pattern_id=None)["models"][0]
        self.assertEqual((m["vehicle_status"], m["pattern_id"]), ("confirmed", pid))
        self.scan["models"][0]["sha256"] = "changed geometry"
        m = catalog.refresh()["models"][0]
        self.assertEqual((m["vehicle_status"], m["vehicle_id"]), ("stale", None))

    def test_manual_vehicle_outside_suggestions_and_restore(self):
        self.vehicles["car-b"] = CAR | {"id": "car-b", "model": "Corolla"}
        mid = catalog.refresh()["models"][0]["id"]
        with self.assertRaisesRegex(ValueError, "DIMENSION-ID"):
            catalog.confirm(mid, vehicle_id="unknown")
        self.assertFalse(catalog.LINKS.exists())
        catalog.confirm(mid, vehicle_id="car-b")
        self.assertEqual(catalog.refresh()["models"][0]["vehicle_id"], "car-b")
        m = catalog.confirm(mid, vehicle_id=None)["models"][0]
        self.assertEqual(m["vehicle_id"], "car-a")
        self.assertFalse(json.loads(catalog.LINKS.read_text(encoding="utf8")))

    def test_bad_svg_and_missing_inputs(self):
        (self.dir / "broken.svg").write_text("<svg>", encoding="utf8")
        first = catalog.refresh()
        self.assertEqual(len(first["issues"]), 1)
        bad = next(p for p in first["patterns"] if not p["valid"])
        with self.assertRaises(ValueError):
            catalog.confirm(first["models"][0]["id"], pattern_id=bad["id"])
        self.scan["models"].clear()
        with self.assertRaises(ValueError):
            catalog.refresh()
        self.assertEqual(catalog.load_catalog(), first)

    def test_original_object_and_file_both_define_identity(self):
        self.scan["models"].append(MODEL | {"name": "Toyota Prius 2020"})
        models = catalog.refresh()["models"]
        self.assertNotEqual(models[0]["id"], models[1]["id"])
        self.assertEqual(models[0]["duplicates"], [models[1]["id"]])
        # Filesystems can report the same mtime for two immediate writes.
        self.blend.write_bytes(b"changed file size")
        with self.assertRaisesRegex(ValueError, "模型文件已变动"):
            catalog.confirm(models[0]["id"], vehicle_id="car-a")
