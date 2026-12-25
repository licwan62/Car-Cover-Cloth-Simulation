"""Blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_triangle_marks.py"""

import json
import os
import runpy
import tempfile
from math import isclose, sqrt
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import bpy

preferences = tempfile.TemporaryDirectory()
os.environ["BLENDER_USER_CONFIG"] = preferences.name
scripts = Path(__file__).resolve().parents[2] / "scripts"
menu = runpy.run_path(str(scripts / "startup/car_cover_tools.py"))
script = "103_triangle_marks.py"
assert script in dict(menu["CC_MT_marks"].entries)
assert script not in dict(menu["other_scripts"]())
bpy.ops.wm.read_factory_settings(use_empty=True)


def make_cover(name):
    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    verts, faces, groups = [], [], {}
    # End caps overlap in projection. A side-panel splice slopes below the roof.
    for panel, hem, width, point in (
        ("TOP", "TOP_FRONT", 20, lambda x, z: (x-1, 0, z+0.1)),
        ("TOP", "TOP_REAR", 20, lambda x, z: (x-1, 5, z+0.4)),
        ("LEFT", "LEFT", 50, lambda y, z: (1, y, z+0.02*y)),
        ("RIGHT", "RIGHT", 50, lambda y, z: (-1, y, z+0.2)),
    ):
        start = len(verts)
        for row in range(15):
            for col in range(width + 1):
                i = len(verts)
                verts.append(point(col / 10, row / 10))
                if row and col:
                    faces.append((i-width-2, i-width-1, i, i-1))
        groups.setdefault("PANEL_" + panel, []).extend(range(start, len(verts)))
        groups["HEM_" + hem] = list(range(start, start+width+1))
        stride = width + 1
        if panel == "TOP":
            owner, seam = ("RIGHTEND1", "S031") if hem == "TOP_FRONT" else ("LEFTEND2", "S028")
            groups["PANEL_" + owner] = list(range(start, len(verts)))
            upper = list(range(len(verts) - stride, len(verts)))
            groups.setdefault("PANEL_CENTER", []).extend(upper)
            groups[seam + "_CENTER"] = groups[seam + "_" + owner] = upper
            groups[seam + "_CENTER_A"] = upper[:1]
            if hem == "TOP_FRONT":
                # A second horizontal line lower on the front is not the reference.
                lower = list(range(start + 4*stride, start + 5*stride))
                groups["PANEL_RIGHTEND2"] = groups["S002_RIGHTEND1"] = groups["S002_RIGHTEND2"] = lower
        else:
            prefix, seam = ("UPPER", "S005") if panel == "LEFT" else ("LOWER", "S017")
            split = start + 10*stride
            groups["PANEL_" + prefix + "WHITE"] = list(range(start, split + stride))
            groups["PANEL_" + prefix + "GREY"] = list(range(split, len(verts)))
            # The reference is shorter than the receiving piece and off center.
            splice = list(range(split+2, split+stride-7))
            groups[seam + "_" + prefix + "GREY"] = groups[seam + "_" + prefix + "WHITE"] = splice
            if panel == "LEFT":
                roof = list(range(len(verts) - stride, len(verts)))
                groups["S010_UPPERGREY"] = groups["S010_CENTER"] = roof
    mesh.from_pydata(verts, [], faces)
    for key, indices in groups.items():
        obj.vertex_groups.new(name=key).add(indices, 1, "REPLACE")
    obj.modifiers.new("Cloth", "CLOTH")
    obj["cc_longitudinal"] = (0.0, 1.0, 0.0)
    obj.rotation_euler.z = 0.54
    obj.location = (3.0, 8.0, 0.3)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    return obj


def check_apices(obj, kind, edge, expected):
    found = set()
    mesh = obj.data
    for loop, attr in zip(mesh.loops, mesh.attributes["cc_mark_triangle_" + kind].data):
        u, v = attr.vector
        if max(abs(u), abs(v)) > 1.01:
            continue
        x, y, z = mesh.vertices[loop.vertex_index].co
        if kind != "side":
            which, horizontal = y, x
        else:
            which, horizontal = x, y
        horizontal_tip, height = expected[which]
        assert abs(horizontal - u * edge / 2000 - horizontal_tip) < 1e-5
        assert abs(z + (1-v) * edge / (1000 * sqrt(3)) - height) < 1e-5
        found.add(which)
    assert found == set(expected)


