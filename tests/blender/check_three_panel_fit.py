"""Blender --background --factory-startup --python tests/blender/check_three_panel_fit.py [-- input.svg]"""
from pathlib import Path
import math
import runpy
import sys

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
svg = Path(sys.argv[-1]) if "--" in sys.argv else root / "AI/export/sewing_svg/3XL_1013_sewing.svg"
workflow = runpy.run_path(str(root / "scripts/blender/000_svg_to_cloth.py"))
other = bpy.context.object
other.dimensions = (2, 5, 1.8)
other.modifiers.new("Other collision", "COLLISION")
bpy.ops.mesh.primitive_cube_add(location=(12, -7, 2))
car = bpy.context.object
car.dimensions = (2, 5, 1.8)
angle = math.radians(33)
car.rotation_euler.z = angle
bpy.context.view_layer.update()
cover = workflow["run_workflow"](svg, fast=True)
assert cover["cc_vehicle"] == car
cloth = next(m for m in cover.modifiers if m.type == "CLOTH")
assert list(cloth.collision_settings.collection.all_objects) == [car]
frame = np.array(car.rotation_euler.to_matrix())
for name, x, z in (("TOP", 0, 1.1), ("LEFT", 1.2, .98), ("RIGHT", 1.2, .98)):
    group = cover.vertex_groups["PANEL_" + name].index
    points = np.array([cover.matrix_world @ v.co - car.location for v in cover.data.vertices
                       if any(g.group == group for g in v.groups)]) @ frame
    mid = (points.min(axis=0) + points.max(axis=0)) / 2
    print(name, mid, points[:,2].max())
    assert np.allclose(abs(mid[:2]), (x, 0), atol=1e-4)
    assert abs(points[:,2].max() - z) < 1e-4
coords = np.array([cover.matrix_world @ v.co - car.location for v in cover.data.vertices]) @ frame
pairs = [tuple(e.vertices) for e in cover.data.edges if e.is_loose]
assert len(pairs) == cover["semantic_sewing_edges"] > 0
top = cover.vertex_groups["PANEL_TOP"].index
top_ids = {v.index for v in cover.data.vertices if any(m.group == top for m in v.groups)}
checked = 0
for name in ("LEFT", "RIGHT"):
    group = cover.vertex_groups["PANEL_" + name].index
    ids = {v.index for v in cover.data.vertices if any(m.group == group for m in v.groups)}
    links = [(a, b) if a in ids else (b, a) for a, b in pairs if a in ids or b in ids]
    assert links and all(b in top_ids for _, b in links)
    side, roof = coords[np.array(links).T]
    crosses = np.count_nonzero(side[:, 0] * roof[:, 0] <= 0)
    print(name, len(links), "crossing centerline:", crosses)
    assert crosses == 0
    order = np.argsort(roof[:, 1])
    assert np.all(np.diff(side[order, 1]) >= -0.001)
    checked += len(links)
assert checked == len(pairs)
print("PASS selected car, folded panels and seam alignment")
