"""Check initial placement against the side, center and strip seams."""
from pathlib import Path
import runpy

import numpy as np
import bpy
from mathutils import Matrix

root = Path(__file__).resolve().parents[2]
load = runpy.run_path(str(root / "scripts/blender/000_svg_to_cloth.py"))["_load_script"]
read = load("002_sew_from_svg.py", "_test_sewing")["_semantic_svg"]
builder = load("004_reconstructed_cloth.py", "_test_placement")
place = builder["_panel_planes"]
gap = builder["PANEL_GAP"]


def check(svg):
    panels, seams, hems, pairs = read(str(svg))
    planes, target = place(panels, hems, seams, pairs)
    assert target is None, "Run in a factory startup scene"

    def world(name):
        anchor, axes = planes[name.split("_")[1]]
        return anchor + np.asarray(seams[name])[:, :2] @ axes / 1000

    roof = planes["CENTER"][0][2]
    for prefix in ("LEFTEND", "RIGHTEND"):
        residual = distance = 0
        heights = []
        for a, b in pairs:
            if b.split("_")[1].startswith(prefix):
                a, b = b, a
            if not a.split("_")[1].startswith(prefix):
                continue
            heights.extend(world(a)[:, 2])
            if b.split("_")[1].startswith(prefix):
                continue
            edge = world(a)
            dz = edge[:, 2] - world(b)[:, 2]
            for p, q, z0, z1 in zip(edge, edge[1:], dz, dz[1:]):
                length = np.linalg.norm(q - p)
                residual += length * (z0 + z1) / 2
                distance += length
        assert distance > 0 and abs(residual / distance) < 1e-6, (svg, prefix)
        print(svg.name, prefix, "lowered (mm)", round((roof - gap - max(heights)) * 1000, 1))


files = list((root / "SVG/缝纫版型").glob("*HAIL*_sewing.svg"))
files.extend((root / "SVG/缝纫版型/位图重建").glob("*_sewing.svg"))
assert files
for path in files:
    check(path)


def check_pull():
    setup = load("003_cloth_setup.py", "_test_pull")
    pull = setup["roof_front_pull"]
    mesh = bpy.data.meshes.new("Test end weights")
    mesh.from_pydata([(0, 1, 0)] * 5 + [(0, -1, 0.3)] * 3, [], [])
    obj = bpy.data.objects.new("Test end weights", mesh)
    obj.matrix_world = Matrix.Rotation(np.pi / 2, 4, "Z")
    obj.vertex_groups.new(name="PANEL_CENTER")
    for name, ids in (("PANEL_LEFTEND1", [0, 1]), ("PANEL_LEFTEND2", [2, 3, 4]),
                      ("PANEL_RIGHTEND", [5, 6, 7]), ("HEM_TOP_FRONT", [5]),
                      ("HEM_TOP_REAR", [0])):
        obj.vertex_groups.new(name=name).add(ids, 1, "REPLACE")
    limit = setup["ROOF_FRONT_PULL_MM"] / 1000
    assert np.allclose(pull(obj), [limit, 0, 0], atol=1e-6)
    obj.vertex_groups["PANEL_LEFTEND2"].remove([4])
    assert 0 < pull(obj).length < limit
    obj.vertex_groups["HEM_TOP_FRONT"].name = "swap"
    obj.vertex_groups["HEM_TOP_REAR"].name = "HEM_TOP_FRONT"
    obj.vertex_groups["swap"].name = "HEM_TOP_REAR"
    assert pull(obj).length == 0
    bpy.data.objects.remove(obj)
    bpy.data.meshes.remove(mesh)


check_pull()