def solid_pixel(obj, kind, v):
    material = next(m for m in obj.data.materials if m.get("cc_marker_kind") == "triangle_" + kind)
    image = material.node_tree.nodes["CC Solid View Mark"].image
    assert image.packed_file
    w, h = image.size
    index = 4 * (int((0.5 + v / 4) * h) * w + w // 2)
    return image.pixels[index]


obj = make_cover("Test")
mesh = obj.data
counts = len(mesh.vertices), len(mesh.polygons), len(obj.modifiers)
obj["cc_triangle_config"] = json.dumps({
    "top": {"height_from_hem_mm": 400, "offset_mm": 75},
    "side": {"height_from_hem_mm": 850, "distance_mm": 1900},
})
menu["run_script"](script)
assert "height_from_hem_mm" not in obj["cc_triangle_config"]
check_apices(obj, "top", 220, {0: (0, 1.35)})
check_apices(obj, "rear", 220, {5: (0, 1.7)})
check_apices(obj, "side", 90, {1: (2.5, 0.95), -1: (2.5, 1.1)})
ratio = "cc_mark_inner_scale_triangle_top"
assert isclose(obj[ratio], 1 - 80 * sqrt(3) / 220)
assert solid_pixel(obj, "top", 0) < 0.5 < solid_pixel(obj, "top", -0.4)
assert solid_pixel(obj, "rear", 0) < 0.5 < solid_pixel(obj, "rear", -0.4)
assert solid_pixel(obj, "side", 0) > 0.99
for filename in ("003_cloth_setup.py", "100_marks.py", "101_reflective_strips.py"):
    other = runpy.run_path(str(scripts / "blender" / filename))
    assert "triangle_top" in other["mark_rebuild"](obj).values()
    assert solid_pixel(obj, "top", 0) < 0.5 < solid_pixel(obj, "top", -0.4)

assert bpy.ops.cc.triangle_marks(
    front_axis="+Y", top_offset_mm=120, top_edge_mm=200, top_stroke_mm=20,
    rear_offset_mm=70, rear_seam_drop_mm=70,
    side_sides="PANEL_LEFT", side_offset_mm=735, side_seam_drop_mm=80, side_edge_mm=120,
) == {"FINISHED"}
check_apices(obj, "top", 200, {5: (-0.12, 1.65)})
check_apices(obj, "rear", 220, {0: (0.07, 1.43)})
check_apices(obj, "side", 120, {1: (1.765, 1 + 0.02 * 1.765 - 0.08)})
saved = obj["cc_triangle_config"]
assert bpy.ops.cc.triangle_marks(top_stroke_mm=75) == {"CANCELLED"}
assert bpy.ops.cc.triangle_marks(side_offset_mm=2100) == {"CANCELLED"}
assert bpy.ops.cc.triangle_marks(rear_seam_drop_mm=1500) == {"CANCELLED"}
obj.vertex_groups["S005_UPPERWHITE"].name = "missing"
assert bpy.ops.cc.triangle_marks() == {"CANCELLED"}
obj.vertex_groups["missing"].name = "S005_UPPERWHITE"
assert obj["cc_triangle_config"] == saved
assert counts == (len(mesh.vertices), len(mesh.polygons), len(obj.modifiers))
assert len(mesh.materials) == 4

# A different cloth, even one with old settings, inherits the last success.
second = make_cover("Second")
second["cc_triangle_config"] = '{"top":{"edge_mm":300}}'
menu["run_script"](script)
assert json.loads(second["cc_triangle_config"]) == json.loads(saved)
dialog = SimpleNamespace(layout=Mock())
context = SimpleNamespace(mode="OBJECT", view_layer=bpy.context.view_layer,
                          selected_objects=[second], window_manager=Mock())
operator = bpy.types.CC_OT_triangle_marks
operator.invoke(dialog, context, None)
assert dialog.top_edge_mm == 200 and dialog.top_stroke_mm == 20 and dialog.side_edge_mm == 120
assert dialog.side_offset_mm == 735 and dialog.rear_seam_drop_mm == 70
operator.draw(dialog, context)
assert dialog.layout.box.call_count == 3
dialog.top_edge_mm = 999  # cancel without executing
operator.invoke(dialog, context, None)
assert dialog.top_edge_mm == 200

menu["run_script"]("101_reflective_strips.py")
assert "cc_mark_triangle_top" in second.data.attributes
assert bpy.ops.cc.triangle_marks(top_enabled=False) == {"FINISHED"}
assert ratio not in second and "cc_mark_triangle_top" not in second.data.attributes
assert "cc_mark_triangle_rear" in second.data.attributes
assert "cc_mark_triangle_side" in second.data.attributes
assert bpy.ops.cc.triangle_marks(top_enabled=False, rear_enabled=False, side_enabled=False) == {"FINISHED"}
assert "cc_mark_triangle_side" not in second.data.attributes
assert "cc_mark_triangle_rear" not in second.data.attributes
assert "cc_mark_reflective_front" in second.data.attributes

# Each tool persists its own dialog values, independent of selection and of
# any unconfirmed WindowManager edits left over from a cancelled dialog.
wm = bpy.context.window_manager
wm.cc_reflective_front_length_mm = 235
wm.cc_reflective_rear_color_rgba = (1, 0.5, 0.25, 1)
assert bpy.ops.cc.reflective_strips() == {"FINISHED"}
wm.cc_reflective_front_length_mm = 999
menu["run_script"]("102_hem_buckles.py")
assert bpy.ops.cc.hem_buckles(middle_percent=61) == {"FINISHED"}
general = runpy.run_path(str(scripts / "blender/100_marks.py"))
general["_register_settings"]()
bpy.utils.register_class(general["CC_OT_setup_marks"])
wm.cc_marks_mirror_label = False
wm.cc_marks_mirror_x_mm = 1700
wm.cc_marks_door_distance_mm = 1805
wm.cc_marks_charge_width_mm = 185
wm.cc_marks_plates_enabled = False
assert bpy.ops.cc.setup_marks() == {"FINISHED"}
wm.cc_marks_mirror_x_mm = 999
third = make_cover("Third")
for filename in ("100_marks.py", "101_reflective_strips.py", "102_hem_buckles.py"):
    menu["run_script"](filename)
normal = json.loads(third["cc_marks_config"])
assert not normal["plates"]["enabled"] and normal["door"]["distance_from_front_mm"] == 1805
assert normal["charge_port"]["width_mm"] == 185 and normal["mirror"]["distance_from_front_mm"] == 1700
strips = json.loads(third["cc_reflective_config"])
assert strips["front"]["length_mm"] == 235 and strips["rear"]["color_rgba"] == [1, 0.5, 0.25, 1]
assert json.loads(third["cc_buckles_config"])["middle"]["percent"] == 61
menu["run_script"]("config_driven/100_mirror_marks.py")
assert json.loads(third["cc_marks_config"]) == normal
assert "cc_mark_door" in third.data.attributes

# S3's 150 mm front drop can put the apex in the gap between two raw
# pieces. It is on the displayed cloth only when the seam is welded.
script_api = runpy.run_path(str(scripts / "blender" / script))
cap = bpy.data.meshes.new("Stacked front")
front = bpy.data.objects.new("S3", cap)
bpy.context.collection.objects.link(front)
cap.from_pydata(
    [(x, 0, z) for z in (1, 0.8502, 0.8498, 0.3) for x in (-0.8, 0.8)] + [(0, 5, 1)],
    [(2, 4), (3, 5)], [(0, 1, 3, 2), (4, 5, 7, 6)],
)
cap.update(calc_edges_loose=True)
for key, ids in {
    "PANEL_TOP": list(range(9)), "PANEL_CENTER": [0, 1, 8],
    "PANEL_RIGHTEND1": [0, 1, 2, 3], "PANEL_RIGHTEND2": [4, 5, 6, 7],
    "S019_CENTER": [0, 1], "S019_RIGHTEND1": [0, 1],
    "S021_RIGHTEND1": [2, 3], "S021_RIGHTEND2": [4, 5],
    "CC_SEAM_WELD": [2, 3, 4, 5],
}.items():
    front.vertex_groups.new(name=key).add(ids, 1, "REPLACE")
front.modifiers.new("Cloth", "CLOTH")
weld = front.modifiers.new("CC Post-Cloth Seam Weld", "WELD")
weld.vertex_group = "CC_SEAM_WELD"
weld.merge_threshold = 0.006
settings = {"front_axis": "-Y", "top": script_api["DEFAULTS"]["top"],
            "side": {"enabled": False}, "rear": {"enabled": False}}
bpy.context.view_layer.update()
script_api["apply_triangle_marks"](front, settings)
uv = cap.attributes["cc_mark_triangle_top"].data
assert abs(uv[2].vector.y - 1) < 1e-5 and abs(uv[4].vector.y - 1) < 1e-5
assert len(cap.vertices) == 9 and cap.vertices[2].co.z > cap.vertices[4].co.z
weld.merge_threshold = 0.0001
bpy.context.view_layer.update()
try:
    script_api["apply_triangle_marks"](front, settings)
except script_api["PlacementError"] as error:
    assert "顶点" in str(error)
else:
    raise AssertionError("An open seam must not be treated as welded")
print("Triangle geometry, Solid preview, dialog history and overlay coexistence OK")
