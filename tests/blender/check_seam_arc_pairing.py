"""Regression for equal-length SVG seam boundaries with uneven mesh density."""

from pathlib import Path
import runpy

from mathutils import Vector


root = Path(__file__).resolve().parents[2]
sewing = runpy.run_path(str(root / "scripts/blender/002_sew_from_svg.py"))
# The straight side has six unit intervals. The bent side has the same
# length, with several closely spaced vertices before its long middle edge.
straight = [(i, 0) for i in range(7)]
bent = [(0, 1), (0, 1.25), (0, 1.5), (0, 2), (3, 2), (3, 3), (3, 4)]
coordinates = list(map(Vector, straight + bent))
path_a = list(range(7))
path_b = list(range(7, 14))
lengths_a, lengths_b = (
    sewing["_cumulative_lengths"](path, coordinates) for path in (path_a, path_b)
)
assert lengths_a[-1] == lengths_b[-1] == 6
pairs = list(sewing["_paired_arc_vertices"](path_a, path_b, lengths_a, lengths_b))
assert pairs == [(0, 7), (1, 10), (4, 11), (5, 12), (6, 13)], pairs
