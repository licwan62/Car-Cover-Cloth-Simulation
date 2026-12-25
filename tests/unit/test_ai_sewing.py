import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from scripts.illustrator import ai_sewing, generate_sewing_svg as svg
from scripts.illustrator.sewing_feedback import summarize, dialog_summary


SOURCE = Path(__file__).resolve().parents[2] / "SVG/归档/AI/改1/V3_HAIL-test-拼片.svg"
NEW = """<svg xmlns="http://www.w3.org/2000/svg" width="1400mm" height="800mm" viewBox="0 0 1400 800">
<g id="custom"><rect width="1000" height="350" y="400"/>
<rect width="500" height="250"/><rect width="500" height="250" x="600"/></g>
<text>dimensions</text><line x1="0" x2="10"/></svg>"""


def span(key, a, b):
    return dict(source=key, start=a, end=b)


def pattern(roles, seams, hems):
    return dict(decision="export", reason="按图拼合", edits=[], ignored=[],
                panels=[dict(source=i, role=role, fabric="soft", crescent=False)
                        for i, role in enumerate(roles.split(), 1)],
                seams=[dict(a=[span(*s) for s in a], b=[span(*s) for s in b]) for a,b in seams],
                hems=[dict(name=name, span=span(*s)) for name,s in hems])


def new_plan():
    plan = pattern("CENTER UPPER UPPER",
                   [([(1,0,.5)], [(2,3,2)]), ([(1,.5,1)], [(3,3,2)]), ([(2,1,2)], [(3,4,3)])],
                   [("TOP_FRONT",(1,1,2)), ("RIGHT",(1,2,3)), ("TOP_REAR",(1,3,4)),
                    ("LEFT",(2,0,1)), ("EXTRA",(2,3,4)), ("EXTRA",(3,0,1)), ("EXTRA",(3,1,2))])
    plan["ignored"] = [dict(source=4, reason="尺寸线")]
    return plan


def v3_plan():
    t = (1613.71-764.08)/1473.25
    seams = [([(10,1,2)], [(11,4,3)]), ([(11,1,2)], [(13,3,2)]),
             ([(13,5,7)], [(12,1,0)]), ([(12,4,5)], [(1,4,3)]),
             ([(9,2,3)], [(8,4,3)]), ([(1,t,1)], [(2,4,3)]),
             ([(1,3-t,2)], [(3,4,3)]), ([(2,2,3),(1,1,2),(3,3,2)], [(9,1,0),(9,6,4)])]
    for body, grey, roof in [
        (6,7,[(10,0,1),(11,0,1),(13,3,5),(12,1,4),(1,0,t),(2,0,2),(9,1,2),(8,0,1)]),
        (4,5,[(10,3,2),(11,3,2),(13,2,0),(12,8,5),(1,3,3-t),(3,0,2),(9,4,3),(8,3,2)])]:
        seams.append(([(body,3,2)], [(grey,2,3)]))
        seams.append((roof, [(body,5,3),(grey,2,0),(grey,6,3),(body,2,0),(body,9,6)]))
    return pattern("CENTER TOP TOP LOWER LOWER UPPER UPPER RIGHTEND RIGHTEND LEFTEND LEFTEND LEFTEND LEFTEND",
                   seams, [("TOP_FRONT",(8,1,2)), ("TOP_REAR",(10,4,3)), ("LEFT",(6,5,6)), ("RIGHT",(4,5,6))])


class AISeamTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(NEW)

    @patch.dict(os.environ, OPENAI_API_KEY="mock-secret")
    def test_raw_svg_with_unpaired_measurements_and_retry(self):
        with self.assertRaises(ValueError):
            svg.convert_tree(ET.fromstring(NEW))

        def respond(req, **kwargs):
            self.assertEqual(req.full_url, "https://api.openai.com/v1/responses")
            self.assertNotIn(b"mock-secret", req.data)
            body = json.loads(req.data)
            self.assertFalse(body["store"])
            self.assertTrue(body["text"]["format"]["strict"])
            data = json.loads(body["input"])
            self.assertIn('id="custom"', data["svg"])
            self.assertIn("dimensions", data["svg"])
            self.assertNotIn("draft", data)
            self.assertNotIn("edges", data)
            plan = new_plan()
            if "error" not in data:
                self.assertEqual(data["measurements_mm"]["2"],
                                 [[0,0,500,0,500], [500,0,500,250,250],
                                  [500,250,0,250,500], [0,250,0,0,250]])
                plan["seams"].pop()
            else:
                self.assertIn("图元", data["error"])
                self.assertEqual(data["measurements_mm"]["1"][0], [0,400,1000,400,1000])
                self.assertNotIn("4", data["measurements_mm"])
            part = dict(type="output_text", text=json.dumps(dict(solution=plan)))
            return io.BytesIO(json.dumps(dict(status="completed", output=[dict(type="message", content=[part])])).encode())

        feedback = {}
        with patch.object(ai_sewing, "urlopen", side_effect=respond) as api, \
             patch.object(svg, "_convert_local", side_effect=ValueError("unknown layout")), \
             patch("scripts.illustrator.reconstructed_layout.identify", side_effect=AssertionError), \
             patch("scripts.illustrator.reconstructed_seams.configure", side_effect=AssertionError):
            result = svg.convert_tree(self.root, ai_model="test", feedback=feedback)
        self.assertEqual(api.call_count, 2)
        self.assertEqual([len(g) for g in result], [3,6,7])
        joint = feedback["chains"][2]
        self.assertEqual((joint["start_gap"], joint["end_gap"]), (100, 100))
        self.assertGreater(joint["opposite"], 200)
        with tempfile.TemporaryDirectory() as folder:
            self.assertIn("按图拼合", summarize(feedback, result[1], Path(folder)/"test.svg"))
            self.assertIn("AI 识别", dialog_summary(feedback))

    def test_v3_direct_source(self):
        with patch.object(ai_sewing, "request_plan", return_value=v3_plan()) as api:
            root = ET.parse(SOURCE).getroot()
            result = ai_sewing.convert_svg(root, "right", "test", None, svg.drawing_contour_reader,
                                           lambda: svg.svg_writer(root, 10, True))
        self.assertIn('data-source="12"', api.call_args.args[0]["svg"])
        self.assertEqual([len(g) for g in result], [13,64,4])

    def test_v3_order_rechecks_keep_and_balances_from_original_svg(self):
        order = dict(
            spine=[10,11,13,12,1,9,8], center=1, firm=[1,2,3,5,7], ignored=[],
            upper=dict(flank=[6,7], left_strip=None, right_strip=2),
            lower=dict(flank=[4,5], left_strip=None, right_strip=3),
            fit="keep", reason="按端点邻接拼接")
        root = ET.parse(SOURCE).getroot()
        info = {}
        with patch.object(ai_sewing, "request_plan", side_effect=[order, dict(order,fit="balance")]) as api, \
             patch("scripts.illustrator.reconstructed_layout.identify", side_effect=AssertionError), \
             patch("scripts.illustrator.reconstructed_seams.configure", side_effect=AssertionError):
            result = ai_sewing.convert_svg(root, "right", "test", info, svg.drawing_contour_reader,
                                           lambda: svg.svg_writer(root, 10, True))
        self.assertEqual([len(g) for g in result], [13,64,4])
        self.assertIn("上侧",api.call_args.args[0]["error"])
        self.assertIn("下侧",api.call_args.args[0]["error"])
        edit, = info["ai_plan"]["edits"]
        self.assertAlmostEqual(edit["dx"], 17.25, places=2)
        self.assertAlmostEqual(edit["dx"] + edit["width_change"], 0)
        self.assertEqual(len(info["chains"]), 12)
        self.assertTrue(all(c["start_gap"]+c["end_gap"] < c["opposite"] for c in info["chains"]))
        self.assertLess(max(c["gap"] for c in info["chains"] if c["side"]), .2)

    def test_local_success_skips_prompt_and_api(self):
        root = ET.parse(SOURCE).getroot()
        feedback = {}
        with patch.object(ai_sewing, "request_plan") as api, patch("tkinter.messagebox.askyesno") as ask:
            result = svg.convert_tree(root, ai_model="test", confirm_ai=ask, feedback=feedback)
        api.assert_not_called()
        ask.assert_not_called()
        self.assertNotIn("ai_plan", feedback)
        self.assertEqual(ET.tostring(result), ET.tostring(svg.convert_tree(root)))

    def test_declined_fallback_never_sends(self):
        with patch.object(ai_sewing, "request_plan") as api:
            with self.assertRaises(ValueError):
                svg.convert_tree(self.root, ai_model="test", confirm_ai=lambda error: False)
        api.assert_not_called()

    def test_interactive_fallback_requests_consent_before_api(self):
        with tempfile.TemporaryDirectory() as folder:
            src, dst = Path(folder) / "input.svg", Path(folder) / "output.svg"
            src.write_text(NEW, encoding="utf8")
            with patch("sys.argv", ["optimize_svg.py", str(src)]), \
                    patch("tkinter.filedialog.asksaveasfilename", return_value=str(dst)), \
                    patch("tkinter.messagebox.askyesno", return_value=True) as ask, \
                    patch.object(svg, "export_dialog", return_value=False), \
                    patch.object(ai_sewing, "request_plan", return_value=new_plan()) as api:
                svg.main(include_svg=True, compact=True, choose_output=True)
                ask.assert_called_once()
                self.assertEqual(ask.call_args.kwargs["default"], "no")
                self.assertIn(src.name, ask.call_args.args[1])
                api.assert_called_once()
                self.assertTrue(dst.is_file())

    def test_editor_available_after_refusal_or_api_failure(self):
        for consent in (False, True):
            with patch.object(svg, "pattern_graph") as make_graph, \
                    patch.object(ai_sewing, "request_plan", side_effect=ValueError("offline")) as api:
                graph = make_graph.return_value
                graph.path.is_file.return_value = False
                graph.solve.side_effect = ValueError("unresolved")
                graph.compile.return_value = ET.Element("svg")
                reasons = []
                svg.convert_tree(self.root, ai_model="test", confirm_ai=lambda _: consent,
                                 editor=lambda g, reason: reasons.append(reason))
                self.assertEqual(api.call_count, int(consent))
                self.assertEqual(len(reasons), 1)
                self.assertEqual("offline" in reasons[0], consent)

    def test_adjust_any_panel(self):
        plan = new_plan()
        plan["edits"] = [dict(source=2, dx=10, dy=0, width_change=20, height_change=0)]
        with patch.object(ai_sewing, "request_plan", return_value=plan):
            result = svg.convert_tree(self.root, ai_model="test")
        self.assertIn("M10,0 L530,0", result[0][1].get("d"))

    def test_retry_reports_all_missing_edges_and_twists(self):
        plan = new_plan()
        plan["seams"][0]["b"] = [span(2,2,3)]
        plan["seams"].pop()
        with patch.object(ai_sewing, "request_plan", side_effect=[plan, new_plan()]) as api:
            svg.convert_tree(self.root, ai_model="test")
        issues = api.call_args.args[0]["error"]
        for issue in ("走向冲突", "图元 2 遗漏", "图元 3 遗漏"):
            self.assertIn(issue, issues)

    def test_invalid_plan_preserves_destination(self):
        for change in ("duplicate", "overlap", "oversize", "review"):
            plan = new_plan()
            if change == "duplicate":
                plan["panels"].append(plan["panels"][0])
            elif change == "overlap":
                plan["seams"][0]["a"][0]["end"] = .6
            elif change == "oversize":
                plan["edits"] = [dict(source=2, dx=0, dy=0, width_change=200, height_change=0)]
            else:
                plan["decision"] = "review"
            with self.subTest(change=change), tempfile.TemporaryDirectory() as folder:
                source = Path(folder)/"new.svg"
                source.write_text(NEW)
                target = Path(folder)/"old.svg"
                target.write_bytes(b"existing")
                with patch.object(ai_sewing, "request_plan", return_value=plan) as api:
                    with self.assertRaises(ValueError):
                        svg.convert_file(source, target, ai_model="test")
                self.assertEqual(api.call_count, 1 if change=="review" else 2)
                self.assertEqual(target.read_bytes(), b"existing")

    @patch("scripts.illustrator.ai_sewing.api_key", return_value="")
    def test_no_key_or_local_mode_never_sends(self, _key):
        with patch.object(ai_sewing, "urlopen") as api:
            svg.convert_tree(ET.parse(SOURCE).getroot())
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                svg.convert_tree(self.root, ai_model="test")
            api.assert_not_called()
