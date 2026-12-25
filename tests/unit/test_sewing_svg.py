import ast
from collections import defaultdict
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "sewing_svg", ROOT / "scripts/illustrator/generate_sewing_svg.py"
)
svg = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(svg)


class Vector(list):
    """Small 2D vector stand-in for the sewing SVG reader's arithmetic."""
    def __add__(self, other):
        return Vector(a + b for a, b in zip(self, other))

    def __iadd__(self, other):
        self[:] = self + other
        return self

    def __mul__(self, scalar):
        return Vector(a * scalar for a in self)

    def copy(self):
        return Vector(self)

    x = property(lambda self: self[0], lambda self, value: self.__setitem__(0, value))
    y = property(lambda self: self[1], lambda self, value: self.__setitem__(1, value))


class SewingSVGTests(unittest.TestCase):
    def test_rotated_rect_matches_flattened_outline(self):
        rect = ET.fromstring('<rect x="358.93" y="881.74" width="411.02" height="226.77" '
                             'transform="translate(1559.566 430.679) rotate(90)"/>')
        corners = [(round(a[0], 3), round(a[1], 3)) for a, _, _ in svg.contour(rect)]
        self.assertEqual(corners, [(677.826, 789.609), (677.826, 1200.629),
                                   (451.056, 1200.629), (451.056, 789.609)])

    def test_nested_rotation_applies_to_curve_controls(self):
        root = ET.fromstring('<svg transform="translate(10 20)"><g transform="rotate(90,1,1)">'
                             '<path transform="translate(2)" d="M0 0C1 0 2 1 2 2L0 2Z"/></g></svg>')
        read = svg.drawing_contour_reader(root)
        self.assertEqual(read(root[0][0])[0], ((12, 22), (10, 24), ((12, 23), (11, 24))))
        self.assertEqual(read(root[0]), read(root[0][0]))

    def test_v3_rotated_end_and_curved_seam(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/V3_HAIL-test-拼片.svg").getroot()
        # Recreate the rotated rectangle from the earlier V3 export in memory.
        root[-1][2] = ET.fromstring('<rect x="358.93" y="881.74" width="411.02" height="226.77" '
                                    'transform="translate(1559.566 430.679) rotate(90)"/>')
        output = svg.convert_tree(root, compact=True)
        self.assertEqual([len(group) for group in output], [13, 64, 4])
        rect = root.find(".//{*}rect[@transform]")
        rect.attrib.pop("transform")
        rect.attrib.update(x="451.056", y="789.609", width="226.77", height="411.02")
        self.assertEqual(ET.tostring(output), ET.tostring(svg.convert_tree(root, compact=True)))

    def test_translated_anonymous_polygons_ignore_nonprinting_artwork(self):
        root = ET.fromstring("""
            <svg><defs><path id="PANEL_TOP" d="invalid"/></defs>
              <g style="display:none"><path d="invalid"/></g>
              <g transform="translate(10,20)">
                <g transform="matrix(1 0 0 1 0 70)"><polygon points="0,0 100,0 90,20 10,20"/></g>
                <rect y="40" width="100" height="10"/>
                <polygon points="0,0 100,0 90,20 10,20"/>
              </g>
            </svg>""")
        panels = svg.convert_tree(root)[0]
        self.assertEqual([el.get("id") for el in panels], ["PANEL_LEFT", "PANEL_TOP", "PANEL_RIGHT"])
        self.assertEqual([svg.contour(el)[0][0] for el in panels], [(10, 20), (10, 60), (10, 90)])

    def test_closure_drift_and_split_side_hem(self):
        segments = svg.parse_path("M40 0H100L90 20H10L0 0H39.99")
        seam, hem = svg.split_panel(segments)
        self.assertEqual((len(seam), len(hem)), (3, 3))
        self.assertAlmostEqual(sum(abs(b[0]-a[0]) for a,b,_ in hem), 100)
        with self.assertRaisesRegex(ValueError, "closed"):
            svg.parse_path("M40 0H100L90 20H10L0 0H38")

    def curved_end_fixture(self):
        # This archive now uses a polygon. Exercise the same corners with
        # a two-cubic contour on each side, without editing the drawing.
        root = ET.parse(ROOT / "SVG/归档/AI/test/3XL_HAIL-拼片.svg").getroot()
        end = root.find("./{*}polygon")
        end.tag = f"{{{svg.SVG}}}path"
        del end.attrib["points"]
        end.set("d", "M680.41 1203.31 C640 1218 600 1220 574.2 1221.87 "
                "C540 1224 500 1228 467.81 1228.82 V775.28 "
                "C500 775 540 780 574.2 782.22 C600 784 640 790 680.41 800.80v402.52Z")
        return root, end

    def test_curved_end_uses_both_cubics_on_each_sewing_edge(self):
        root, _ = self.curved_end_fixture()
        panels, seams, hems = svg.convert_tree(root, compact=True)
        panel = svg.contour(panels.find("./*[@id='PANEL_LEFTEND']"))
        self.assertEqual([bool(c) for _, _, c in panel], [True, True, False] * 2)
        ends = set()
        for seam in seams:
            if seam.get("id").endswith("_LEFTEND"):
                points = [tuple(map(float, p[1:].split(","))) for p in seam.get("d").split()]
                ends.add((points[0], points[-1]))
        corners = [panel[i][0] for i in (0, 2, 3, 5)]
        tl, tr, br, bl = corners
        self.assertEqual(ends, {(tl, tr), (tr, br), (bl, br)})

    def test_s3_local_trial_requires_consent_and_preserves_input(self):
        source = ROOT / "SVG/归档/AI/改1/S3_HAIL-成品.svg"
        raw = source.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "trial.svg"
            with self.assertRaisesRegex(ValueError, "100.213"):
                svg.convert_file(source, dst)
            with patch("scripts.illustrator.ai_sewing.convert_svg") as remote:
                with self.assertRaisesRegex(OSError, "已取消"):
                    svg.convert_file(source, dst, ai_model="mock", confirm_trial=lambda _: False)
                self.assertFalse(dst.exists())
                data = {}
                svg.convert_file(source, dst, ai_model="mock", feedback=data,
                                 confirm_trial=lambda changes: "1852.21" in changes)
                remote.assert_not_called()
            self.assertEqual([len(g) for g in ET.parse(dst).getroot()], [11, 44, 4])
            self.assertLess(data["inset"], 0)
            self.assertAlmostEqual(data["original"]-data["inset"], 5115.18, places=2)
            self.assertTrue(all(c["gap"] <= 10 for c in data["chains"]))
            self.assertEqual(source.read_bytes(), raw)

    def test_crescent_fit_keeps_inserts_fixed_and_aligns_both_sides(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        cap = root.find(".//*[@id='right-end']")
        original = cap.get("d")
        inserts = []
        for width, extend in (("122.17", True), ("142.17", False)):
            cap.set("d", original.replace("122.17", width))
            data = {}
            panels, _, _ = svg.convert_tree(root, feedback=data)
            self.assertEqual(data["inset"] < 0, extend)
            self.assertEqual(data["right_shift"] > 0, extend)
            sides = [c for c in data["chains"] if c["side"]]
            self.assertEqual(len(sides), 2)
            self.assertTrue(all(c["gap"] < 1 for c in sides))
            paths = {p.get("id"): p for p in panels}
            inserts.append([paths["PANEL_" + key].get("d") for key in ("LEFTEND2", "RIGHTEND1")])
            left, right, _ = svg.contour(paths["PANEL_CENTER"])[0]
            self.assertAlmostEqual(right[0]-left[0], data["original"]-data["inset"], places=4)
            self.assertGreater(left[0], svg.contour(paths["PANEL_LEFTEND2"])[-1][0][0])
            self.assertLess(right[0], svg.contour(paths["PANEL_RIGHTEND1"])[-1][0][0])
        self.assertEqual(*inserts)

    def test_crescent_insert_has_only_two_continuous_seams(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        panels, seams, hems = svg.convert_tree(root, compact=True)
        insert = svg.contour(panels.find("./*[@id='PANEL_LEFTEND2']"))
        self.assertEqual([bool(c) for _, _, c in insert], [True, True, False])
        pairs = defaultdict(dict)
        for seam in seams:
            number, owner = seam.get("id").split("_")
            pairs[number][owner] = [
                tuple(map(float, p[1:].split(","))) for p in seam.get("d").split()
            ]
        joins = [pair for pair in pairs.values() if "LEFTEND2" in pair]
        self.assertEqual(len(joins), 2)
        for neighbor in ("LEFTEND1", "CENTER"):
            pair, = [pair for pair in joins if neighbor in pair]
            points = pair["LEFTEND2"]
            self.assertEqual(len(points), len(pair[neighbor]))
            self.assertEqual((points[0], points[-1]), (insert[2][1], insert[2][0]))
            self.assertEqual(sorted(points, key=lambda p: p[1]), points)
            self.assertEqual(min(x for x, _ in points) < points[0][0], neighbor == "LEFTEND1")
        self.assertFalse(any(h.get("data-panel") == "LEFTEND2" for h in hems))

    def test_rounded_strip_junctions_follow_cap_length(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        for suffix, sign in (("", -1), ("-2", 1)):
            strip = root.find(f".//*[@id='strip-upper{suffix}']")
            # The rounded contour ends 0.01 inside the center after relative commands.
            y = 1207.5 if not suffix else 796.48
            strip.set("d", f"M1656.74,{y}c38.29,{-6.9*sign},230.79,{-45.35*sign},283.46,{-45.35*sign}"
                      f"h229.54c16.32,0,34.73,{18.04*sign},38.83,{22.9*sign}"
                      f"s15.09,{22.46*sign},15.09,{22.46*sign}h-566.93Z")
        cap = root.find(".//*[@id='right-end']")
        original = cap.get("d")
        cap.set("d", original.replace("521.57", "464.88"))
        data = {}
        panels, seams, _ = svg.convert_tree(root, compact=True, feedback=data)
        self.assertTrue(all(c["gap"] <= 10 for c in data["chains"]))
        for owner in ("STRIPUPPER", "STRIPLOWER"):
            panel = panels.find(f"./*[@id='PANEL_{owner}']")
            self.assertEqual(sum(bool(c) for _, _, c in svg.contour(panel)), 3)
            runs = [s.get("d").split() for s in seams if s.get("id").endswith("_" + owner)]
            endpoints = [p[1:] for run in runs for p in (run[0], run[-1])]
            self.assertTrue(all(endpoints.count(p) == 2 for p in endpoints))
        # This S3 fixture's crescent spans 422.27 SVG units.
        cap.set("d", original.replace("521.57", "422.27"))
        data = {}
        _, seams, _ = svg.convert_tree(root, compact=True, feedback=data)
        self.assertEqual(data["right_shift"], 0)
        self.assertGreater(data["inset"], 0)
        pairs = defaultdict(set)
        for seam in seams:
            number, owner = seam.get("id").split("_")
            pairs[number].add(owner)
        self.assertEqual([p for p in pairs.values() if "RIGHTEND2" in p and
                          ("RIGHTEND1" in p or any(k.startswith("STRIP") for k in p))],
                         [{"RIGHTEND1", "RIGHTEND2"}])
        cap.set("d", original.replace("521.57", "400.00"))
        with self.assertRaisesRegex(ValueError, "Cannot fit rounded strip"):
            svg.convert_tree(root)

    def test_crescent_closing_drift_matches_clean_output(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        clean = ET.tostring(svg.convert_tree(root))
        inserts = [e for e in root.iter() if e.get("d", "").endswith("v411.02Z")
                   and "42.52" in e.get("d")]
        self.assertEqual(len(inserts), 2)
        for el, length in zip(inserts, ("411.01", "411.03")):
            el.set("d", el.get("d").replace("411.02Z", length + "Z"))
        self.assertEqual(ET.tostring(svg.convert_tree(root)), clean)

    def test_crescent_tolerance_in_millimetres(self):
        from scripts.illustrator.reconstructed_seams import check_seam_lengths

        check_seam_lengths(1400, 1410, True)
        check_seam_lengths(1410.001, 1400, False)
        with self.assertRaisesRegex(ValueError, "maximum 10 mm"):
            check_seam_lengths(1410.001, 1400, True)

        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        center = root.find(".//*[@id='center']")
        original = center.get("d")
        # The center meets the straight chord on this pattern.
        center.set("d", original.replace("411.02", "408.22"))
        svg.convert_tree(root)
        center.set("d", original.replace("411.02", "408.12"))
        with self.assertRaisesRegex(ValueError, "maximum 10 mm"):
            svg.convert_tree(root)

    def test_crescent_between_strip_ends(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        _, seams, _ = svg.convert_tree(root, compact=True)
        pairs = defaultdict(dict)
        for seam in seams:
            number, owner = seam.get("id").split("_")
            pairs[number][owner] = seam.get("d").split()
        chord, = [p for p in pairs.values() if set(p) == {"CENTER", "RIGHTEND1"}]
        self.assertEqual(len({pt[1:].split(",")[0] for pt in chord["RIGHTEND1"]}), 1)
        sections = []
        for owner in ("STRIPUPPER", "RIGHTEND1", "STRIPLOWER"):
            pair, = [p for p in pairs.values() if set(p) == {owner, "RIGHTEND2"}]
            self.assertEqual(len(pair[owner]), len(pair["RIGHTEND2"]))
            sections.append(pair["RIGHTEND2"])
        for a, b in zip(sections, sections[1:]):
            self.assertEqual(a[-1][1:], b[0][1:])

    def test_full_width_crescent_includes_strip_ends_on_chord(self):
        root = ET.parse(ROOT / "SVG/归档/AI/改1/S3_HAIL-拼片.svg").getroot()
        insert = next(p for p in root.iter() if p.get("d", "").startswith("M2230.97,"))
        insert.set("d", "M2230.97,1257.17s42.52-120,42.52-255.12,-42.52-255.12,-42.52-255.12v510.24Z")
        _, seams, _ = svg.convert_tree(root, compact=True)
        pairs = defaultdict(set)
        for seam in seams:
            number, owner = seam.get("id").split("_")
            pairs[number].add(owner)
        self.assertEqual([p - {"RIGHTEND1"} for p in pairs.values() if "RIGHTEND1" in p],
                         [{"STRIPUPPER"}, {"CENTER"}, {"STRIPLOWER"}, {"RIGHTEND2"}])
        cap = root.find(".//*[@id='right-end']")
        cap.set("d", cap.get("d").replace("521.57", "500.00"))
        with self.assertRaisesRegex(ValueError, "crescent"):
            svg.convert_tree(root)

    def test_pickup_overlay_and_mirrored_strips(self):
        self.check_overlay("PKXL_HAIL", 946.39 * 10000 / 2834.65)  # base in archive viewBox units

    def test_offset_overlay_with_short_closing_segment(self):
        self.check_overlay("4L-0_HAILai", 2596.55)

    def test_offset_overlay_with_sloping_base(self):
        root = ET.parse(ROOT / "SVG/归档/AI/test/5XL_HAIL-拼片.svg").getroot()
        panels, seams, hems = svg.convert_tree(root, compact=True)
        self.assertEqual([len(panels), len(seams), len(hems)], [10, 46, 4])
        pairs = defaultdict(dict)
        for seam in seams:
            number, owner = seam.get("id").split("_")
            pairs[number][owner] = seam.get("d")
        for side, rise in (("UPPER", -7.97), ("LOWER", 7.97)):
            white, grey = side + "WHITE", side + "GREY"
            body = svg.contour(panels.find(f"./*[@id='PANEL_{white}']"))
            patch = svg.contour(panels.find(f"./*[@id='PANEL_{grey}']"))
            right, left, _ = patch[-1]
            self.assertAlmostEqual(right[1] - left[1], rise, delta=0.01)
            # A 0.01-unit Illustrator rounding step is about 0.035 mm.
            self.assertAlmostEqual(right[0] - left[0], 4019.76, delta=0.05)
            self.assertIn((left, right, None), body)
            joint, = [pair for pair in pairs.values() if set(pair) == {white, grey}]
            self.assertEqual(joint[white], joint[grey])

    def check_overlay(self, name, seam_mm):
        root = ET.parse(ROOT / "SVG/归档/AI/test" / f"{name}-拼片.svg").getroot()
        panels, seams, hems = svg.convert_tree(root, compact=True)
        self.assertEqual([len(panels), len(seams), len(hems)], [11, 52, 4])
        by_name = {p.get("id")[6:]: p for p in panels}
        pairs = defaultdict(dict)
        for seam in seams:
            number, owner = seam.get("id").split("_")
            pairs[number][owner] = seam.get("d")
        self.assertTrue(all(len(pair) == 2 for pair in pairs.values()))
        for side, sign in (("UPPER", 1), ("LOWER", -1)):
            white, grey = side + "WHITE", side + "GREY"
            self.assertEqual(by_name[white].get("data-fabric"), "soft")
            self.assertEqual(by_name[grey].get("data-fabric"), "firm")
            a, b, _ = svg.contour(by_name[grey])[-1]
            self.assertAlmostEqual(a[0] - b[0], seam_mm, delta=0.05)
            self.assertEqual(a[1], b[1])
            self.assertIn((b, a, None), svg.contour(by_name[white]))
            for name, direction in ((white, -sign), (grey, sign)):
                for p, q, controls in svg.contour(by_name[name]):
                    for point in (p, q, *(controls or ())):
                        self.assertGreaterEqual(direction * (point[1] - a[1]), 0)
            joint, = [pair for pair in pairs.values() if set(pair) == {white, grey}]
            self.assertEqual(joint[white], joint[grey])
            for suffix, end in (("", "RIGHTEND"), ("2", "LEFTEND")):
                strip = "STRIP" + side + suffix
                neighbors = {other for pair in pairs.values() if strip in pair
                             for other in pair if other != strip}
                self.assertTrue({"CENTER", end, white} <= neighbors)

    def test_seven_piece_pickup_without_end_caps(self):
        from scripts.illustrator.ai_sewing import check_rings
        source = ROOT / "SVG/原始版型/皮卡/PK-XXL-680_1219-画板 5.svg"
        for front in ("left", "right"):
            data = {}
            with patch("scripts.illustrator.ai_sewing.convert_svg") as remote:
                g = svg.convert_tree(ET.parse(source).getroot(), front=front,
                                     feedback=data, ai_model="mock")
                remote.assert_not_called()
            check_rings(g)
            panels, seams, hems = g
            self.assertEqual([len(group) for group in g], [7, 20, 8])
            self.assertEqual(len(data["moved_strips"]), 2)
            self.assertTrue(all(c["gap"] < 10 for c in data["chains"]))
            neighbors = defaultdict(set)
            for a, b in zip(seams[::2], seams[1::2]):
                self.assertEqual(len(a.get("d").split()), len(b.get("d").split()))
                x,y = [el.get("id").split("_")[1] for el in (a,b)]
                neighbors[x].add(y)
                neighbors[y].add(x)
            for side in ("UPPER", "LOWER"):
                strip = "STRIP" + side
                self.assertEqual(neighbors[side+"WHITE"], {"CENTER", strip, strip+"2"})
                end = hems.find("./*[@id='HEM_TOP_FRONT_" + side + "']")
                self.assertEqual(end.get("data-panel"), strip + ("2" if front == "left" else ""))

    def test_pickup_translates_both_left_inserts_with_center(self):
        from scripts.illustrator import reconstructed_seams
        for name, sign in (("改1/P0_HAIL-test", 1), ("test/PKXXL-645_HAIL", -1)):
            with self.subTest(name=name):
                root = ET.parse(ROOT / f"SVG/归档/AI/{name}-拼片.svg").getroot()
                if sign > 0:
                    # The updated P0 is already balanced. Add 10 drawing
                    # units to its left span, translating the attached strips.
                    center = root.find(".//{*}rect")
                    center.set("x", str(float(center.get("x"))-10))
                    center.set("width", str(float(center.get("width"))+10))
                    for strip in root.findall(".//{*}path"):
                        if strip.get("d").startswith("M1314.71,"):
                            strip.set("transform","translate(-10,0)")
                source = ET.tostring(root)
                with patch.object(reconstructed_seams, "fit_center", return_value=0):
                    original = svg.convert_tree(root)
                data = {}
                adjusted = svg.convert_tree(root, feedback=data)
                self.assertEqual(ET.tostring(root), source)
                dx = data["inset"]
                self.assertGreater(dx * sign, 0)
                self.assertEqual(set(data["moved_strips"]), {"strip-upper-2", "strip-lower-2"})
                old = {el.get("id"): el for el in original[0]}
                panels = {el.get("id"): el for el in adjusted[0]}
                for key, panel in panels.items():
                    if key in ("PANEL_STRIPUPPER2", "PANEL_STRIPLOWER2"):
                        for a, b in zip(svg.contour(old[key]), svg.contour(panel), strict=True):
                            for (x, y), (xx, yy) in zip((*a[:2], *(a[2] or ())),
                                                       (*b[:2], *(b[2] or ())), strict=True):
                                self.assertAlmostEqual(xx-x, dx, places=4)
                                self.assertEqual(yy, y)
                    elif key != "PANEL_CENTER":
                        self.assertEqual(panel.get("d"), old[key].get("d"))
                top = svg.contour(panels["PANEL_CENTER"])[0]
                prior = svg.contour(old["PANEL_CENTER"])[0]
                self.assertAlmostEqual(top[0][0]-prior[0][0], dx, places=4)
                self.assertEqual(top[1], prior[1])
                for c in data["chains"]:
                    if c["side"]:
                        self.assertLess(c["gap"], 0.1)
                for seam in adjusted[1]:
                    owner = seam.get("id").split("_")[1]
                    if owner in ("STRIPUPPER2", "STRIPLOWER2"):
                        strip = svg.contour(panels["PANEL_" + owner])
                        lo, hi = sorted((strip[-1][0][0], strip[-1][1][0]))
                        for token in seam.get("d").split():
                            x = float(token[1:].split(",")[0])
                            self.assertTrue(lo-0.01 <= x <= hi+0.01)

    def test_center_slide_matches_both_flanks(self):
        from math import dist
        root = ET.parse(ROOT / "SVG/归档/AI/改1/Y2_HAIL-test-拼片.svg").getroot()
        # Make the rectangle longer in memory even when the production
        # drawing has already been shortened to match the flanks.
        center = root.find(".//*[@id='center']")
        (x, y), (right_x, _), _ = svg.contour(center)[0]
        height = svg.contour(center)[1][1][1] - y
        center.set("d", f"M{x-100},{y}H{right_x}v{height}H{x-100}Z")
        source = ET.tostring(root)
        feedback = {}
        panels, seams, _ = svg.convert_tree(root, compact=True, feedback=feedback)
        self.assertEqual(ET.tostring(root), source)
        panel = panels.find("./*[@id='PANEL_CENTER']")
        inset = float(panel.get("data-left-inset-mm"))
        self.assertGreater(inset, 0)
        self.assertAlmostEqual(inset, feedback["inset"], places=5)
        top, right, bottom, left = svg.contour(panel)
        scale = 10000 / 2834.65
        self.assertAlmostEqual(right[0][0], right_x * scale, delta=0.001)
        self.assertAlmostEqual(top[0][0], (x-100) * scale + inset, delta=0.001)

        def points(el):
            return [tuple(map(float, p[1:].split(","))) for p in el.get("d").split()]

        join = seams.find("./*[@id='S004_CENTER']")
        self.assertEqual([points(join)[0], points(join)[-1]], [top[0], bottom[1]])
        for side in ("UPPER", "LOWER"):
            red = green = 0
            for a, b in zip(seams[::2], seams[1::2]):
                if b.get("id").split("_")[1] in (side + "WHITE", side + "GREY") and not (
                        a.get("id").endswith(side + "WHITE")):
                    u, v = points(a), points(b)
                    red += sum(map(dist, u, u[1:]))
                    green += sum(map(dist, v, v[1:]))
            self.assertAlmostEqual(red, 6462.4, delta=1)
            self.assertAlmostEqual(red, green, delta=1)

    def test_center_slide_extends_left_and_reports_positive_distance(self):
        from scripts.illustrator.sewing_feedback import summarize, dialog_summary
        root = ET.parse(ROOT / "SVG/归档/AI/test/3XL-520_HAIL-拼片.svg").getroot()
        original = ET.tostring(root)
        data = {}
        panels, seams, _ = svg.convert_tree(root, feedback=data)
        self.assertEqual(original, ET.tostring(root))
        self.assertAlmostEqual(data["inset"], -49.68, delta=0.01)
        panel = panels.find("./*[@id='PANEL_CENTER']")
        top, right, bottom, left = svg.contour(panel)
        self.assertAlmostEqual(right[0][0] - top[0][0],
                               data["original"] - data["inset"], places=4)
        join, = [el for el in seams if el.get("id").endswith("_CENTER")
                 and el.get("d").split()[0] == "M" + panel.get("d").split()[0][1:]
                 and el.get("d").split()[-1][1:] == panel.get("d").split()[3][1:]]
        self.assertGreater(len(join.get("d").split()), 2)
        with tempfile.TemporaryDirectory() as tmp:
            summary = summarize(data, seams, Path(tmp) / "result.svg")
            self.assertIn("左移扩展 49.68 mm", summary)
            self.assertIn("左移扩展 49.68 mm", dialog_summary(data))
            self.assertFalse(data["warnings"])
            for chain in data["chains"]:
                if chain["side"]:
                    self.assertLess(chain["gap"], 0.01)
                    self.assertLess(chain["svg_gap"], 1)

    def test_center_slide_limits(self):
        from scripts.illustrator.reconstructed_seams import Run, fit_center
        def sides(a, b):
            return [([Run("CENTER", [(0, y), (100, y)])],
                     [Run("SIDE", [(0, y), (length, y)])])
                    for y, length in enumerate((a, b))]
        self.assertEqual(fit_center(sides(100, 100), []), 0)
        center = [None] * 3 + [Run("CENTER", [(0, 0), (0, 1)])]
        extended = sides(109, 111)
        self.assertEqual(fit_center(extended, center), -10)
        self.assertEqual(center[3].points, [(-10, 0), (-10, 1)])
        for roof, _ in extended:
            self.assertEqual(roof[0].length, 110)
            self.assertEqual(roof[0].points[-1][0], 100)
        with self.assertRaisesRegex(ValueError, "both sides"):
            fit_center(sides(120, 80), center)
        with self.assertRaisesRegex(ValueError, "both sides"):
            fit_center(sides(50, 90), [])
        center = [None] * 3 + [Run("CENTER", [(0, 0), (0, 1)])]
        self.assertEqual(fit_center(sides(75, 85), center), 20)
        self.assertEqual(center[3].points, [(20, 0), (20, 1)])

    def test_relative_end_panel_with_tiny_closing_segment(self):
        root = ET.parse(ROOT / "SVG/归档/AI/test/YXXL-525_HAIL-拼片.svg").getroot()
        panel = root.find(".//*[@id='left-end-2']")
        panel.set("d", "M395.48,734.77l123.95,26.72v478.9l-123.95,28.86Z")
        expected = ET.tostring(svg.convert_tree(root))
        prefix = "M395.48,734.77l123.95,26.72v478.9l-123.95,28.86"
        for closing in ("v-534.49Z", "l0.02,-534.50Z"):
            with self.subTest(closing=closing):
                panel.set("d", prefix + closing)
                self.assertEqual(ET.tostring(svg.convert_tree(root)), expected)

        from scripts.illustrator.reconstructed_layout import identify
        panel.set("d", prefix + "l0.1,-534.58Z")
        pieces, _ = identify(root, svg.drawing_contour_reader(root))
        self.assertEqual(len(pieces["left-end-2"]), 5)

    def test_curved_end_with_vertical_closing_backtrack(self):
        root, panel = self.curved_end_fixture()
        original = panel.get("d")
        panel.set("d", original.removesuffix("v402.52Z") + "Z")
        expected = ET.tostring(svg.convert_tree(root, compact=True))
        panel.set("d", original)
        self.assertEqual(ET.tostring(svg.convert_tree(root, compact=True)), expected)
        panel.set("d", original.replace("v402.52Z", "v402.62Z"))
        with self.assertRaisesRegex(ValueError, "two vertical sides"):
            svg.convert_tree(root, compact=True)

    def test_reconstructed_absolute_units_and_layer_scope(self):
        root = ET.parse(ROOT / "SVG/归档/AI/test/YXXL-525_HAIL-拼片.svg").getroot()
        reference = ET.tostring(svg.convert_tree(root))
        root.set("width", "1000cm")
        root.set("height", "707cm")
        # This export has no layer, so explicitly put the artwork in one.
        layer = ET.Element(f"{{{svg.SVG}}}g", id="Pattern-pieces")
        layer.extend(root)
        root[:] = [layer]
        ET.SubElement(root, f"{{{svg.SVG}}}rect", width="3000", height="300")
        self.assertEqual(ET.tostring(svg.convert_tree(root)), reference)

    def test_already_split_sides_without_layer(self):
        root = ET.parse(ROOT / "SVG/归档/AI/test/YXL_HAIL-拼片.svg").getroot()
        self.assertEqual([len(g) for g in svg.convert_tree(root)], [10, 46, 4])

    def test_strip_join_exported_as_smooth_cubic(self):
        root = ET.parse(ROOT / "SVG/归档/AI/test/YXL_HAIL-拼片.svg").getroot()
        strip = root.find(".//*[@id='strip-lower']")
        outline = "M1644.04,1198.9c52.18,22.45,190.65,51.02,226.77,51.02h340.16v-51.02"
        strip.set("d", outline + "h-566.93Z")
        expected = ET.tostring(svg.convert_tree(root))
        strip.set("d", outline + "s-566.93,0-566.93,0Z")
        self.assertEqual(ET.tostring(svg.convert_tree(root)), expected)

    def test_keep_curved_and_backtracking_cubics(self):
        from scripts.illustrator.reconstructed_layout import straight_segment

        for controls in (((2, .01), (8, 0)), ((8, 0), (2, 0)), ((2, 0), (12, 0))):
            segment = ((0, 0), (10, 0), controls)
            self.assertEqual(straight_segment(segment), segment)

    def test_twelve_panel_reconstruction(self):
        source = ROOT / "SVG/位图重建/003_成品图_1比1.svg"
        groups = svg.convert_tree(ET.parse(source).getroot())
        self.assertEqual([len(g) for g in groups], [12, 58, 4])

    def test_sewing_feedback_warnings_and_limits(self):
        from scripts.illustrator.sewing_feedback import dialog_summary, summarize
        with tempfile.TemporaryDirectory() as temp:
            for name, warning in (("改1/S3_HAIL-test", False), ("test/PKL_HAIL", True)):
                data = {}
                path = svg.convert_file(ROOT / f"SVG/归档/AI/{name}-拼片.svg",
                                        Path(temp) / "test.svg", feedback=data)
                seams = ET.parse(path).getroot()[1]
                summary = summarize(data, seams, path)
                self.assertEqual(bool(data["warnings"]), warning)
                self.assertEqual(len(data["pairs"]), len(seams)//2)
                html = Path(data["report"]).read_text("utf8")
                self.assertIn('id="map"', html)
                self.assertIn("对比原轮廓", html)
                self.assertNotIn("<table", html)
                self.assertIn("CENTER", html)
                self.assertIn(seams[0].get("d"), html)
                if warning:
                    self.assertIn("请核对", summary)
                    brief = dialog_summary(data)
                    self.assertIn("超过 10 mm", brief)
                    self.assertEqual(len(brief.splitlines()), 2)
                else:
                    self.assertIn("月牙最大轮廓差", summary)
                    self.assertTrue(any(c["limit"] == 10 for c in data["chains"]))

    def test_export_opens_visual_report_only_on_request(self):
        source = ROOT / "SVG/归档/AI/test/YXXL-525_HAIL-拼片.svg"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.svg"
            with patch.object(sys, "argv", ["optimize_svg.py", str(source)]), \
                    patch("tkinter.filedialog.asksaveasfilename", return_value=str(output)), \
                    patch.object(svg.webbrowser, "open", return_value=True) as browser, \
                    patch.object(svg, "export_dialog", return_value=True):
                svg.main(include_svg=True, compact=True, choose_output=True)
            report = output.with_name("result_缝合报告.html")
            self.assertTrue(report.is_file())
            browser.assert_called_once_with(report.resolve().as_uri(), new=2)

    def test_adjustment_summary_uses_actual_endpoint_motion(self):
        from scripts.illustrator.sewing_feedback import adjustment_summary

        for data, expected in [
            (dict(inset=-50.9), "顶片向左移动 50.90 mm"),
            (dict(inset=12), "顶片向右移动 12.00 mm"),
            (dict(inset=0, chains=[dict(gap=50.92)]), "顶片未移动"),
            (dict(inset=-30, right_shift=10), "顶片左端向左移动 20.00 mm，右端向右移动 10.00 mm"),
        ]:
            self.assertEqual(adjustment_summary(data), "自适应调整，" + expected)

    def test_yxxl_export_dialog_feedback(self):
        source = ROOT / "SVG/归档/AI/test/YXXL-525_HAIL-拼片.svg"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.svg"
            with patch.object(sys, "argv", ["optimize_svg.py", str(source)]), \
                    patch("tkinter.filedialog.asksaveasfilename", return_value=str(output)), \
                    patch.object(svg.webbrowser, "open", side_effect=AssertionError), \
                    patch.object(svg, "export_dialog", return_value=False) as info:
                svg.main(include_svg=True, compact=True, choose_output=True)
            self.assertIn(output.name, info.call_args.args[1])
            self.assertNotIn(str(output.parent), info.call_args.args[1])
            self.assertNotIn("普通整组", info.call_args.args[1])
            self.assertLessEqual(len(info.call_args.args[1].splitlines()), 5)
            self.assertEqual("导出成功", info.call_args.args[0])
            self.assertIn("26 对缝线", info.call_args.args[1])
            self.assertTrue(output.with_name("result_缝合报告.html").is_file())
            groups = ET.parse(output).getroot()
            self.assertEqual([len(g) for g in groups], [11, 52, 4])
            pairs = defaultdict(list)
            for seam in groups[1]:
                number, owner = seam.get("id").split("_", 1)
                pairs[number].append(owner)
            self.assertTrue(all(len(set(owners)) == 2 for owners in pairs.values()))
            self.assertEqual(len(pairs), 26)

            broken = Path(directory) / "broken.svg"
            broken.write_text("<svg>", encoding="utf-8")
            with patch.object(sys, "argv", ["optimize_svg.py", str(broken)]), \
                    patch("tkinter.filedialog.asksaveasfilename", return_value=str(output)), \
                    patch.object(svg, "export_dialog", return_value=False) as error, self.assertRaises(SystemExit) as status:
                svg.main(include_svg=True, compact=True, choose_output=True)
            self.assertEqual(status.exception.code, 1)
            self.assertEqual("导出失败", error.call_args.args[0])
            self.assertIsNone(error.call_args.args[3])
            self.assertIn(broken.name, error.call_args.args[1])
            self.assertIn("no element found", error.call_args.args[1])

    def test_reconstructed_layout_without_names_or_original_winding(self):
        sources = [ROOT / "SVG/位图重建" / f"{number}_成品图_1比1.svg" for number in ("001", "003")]
        for source in sources:
            root = ET.parse(source).getroot()
            original = svg.convert_tree(root)
            container = root.find(".//*[@id='Pattern-pieces']")
            parts = list(container.iter(f"{{{svg.SVG}}}path"))
            for path in parts:
                segments = svg.contour(path)
                segments = segments[1:] + segments[:1]
                reverse = [(b, a, c[::-1] if c else None) for a, b, c in reversed(segments)]
                path.set("d", svg.path_data(reverse, True))
            for el in root.iter():
                el.attrib.pop("id", None)
                el[:] = list(reversed(el))
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "anything_sewing.svg"
                ET.ElementTree(root).write(path, encoding="utf-8")
                self.assertEqual(list(svg.batch_files(path.parent, True)), [path])
                output = svg.convert_file(path, path.with_name("converted.svg"))
                def attributes(tree):
                    return {el.get("id"): (el.get("d"), el.get("data-fabric"))
                            for el in tree.iter() if el.get("d")}
                self.assertEqual(attributes(original), attributes(ET.parse(output)))
            # Fabric follows the effective paint even if panel position is unchanged.
            center = max((p for p in parts if len(svg.contour(p)) == 4),
                         key=lambda p: max(b[0] for _,b,_ in svg.contour(p)) -
                                       min(a[0] for a,_,_ in svg.contour(p)))
            center.set("style", "fill: none")
            self.assertEqual(svg.convert_tree(root).find(".//*[@id='PANEL_CENTER']").get("data-fabric"), "soft")
            center.attrib.pop("style")
            center.set("fill", "white")
            center.set("class", "coated")
            ET.SubElement(root, f"{{{svg.SVG}}}style").text = ".coated { fill: rgb(160,161,161); }"
            self.assertEqual(svg.convert_tree(root).find(".//*[@id='PANEL_CENTER']").get("data-fabric"), "firm")

    def test_default_output_preserves_pattern_subdirectory(self):
        expected = ROOT / "SVG/缝纫版型/皮卡/PK-L_0814_sewing.svg"
        self.assertEqual(svg.default_output(ROOT / "AI/皮卡/PK-L_0814.ai"), expected)
        self.assertEqual(svg.default_output(ROOT / "SVG/原始版型/皮卡/PK-L_0814.svg"), expected)
        self.assertEqual(svg.default_output(ROOT / "sample.svg"),
                         ROOT / "SVG/缝纫版型/sample_sewing.svg")

    def test_root_optimizer_preserves_geometry_and_effective_style(self):
        source = ROOT / "SVG/示例/Dodge Challenger 495-125 (+12).svg"
        style = {"fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin"}

        def paths(root):
            return [(group.get("id"), path.get("id"), path.get("d"),
                     {key: path.get(key, group.get(key, root.get(key))) for key in style})
                    for group in root for path in group]

        with tempfile.TemporaryDirectory() as temp:
            standard = svg.convert_file(source, Path(temp) / "standard.svg")
            compact = Path(temp) / "compact.svg"
            subprocess.run([sys.executable, ROOT / "optimize_svg.py", source, "-o", compact],
                           cwd=temp, capture_output=True, check=True)
            before, after = (ET.parse(p).getroot() for p in (standard, compact))
            self.assertEqual(paths(before), paths(after))
            for key in ("viewBox", "width", "height"):
                self.assertEqual(before.get(key), after.get(key))
            self.assertLess(compact.stat().st_size, standard.stat().st_size)

    @unittest.skipUnless(os.environ.get("TEST_ILLUSTRATOR") == "1",
                         "Requires Windows Illustrator; set TEST_ILLUSTRATOR=1")
    def test_native_hail_uses_sewing_artboard(self):
        def bounds(path):
            points = [p for a, b, c in svg.contour(path) for p in (a, b, *(c or ()))]
            return [op(p[i] for p in points) for op in (min, max) for i in (0, 1)]

        for name in ("YL_HAIL", "YXL_HAIL"):
            with self.subTest(name=name):
                base = ROOT / "AI/test"
                native = svg.convert_tree(svg.read_ai(base / (name + ".ai")))
                reference = svg.convert_tree(ET.parse(base / (name + "-拼片.svg")).getroot())
                self.assertEqual([len(g) for g in native], [12, 58, 4])
                ref = {p.get("id"): p for p in reference[0]}
                for p in native[0]:
                    expected = ref[p.get("id")]
                    self.assertEqual(p.get("data-fabric"), expected.get("data-fabric"))
                    for a, b in zip(bounds(p), bounds(expected)):
                        self.assertAlmostEqual(a, b, delta=0.1)

    @unittest.skipUnless(os.environ.get("TEST_ILLUSTRATOR") == "1",
                         "Requires Windows Illustrator; set TEST_ILLUSTRATOR=1")
    def test_native_ai_hidden_panel_and_large_canvas(self):
        source = ROOT / "AI/通用/PK-L_0814.ai"
        before = source.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            output = svg.convert_file(source, Path(directory) / "output.svg")
            root = ET.parse(output).getroot()
            self.assertEqual([g.get("id") for g in root], ["PANEL", "SEAM", "HEM"])
            self.assertEqual([len(g) for g in root], [3, 4, 4])
            self.assertEqual({p.get("id") for p in root[0]},
                             {"PANEL_TOP", "PANEL_LEFT", "PANEL_RIGHT"})
            self.assertTrue(root.get("width").endswith("mm"))
            self.assertTrue(root.get("height").endswith("mm"))
            width_mm = float(root.get("width").removesuffix("mm"))
            viewbox_width = float(root.get("viewBox").split()[2])
            # Same explicit physical unit convention as the Tesla reference:
            # one Illustrator point in viewBox space is 25.4 / 72 mm, with
            # Large Canvas scaleFactor already represented by the viewport.
            self.assertAlmostEqual(width_mm / viewbox_width, 25.4 / 72 * 10)
            for panel in root[0]:
                self.assertTrue(svg.contour(panel))
            self.assertTrue(any("C" in p.get("d") for p in root[1]))
        self.assertEqual(source.read_bytes(), before)

    def test_dodge_output_is_readable_by_actual_sewing_parser(self):
        source = ROOT / "SVG/示例/Dodge Challenger 495-125 (+12).svg"
        before = source.read_bytes()
        tree = ast.parse((ROOT / "scripts/blender/002_sew_from_svg.py").read_text(encoding="utf-8"))
        names = {"_local_name", "_cubic", "_flatten_path", "_element_polyline", "_semantic_svg"}
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names
                 or isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                 and n.targets[0].id in {"_SEAM_NAME", "_PATH_TOKEN"}]
        namespace = dict(re=re, ET=ET, defaultdict=defaultdict, Vector=Vector)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "sewing_parser", "exec"), namespace)
        with tempfile.TemporaryDirectory() as directory:
            output = svg.convert_file(source, Path(directory) / "output.svg")
            panels, seams, hems, pairs = namespace["_semantic_svg"](output)
            self.assertEqual((len(panels), len(seams), len(hems), len(pairs)), (3, 4, 4, 2))
            self.assertTrue(all(points[0][0] < points[-1][0] for points in seams.values()))
            # TOP waist must survive; it cannot become a straight Tesla edge.
            self.assertGreater(max(p[1] for p in seams["S001_TOP"])
                               - min(p[1] for p in seams["S001_TOP"]), 30)
            # Default replaces an existing output; overwrite=False refuses.
            output.write_text("stale", encoding="utf-8")
            svg.convert_file(source, output)
            self.assertNotEqual(output.read_text(encoding="utf-8"), "stale")
            with self.assertRaises(FileExistsError):
                svg.convert_file(source, output, overwrite=False)
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])
        self.assertEqual(source.read_bytes(), before)

    def test_side_hem_exported_as_smooth_cubic(self):
        source = "M100 20V0s-100 0-100 0L20 30Z"
        segments = svg.parse_path(source)
        seam, hem = svg.split_panel(segments)
        self.assertEqual(hem, [segments[1]])
        self.assertEqual(len(seam), len(segments) - 1)
        for handles in ("-100 5", "-110 0"):
            with self.subTest(handles=handles), self.assertRaisesRegex(ValueError, "HEM"):
                svg.split_panel(svg.parse_path(source.replace("s-100 0", "s" + handles)))

    def test_split_top_accepts_consecutive_vertical_end_segments(self):
        source = ROOT / "SVG/示例/Dodge Challenger 495-125 (+12X2).svg"
        root = ET.parse(source).getroot()
        output = svg.convert_tree(root)
        paths = {element.get("id"): element for element in output.iter()}
        self.assertIn("HEM_TOP_FRONT", paths)
        self.assertIn("HEM_TOP_REAR", paths)
        segment_counts = [
            sum(token.isalpha() and token.upper() != "M"
                for token in svg.TOKEN.findall(element.get("d")))
            for name, element in paths.items()
            if name in {"HEM_TOP_FRONT", "HEM_TOP_REAR"}
        ]
        self.assertEqual(sorted(segment_counts), [1, 3])

    def test_anonymous_panels_are_named_by_vertical_position(self):
        root = ET.fromstring("""
            <svg xmlns="http://www.w3.org/2000/svg">
              <path d="M0 0H100L90 20H10Z"/>
              <path d="M0 40V50H100V40Z"/>
              <path d="M0 70H100L90 90H10Z"/>
            </svg>
        """)

        svg.convert_tree(root)

        self.assertEqual(
            [element.get("id") for element in root],
            ["PANEL_LEFT", "PANEL_TOP", "PANEL_RIGHT"],
        )

    def test_partially_named_panels_fill_missing_by_vertical_position(self):
        root = ET.fromstring("""
            <svg xmlns="http://www.w3.org/2000/svg">
              <path d="M0 70H100L90 90H10Z"/>
              <path d="M0 0H100L90 20H10Z"/>
              <g id="PANEL_TOP"><path d="M0 40V50H100V40Z"/></g>
            </svg>
        """)

        svg.convert_tree(root)

        self.assertEqual(
            [element.get("id") for element in root],
            ["PANEL_RIGHT", "PANEL_LEFT", "PANEL_TOP"],
        )
        self.assertIsNone(root[2][0].get("id"))

    def test_viewbox_only_svg_gets_large_canvas_millimetres(self):
        root = ET.fromstring('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2834.645669 72"/>')
        self.assertEqual(svg.physical_size(root), {"width": "10000mm", "height": "254mm"})
        self.assertEqual(svg.physical_size(root, 1)["height"], "25.4mm")
        root.set("width", "5m")
        root.set("height", "1m")
        self.assertEqual(svg.physical_size(root), {"width": "5m", "height": "1m"})

    def test_misplaced_panel_names_fall_back_to_anonymous_recognition(self):
        root = ET.fromstring("""
            <svg xmlns="http://www.w3.org/2000/svg">
              <g id="PANEL_RIGHT-2"><path d="M0 0H100L90 20H10Z"/></g>
              <path d="M0 40V50H100V40Z"/>
              <path id="PANEL_RIGHT" d="M0 70H100L90 90H10Z"/>
            </svg>
        """)

        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            svg.convert_tree(root)

        self.assertIn("Ignoring existing PANEL names", stdout.getvalue())
        self.assertIsNone(root[0].get("id"))
        self.assertEqual(
            [root[0][0].get("id"), root[1].get("id"), root[2].get("id")],
            ["PANEL_LEFT", "PANEL_TOP", "PANEL_RIGHT"],
        )

    def test_extra_duplicate_panel_name_falls_back(self):
        root = ET.fromstring("""
            <svg xmlns="http://www.w3.org/2000/svg">
              <path id="PANEL_TOP" d="M0 0H100L90 20H10Z"/>
              <path id="PANEL_LEFT" d="M0 40V50H100V40Z"/>
              <path id="PANEL_RIGHT" d="M0 70H100L90 90H10Z"/>
              <path id="PANEL_RIGHT-2" d="M0 100H100L90 120H10Z"/>
            </svg>
        """)

        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "实际找到 4 个"):
                svg.convert_tree(root)

    def test_dimensions_are_filtered_before_recognition_without_changing_source(self):
        for attr in ('id="Dimensions"', 'id="DIMENSIONS-2"', 'data-name=" Dimensions "',
                     'inkscape:label="Dimensions"'):
            with self.subTest(attr=attr):
                root = ET.fromstring(f"""
                    <svg xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape">
                      <g id="Panels">
                        <g {attr}><g><path id="PANEL_TOP" d="invalid"/></g></g>
                        <path d="M0 0H100L90 20H10Z"/>
                        <path d="M0 40V50H100V40Z"/>
                        <path d="M0 70H100L90 90H10Z"/>
                      </g>
                      <g id="Dimensions_3"><rect width="1000" height="1000"/></g>
                    </svg>""")
                before = ET.tostring(root)
                clean = ET.fromstring(before)
                clean.remove(clean[1])
                clean[0].remove(clean[0][0])
                self.assertEqual(ET.tostring(svg.convert_tree(root)), ET.tostring(svg.convert_tree(clean)))
                self.assertEqual(ET.tostring(root), before)

    def test_dimensions_excluded_from_fallback_input(self):
        root = ET.fromstring('<svg><g id="Dimensions"><path d="bad"/></g>'
                             '<g id="DimensionsPanel"><rect width="3" height="5"/></g></svg>')
        with patch("scripts.illustrator.ai_sewing.convert_svg") as fallback:
            svg.convert_tree(root, ai_model="mock")
        self.assertEqual([g.get("id") for g in fallback.call_args.args[0]], ["DimensionsPanel"])
        self.assertEqual(len(root), 2)

    def test_panel_layer_excludes_auxiliary_compound_paths_from_recognition(self):
        root = ET.fromstring("""
            <svg xmlns="http://www.w3.org/2000/svg">
              <g id="lineS">
                <path d="M0 0H1V1Z M2 2H3V3Z"/>
              </g>
              <g id="PANEL">
                <path d="M0 0H100L90 20H10Z"/>
                <path d="M0 40V50H100V40Z"/>
                <path id="PANEL_TOP" d="M0 70H100L90 90H10Z"/>
              </g>
            </svg>
        """)

        svg.assign_panel_ids_by_y(root)

        self.assertEqual(
            [element.get("id") for element in root[1]],
            ["PANEL_LEFT", "PANEL_TOP", "PANEL_RIGHT"],
        )

    def test_partial_panel_layer_can_share_outlines_with_lines(self):
        root = ET.fromstring("""
            <svg xmlns="http://www.w3.org/2000/svg">
              <g id="lineS">
                <path d="M0 0H100L90 20H10Z"/>
                <path d="M0 70H100L90 90H10Z"/>
              </g>
              <g id="PANEL"><rect id="PANEL_TOP" y="40" width="100" height="10"/></g>
            </svg>
        """)
        output = svg.convert_tree(root)
        self.assertEqual([p.get("id") for p in output[0]], ["PANEL_LEFT", "PANEL_TOP", "PANEL_RIGHT"])
        self.assertEqual([len(g) for g in output], [3, 4, 4])

    def test_smooth_curve_reflects_control_and_roundtrips(self):
        segments = svg.parse_path("M0 0 C1 0 2 1 3 1 s2 1 3 0 L0 0Z")
        self.assertEqual(segments[1], ((3., 1.), (6., 1.), ((4., 1.), (5., 2.))))
        self.assertEqual(svg.parse_path(svg.path_data(segments, True)), segments)

    def test_tesla_reference_partition_covers_exact_panel_boundary(self):
        root = ET.parse(ROOT / "SVG/示例/Tesla Model X 505-145.svg").getroot()
        output = svg.convert_tree(root)
        for element in output[0]:
            segments = svg.contour(element)
            if element.get("id") == "PANEL_TOP":
                seams, hems = svg.split_panel(segments, top=True)
                partition = sum(seams + hems, [])
            else:
                seam, hem = svg.split_panel(segments)
                partition = seam + hem
            def canonical(segment):
                reverse = (segment[1], segment[0], tuple(reversed(segment[2])) if segment[2] else None)
                return min(repr(segment), repr(reverse))
            self.assertCountEqual(map(canonical, segments), map(canonical, partition))

    def test_ambiguous_or_transformed_input_fails(self):
        with self.assertRaises(ValueError):
            svg.split_panel(svg.parse_path("M0 0H100V20H0Z"))
        root = ET.parse(ROOT / "SVG/示例/Tesla Model X 505-145.svg").getroot()
        root[0].set("transform", "scale(2)")
        with self.assertRaisesRegex(ValueError, "transforms"):
            svg.convert_tree(root)

    def test_front_can_be_reversed(self):
        root = ET.parse(ROOT / "SVG/示例/Tesla Model X 505-145.svg").getroot()
        right = svg.convert_tree(root, "right")
        left = svg.convert_tree(root, "left")
        paths = lambda output: {e.get("id"): e.get("d") for e in output.iter()}
        self.assertEqual(paths(right)["HEM_TOP_FRONT"], paths(left)["HEM_TOP_REAR"])


if __name__ == "__main__":
    unittest.main()
