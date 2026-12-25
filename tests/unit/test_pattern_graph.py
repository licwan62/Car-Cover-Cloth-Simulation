"""Regression tests for local geometry discovery, review and persistence."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
import xml.etree.ElementTree as ET

from scripts.illustrator import generate_sewing_svg as svg, pattern_graph as graph
from scripts.illustrator.ai_sewing import check_rings


def document(boxes):
    root = ET.Element("svg", width="5000mm", height="4000mm", viewBox="0 0 5000 4000")
    for x, y, w, h in boxes:
        ET.SubElement(root, "rect", x=str(x), y=str(y), width=str(w), height=str(h))
    return root


def complete(g, s):
    s["hems"] = [dict(name=g.hem_name(edge), span=edge) for edge in g.remaining(s)]
    return s


class PairingTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        guard = mock.patch.object(graph, "RULE_DIR", self.path / "rules")
        guard.start()
        self.addCleanup(guard.stop)

    def test_contact_graph_has_no_fixed_panel_count(self):
        for count in (2, 4, 5, 6, 8, 15, 31):
            with self.subTest(count=count):
                r = document([(i * 100, 0, 100, 150) for i in range(count)])
                g = svg.convert_tree(r)
                self.assertEqual(len(g[0]), count)
                self.assertEqual(len(g[1]), 2 * (count - 1))
                check_rings(g)

    def test_separated_row_and_ambiguous_gap(self):
        root = document([(i * 102, 0, 100, 150) for i in range(6)])
        out = svg.convert_tree(root)
        self.assertEqual(len(out[1]), 10)
        check_rings(out)
        root[-1].set("x", "800")
        with self.assertRaises(ValueError):
            svg.convert_tree(root)

    def test_split_contact_and_direction(self):
        r = document([(0, 0, 120, 200), (120, 0, 100, 80), (120, 80, 100, 120)])
        g = svg.pattern_graph(r)
        s = g.automatic()
        self.assertEqual(s["seams"][0]["a"][0]["end"], 1.4)
        check_rings(g.compile(s))
        s["seams"][0]["b"] = graph.opposite(s["seams"][0]["b"])
        with self.assertRaisesRegex(ValueError, "走向"):
            g.save(s)
        self.assertFalse(g.path.exists())

    def test_longitudinal_row_of_arbitrary_size(self):
        for n in (1, 2, 5, 12):
            length = 800 + 100 * n
            # End caps plus a main panel; side contour lengths include two returns.
            r = document(
                [(0, 250, 800, 100)]
                + [(810 + i * 110, 250, 100, 100) for i in range(n)]
                + [(0, 0, length - 200, 100), (0, 500, length - 200, 100)]
            )
            out = svg.convert_tree(r)
            self.assertEqual(len(out[0]), n + 3)
            self.assertEqual(out.get("data-pattern-analysis"), "local")
            check_rings(out)

    def test_manual_multi_panel_chain_and_replay(self):
        boxes = [(0, 0, 200, 200), (300, 0, 120, 100), (300, 150, 120, 100)]
        r = document(boxes)

        def edit(g, reason):
            s = deepcopy(g.initial)
            s["seams"] = [
                dict(a=[graph.span(1, 1, 2)], b=[graph.span(k, 4, 3) for k in (2, 3)])
            ]
            complete(g, s)
            g.save(s)
            return s

        info = {}
        out = svg.convert_tree(r, editor=edit, manual=True, feedback=info)
        self.assertEqual(info["reason"], "手动配对")
        self.assertEqual(len(out[1]), 4)
        self.assertEqual(
            out[1][0].get("d").split()[-1][1:], out[1][2].get("d").split()[0][1:]
        )
        changed = document(
            [(x * 2 + 5, y * 2 + 9, w * 2, h * 2) for x, y, w, h in reversed(boxes)]
        )
        second = svg.convert_tree(
            changed, feedback=info, editor=mock.Mock(side_effect=AssertionError)
        )
        check_rings(second)
        self.assertEqual(info["reason"], "复用本地规则")
        self.assertNotEqual(second[0][0].get("d"), out[0][0].get("d"))
        self.assertFalse(svg.pattern_graph(changed, front="left").path.exists())
        changed[0].set("width", "242")
        self.assertFalse(svg.pattern_graph(changed).path.exists())

    def test_no_ambiguous_contact_or_unverified_rule(self):
        r = document([(0, 0, 100, 100), (100, 0, 100, 100), (100, 0, 100, 100)])
        g = svg.pattern_graph(r)
        self.assertIsNone(g.automatic())
        self.assertTrue(g.ambiguous)
        g.path.parent.mkdir()
        g.path.write_text("{}", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "复核"):
            svg.convert_tree(r)

    def test_manual_cancel_preserves_destination(self):
        src = self.path / "a.svg"
        dst = self.path / "out.svg"
        ET.ElementTree(document([(0, 0, 100, 100), (1000, 0, 100, 100)])).write(src)
        dst.write_bytes(b"keep")
        with self.assertRaisesRegex(OSError, "取消"):
            svg.convert_file(src, dst, editor=mock.Mock(side_effect=OSError("取消")))
        self.assertEqual(dst.read_bytes(), b"keep")

    def test_gaps_overlap_disconnect_and_tolerance_block_save(self):
        g = svg.pattern_graph(
            document([(0, 0, 100, 100), (100, 0, 100, 100), (200, 0, 100, 100)])
        )
        s = g.automatic()
        g.save(s)
        original = g.path.read_bytes()
        for action in ("gap", "overlap", "disconnect", "length"):
            bad = deepcopy(s)
            if action == "gap":
                bad["hems"].pop()
            if action == "overlap":
                bad["hems"].append(s["hems"][0])
            if action == "disconnect":
                last = bad["seams"].pop()
                bad["hems"].extend(
                    dict(name="EXTRA", span=edge) for edge in last["a"] + last["b"]
                )
            if action == "length":
                bad["seams"][0]["b"][0]["end"] = 3.5
            with self.assertRaises(ValueError):
                g.save(bad)
            self.assertEqual(g.path.read_bytes(), original)

    def test_auto_side_for_multiple_inserts(self):
        from scripts.illustrator.pair_editor import Editor

        editor = Editor.__new__(Editor)
        editor.g = svg.pattern_graph(document([(0, 0, 300, 300), (500, 0, 100, 100),
                                               (500, 100, 100, 100), (500, 200, 100, 100)]))
        editor.chains = [[], []]
        for source, expected in ((1, 0), (2, 1), (3, 1), (4, 1)):
            self.assertEqual(editor.auto_side(source), expected)
            editor.chains[expected].append(graph.span(source, 0, 1))
            self.assertEqual(editor.auto_side(source), expected)
        self.assertEqual(list(map(editor.g.total, editor.chains)), [300, 300])

    def test_canvas_pair_undo_and_reopen(self):
        import tkinter as tk
        from scripts.illustrator.pair_editor import Editor

        try:
            window = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        window.withdraw()
        self.addCleanup(lambda: window.destroy() if not editor.result else None)
        g = svg.pattern_graph(document([(0, 0, 200, 200), (350, 0, 200, 200)]))
        editor = Editor(window, g, "sample", "")
        editor.factor = 1
        with (
            mock.patch.object(editor.canvas, "winfo_width", return_value=900),
            mock.patch.object(editor.canvas, "winfo_height", return_value=550),
        ):
            editor.draw()

            def click(x, y, button):
                x, y = editor.xy((x, y))
                editor.click(SimpleNamespace(x=x, y=y, num=button, state=0))

            click(200, 100, 1)
            click(350, 100, 3)
            expected = [list(chain) for chain in editor.chains]
            editor.clear()
            click(200, 100, 1)
            click(350, 100, 1)
            self.assertEqual(editor.chains, expected)
            click(350, 100, 1)
            self.assertEqual(editor.chains, [expected[0], []])
            click(350, 100, 1)
            editor.join()
            self.assertEqual(len(editor.state["seams"]), 1)
            editor.undo()
            self.assertEqual(len(editor.state["seams"]), 0)
            editor.join()
            with mock.patch("tkinter.messagebox.askyesno", return_value=True):
                editor.finish_hems()
            with mock.patch("tkinter.messagebox.showerror", side_effect=AssertionError):
                editor.accept()
        check_rings(g.compile(g.load()))
