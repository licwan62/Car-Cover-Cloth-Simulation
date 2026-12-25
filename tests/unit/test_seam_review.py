"""Guided seam confirmation, including a composite arc and two strip ends."""

import tkinter as tk
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from scripts.illustrator.ai_sewing import check_rings
from scripts.illustrator.generate_sewing_svg import pattern_graph
from scripts.illustrator.pair_editor import Editor
from scripts.illustrator.seam_review import available, review_plan, review_reason


def example():
    return ET.fromstring("""
    <svg width="6000mm" height="4000mm" viewBox="0 0 6000 4000">
      <rect x="500" y="1500" width="400" height="1000"/>
      <rect x="1000" y="1500" width="4000" height="1000"/>
      <rect x="800" y="500" width="4400" height="200"/>
      <rect x="800" y="3200" width="4400" height="200"/>
      <path d="M3500 1500 L4300 1300 L5000 1300 L5000 1500 Z"/>
      <path d="M3500 2500 L5000 2500 L5000 2700 L4300 2700 Z"/>
      <path d="M5100 1500 C5200 1600 5250 1800 5250 2000 C5250 2200 5200 2400 5100 2500 Z"/>
      <rect x="5400" y="1300" width="400" height="1400"/>
    </svg>""")


class ReviewTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.g = pattern_graph(example(), compact=True)
        self.g.path = Path(tmp.name) / "rule.json"

    def editor(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        self.addCleanup(root.destroy)
        return Editor(root, self.g, "test.svg", "")

    def test_tapered_end_keeps_shoulders_on_side_seams(self):
        root = example()
        root[0] = ET.fromstring(
            '<path d="M500 1300 L830 1470 L900 1500 V2500 L830 2530 L500 2700 Z"/>'
        )
        g = pattern_graph(root, compact=True)
        plan, _ = review_plan(g, use_saved=False)
        join = next(
            pair for pair in plan["seams"]
            if len(pair["a"]) == len(pair["b"]) == 1
            and pair["a"][0]["source"] == 1
        )
        self.assertAlmostEqual(g.total(join["a"]), 1000)
        self.assertAlmostEqual(g.total(join["b"]), 1000)
        self.assertFalse(list(g.remaining(plan)))

    def test_relative_ease_requires_complete_correctly_oriented_flank(self):
        g = mock.Mock()
        a = dict(source=1)
        b = dict(source=2)
        pair = dict(a=[a], b=[b])
        state = dict(panels=[
            dict(source=1, role="CENTER", crescent=False),
            dict(source=2, role="LOWER", crescent=False),
        ])
        g.total.side_effect = lambda chain: 7078.19 if chain == [a] else 7128.20
        g.points.return_value = [(0, 0), (7000, 0)]
        self.assertEqual(review_reason(g, state, pair), "")
        self.assertEqual(review_reason(g, state, pair, partial=True), "核对长度")
        state["panels"][1]["role"] = "RIGHTEND"
        self.assertEqual(review_reason(g, state, pair), "核对长度")
        state["panels"][1]["role"] = "UPPER"
        g.points.side_effect = lambda s: [(0, 0), (7000, 0)][::1 if s == a else -1]
        self.assertEqual(review_reason(g, state, pair), "核对方向")
        g.points.side_effect = None
        g.total.side_effect = lambda chain: 7000 if chain == [a] else 7128
        self.assertEqual(review_reason(g, state, pair), "核对长度")
        state["panels"][1]["crescent"] = True
        self.assertEqual(review_reason(g, state, pair), "长度超限")

    def test_suggestions_are_provisional(self):
        plan, _ = review_plan(self.g)
        self.assertEqual(len(plan["seams"]), 7)
        self.assertEqual(len(plan["hems"]), 4)
        self.assertFalse(list(self.g.remaining(plan)))
        self.assertNotIn("cap_ratios", plan)
        self.assertFalse(self.g.path.exists())
        with self.assertRaisesRegex(ValueError, "crescent"):
            self.g.compile(plan)
        # A manually consumed portion invalidates the entire overlapping suggestion.
        first = plan["seams"][0]
        part = dict(first["a"][0])
        part["end"] = (part["start"] + part["end"]) / 2
        state = {"panels": plan["panels"], "seams": [], "hems": [{"span": part}]}
        self.assertFalse(available(first, list(self.g.remaining(state))))

    def test_clean_plan_is_ready_but_not_saved(self):
        root = example()
        for shape in list(root)[2:]:
            root.remove(shape)
        root[1].set("x", "900")
        path = self.g.path
        self.g = pattern_graph(root)
        self.g.path = path
        e = self.editor()
        self.assertTrue(e.ready)
        self.assertFalse(e.pending)
        self.assertFalse(path.exists())
        self.assertEqual(e.primary["text"], "保存规则并导出")
        pair = e.state["seams"][0]
        reversed_edge = dict(pair["b"][0])
        reversed_edge["start"], reversed_edge["end"] = (
            reversed_edge["end"],
            reversed_edge["start"],
        )
        self.assertEqual(
            review_reason(e.g, e.state, dict(pair, b=[reversed_edge])), "核对方向"
        )
        e.review_all()
        self.assertFalse(e.ready)
        e.undo()
        self.assertTrue(e.ready)
        self.assertTrue(e.quick)

    def test_quick_mode_keeps_only_exceptions(self):
        e = self.editor()
        self.assertTrue(e.quick)
        self.assertEqual(len(e.state["hems"]), 4)
        self.assertTrue(e.state["seams"])
        self.assertTrue(e.pending)
        self.assertTrue(all(review_reason(e.g, e.state, p) for p in e.pending))
        self.assertFalse(any(review_reason(e.g, e.state, p) for p in e.state["seams"]))

    def test_review_edit_defer_and_undo(self):
        e = self.editor()
        e.review_all()
        self.assertFalse(e.state["seams"])
        first = e.pending[0]
        e.defer()
        self.assertEqual(first, e.pending[-1])
        e.undo()
        e.modify_current()
        e.replace_side(1)
        self.assertEqual(e.chains, [first["a"], []])
        e.undo()
        e.join()
        self.assertEqual(e.state["seams"], [first])
        e.undo()
        self.assertFalse(e.state["seams"])
        self.assertTrue(e.manual)
        e.modify_current()
        self.assertFalse(e.manual)
        self.assertEqual(e.pending[0], first)

    def test_decline_adjust_undo_save_and_reopen(self):
        e = self.editor()
        with mock.patch("tkinter.messagebox.askyesno", return_value=False) as ask:
            while e.pending and not ask.called:
                e.join()
            self.assertTrue(ask.called)
            self.assertNotIn("cap_ratios", e.state)
            ask.return_value = True
            e.join()
            self.assertIn("cap_ratios", e.state)
            self.assertNotEqual(e.g.box, self.g.box)
            e.undo()
            self.assertEqual(e.g.box, self.g.box)
            while e.pending:
                e.join()
        self.assertFalse(list(e.free()))
        self.assertEqual(len(e.state["seams"]), 7)
        self.assertEqual(len(e.state["hems"]), 4)
        self.g.save(e.state)
        reopened, _ = review_plan(self.g)
        self.assertEqual(reopened, e.state)
        check_rings(self.g.compile(reopened))
