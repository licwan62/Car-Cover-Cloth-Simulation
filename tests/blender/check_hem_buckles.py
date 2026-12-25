"""Run with Blender --background --factory-startup --python-exit-code 1."""

import os
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock

import bpy


preferences = tempfile.TemporaryDirectory()
os.environ["BLENDER_USER_CONFIG"] = preferences.name
scripts = Path(__file__).resolve().parents[2] / "scripts"
menu = runpy.run_path(str(scripts / "startup/car_cover_tools.py"))
script = "102_hem_buckles.py"
assert script in dict(menu["CC_MT_marks"].entries)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()
mesh = bpy.data.meshes.new("Test panels")
obj = bpy.data.objects.new("Cover", mesh)
bpy.context.collection.objects.link(obj)
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
verts, faces = [], []
for x in (-1, 1):
    for row in range(7):
        for col in range(121):
            i = len(verts)
            verts.append((x, col * 0.05, row * 0.05 + 0.1 * x))
            if row and col:
                faces.append((i-122, i-121, i, i-1))
mesh.from_pydata(verts, [], faces)
for side, offset in (("LEFT", 0), ("RIGHT", 847)):
    obj.vertex_groups.new(name="PANEL_" + side).add(list(range(offset, offset+847)), 1, "REPLACE")
    obj.vertex_groups.new(name="HEM_" + side).add(list(range(offset, offset+121)), 1, "REPLACE")
obj.modifiers.new("Cloth", "CLOTH")
bpy.context.view_layer.update()
for sign in ("-", "-", "+"):
    if "cc_buckles_config" in obj:
        del obj["cc_buckles_config"]
    obj["cc_marks_config"] = '{"front_axis":"' + sign + 'Y"}'
    menu["run_script"](script)
    assert obj["cc_mark_shapes"]["buckle"] == "buckle"
    assert len(mesh.materials) == 2
    for side in (-1, 1):
        found = set()
        for loop, data in zip(mesh.loops, mesh.attributes["cc_mark_buckle"].data):
            x, y, z = mesh.vertices[loop.vertex_index].co
            u, v = data.vector
            if x == side and abs(u) <= 1 and abs(v) <= 1:
                found.add(round(y - u * 0.075, 3))
                assert abs(z - v * 0.075 - (0.1*x + 0.05)) < 1e-5
        assert found == {0.75, 3.24 if sign == "-" else 2.76, 5.25}, found
props = bpy.ops.cc.hem_buckles.get_rna_type().properties
assert props["front_mode"].default == "FRONT" and props["front_distance_mm"].default == 750
assert props["middle_mode"].default == "PERCENT" and props["middle_percent"].default == 54
assert props["rear_mode"].default == "REAR" and props["rear_distance_mm"].default == 750
other = runpy.run_path(str(scripts / "blender/100_marks.py"))
other["mark_write"](obj, "door", [1000.0] * (2 * len(mesh.loops)), (0, 1, 0, 1))
assert "buckle" in other["mark_rebuild"](obj).values()
menu["run_script"](script)
assert "cc_mark_door" in mesh.attributes
assert bpy.ops.cc.hem_buckles(
    front_axis="-Y", front_mode="FRONT", front_distance_mm=500,
    front_width_mm=100, front_height_mm=100, front_offset_mm=25,
    middle_percent=50, middle_width_mm=200, middle_height_mm=150,
    rear_mode="REAR", rear_distance_mm=800, rear_width_mm=300, rear_height_mm=200,
    rear_offset_mm=50,
) == {"FINISHED"}
stored = obj["cc_buckles_config"]
menu["run_script"](script)
assert obj["cc_buckles_config"] == stored
expected = [(0.5, 0.05, 0.06, 0.025), (3.0, 0.1, 0.09, 0), (5.2, 0.15, 0.12, 0.05)]
seen = set()
for loop, data in zip(mesh.loops, mesh.attributes["cc_mark_buckle"].data):
    x, y, z = mesh.vertices[loop.vertex_index].co
    u, v = data.vector
    if abs(u) <= 1 and abs(v) <= 1:
        center, half, rise, offset = min(expected, key=lambda item: abs(item[0] - y))
        assert abs(y - u * half - center) < 1e-5
        assert abs(z - (v + 2/3) * rise - offset - 0.1*x) < 1e-5
        seen.add((x, center))
assert len(seen) == 6
operator = bpy.types.CC_OT_hem_buckles
dialog = SimpleNamespace(layout=Mock())
context = SimpleNamespace(mode="OBJECT", view_layer=bpy.context.view_layer,
                          selected_objects=[obj], window_manager=Mock())
operator.invoke(dialog, context, None)
context.window_manager.invoke_props_dialog.assert_called_once_with(dialog, width=500)
assert dialog.front_distance_mm == 500 and dialog.middle_percent == 50
assert dialog.rear_mode == "REAR" and dialog.rear_height_mm == 200
operator.draw(dialog, context)
assert dialog.layout.box.call_count == 3
assert bpy.ops.cc.hem_buckles(middle_percent=12) == {"CANCELLED"}
assert obj["cc_buckles_config"] == stored
print("Hem buckles OK")
