"""Blender background check of drawing marks, mirroring, seam order and reloading."""

import json
import runpy
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
scripts = root / "scripts/blender"
workflow = runpy.run_path(str(scripts / "000_svg_to_cloth.py"))
art = runpy.run_path(str(scripts / "104_pattern_marks.py"))
sewing = runpy.run_path(str(scripts / "002_sew_from_svg.py"))
source = ET.parse(root / "SVG/缝纫版型/S3_HAIL-成品_sewing.svg").getroot()
defs = ET.SubElement(source, "defs", id="cc-mark-layers")
deco = ET.SubElement(defs, "g", id="Deco")
for _ in range(2):
    ET.SubElement(deco, "polygon", points="1697.92,3561 1507.394,3451 1507.394,3671")
ET.SubElement(deco, "polygon", points="1651.732,3561 1530.488,3491 1530.488,3631")
ET.SubElement(deco, "polygon", points="0,-51.96 -45,25.98 45,25.98", transform="translate(5274 5323)")
dim = ET.SubElement(defs, "g", id="Dimension")
ET.SubElement(dim, "polygon", points="0,0 10,0 5,8.66")
for x in (1697.92, 1847.92):
    ET.SubElement(dim, "line", x1=str(x), x2=str(x), y1="3580", y2="3660")
ET.SubElement(dim, "text", x="1773", y="3690").text = "15"
arc = "M-25 0C-25 -13.8 -13.8 -25 0 -25C13.8 -25 25 -13.8 25 0Z"
for x, y, sign in [(3500, 5853.47, 1), (7300, 5853.47, 1), (7285, 1216.53, -1), (4800, 4693.47, -1)]:
    ET.SubElement(
        dim, "path", d=arc, transform=f"translate({x},{y}) scale(1,{sign})", **{"stroke-width": "2.5"}
    )

layout = art["plan"](source, sewing["_semantic_svg"](None, root=source)[0], sewing)
items = layout[0]
assert len(items) == 9
assert sum(t["mirrored"] for t in items) == 3
assert {round(t["center"][0]) for t in items if t["panel"] == "PANEL_UPPERWHITE"} == {3500, 5274, 7285}
ring = next(t for t in items if t["panel"] == "PANEL_LEFTEND1")
assert abs(ring["inner"] - 140 / 220) < 0.0001 and ring["dimensions_mm"] == [150.0]
assert all(abs(t["size"] - 50) < 0.01 for t in items if t["shape"] == "semicircle")

bpy.ops.wm.read_factory_settings(use_empty=True)
with TemporaryDirectory() as directory:
    svg = Path(directory) / "S3_sewing.svg"
    ET.ElementTree(source).write(svg, encoding="utf-8")
    cloth = workflow["run_workflow"](svg)
    mesh = cloth.data
    assert len(json.loads(cloth["cc_pattern_marks"])) == 9
    original = (len(mesh.vertices), len(mesh.edges), len(mesh.polygons), len(cloth.modifiers))
    kinds = set(cloth["cc_mark_colors"].keys())
    assert "seam" in kinds and len(kinds) == 4
    assert art["apply_file"]([cloth], svg) == 9
    assert set(cloth["cc_mark_colors"].keys()) == kinds
    assert original == (len(mesh.vertices), len(mesh.edges), len(mesh.polygons), len(cloth.modifiers))
    # Verify Solid has both seam and artwork colours on the same material,
    # and the rendered shader mixes the drawing above the seam.
    found = False
    for mat in mesh.materials:
        kind = mat.get("cc_marker_kind", "")
        if not kind.startswith("deco_") or cloth["cc_mark_shapes"][kind] != "semicircle":
            continue
        tree = mat.node_tree
        shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
        mix = shader.inputs["Base Color"].links[0].from_node
        assert np.allclose(mix.inputs[7].default_value, cloth["cc_mark_colors"]["deco_00"])
        image = tree.nodes.active.image
        pixels = np.empty(len(image.pixels), dtype=np.float32)
        image.pixels.foreach_get(pixels)
        rgb = pixels.reshape(-1, 4)
        if np.any(np.all(np.isclose(rgb, cloth["cc_mark_colors"]["seam"]), axis=1)):
            assert np.any(np.all(np.isclose(rgb, art["RED"]), axis=1))
            found = True
    assert found
print("PASS artwork, measurements, partial symmetry, seamless reload and layer priority")
