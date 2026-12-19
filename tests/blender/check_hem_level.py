"""Blender background regression for the 15-frame perimeter pull and its cleanup."""
from pathlib import Path
import runpy

import bpy
from mathutils import Vector

root = Path(__file__).resolve().parents[2]
preset = runpy.run_path(str(root / "scripts/blender/003_cloth_setup.py"))["main"].__globals__
scene = bpy.context.scene
scene.frame_start = 7
scene.frame_set(7)
scene.gravity = (0, 0, 0)
vehicle = bpy.context.object
vehicle.location.z = 3
vehicle.modifiers.new("Body", "COLLISION")
bpy.ops.mesh.primitive_grid_add(x_subdivisions=11, y_subdivisions=11, size=1, location=(0, 0, 5))
obj = bpy.context.object
obj.rotation_euler = (0.08, -0.12, 0.4)
obj["cc_vehicle"] = vehicle
obj["cc_fast"] = True
mesh = obj.data
group = obj.vertex_groups.new(name="PANEL_TOP")
group.add(list(range(len(mesh.vertices))), 1, "REPLACE")
hems = set()
for name, axis, sign in (("HEM_LEFT", 0, -1), ("HEM_RIGHT", 0, 1),
                         ("HEM_TOP_FRONT", 1, -1), ("HEM_TOP_REAR", 1, 1)):
    ids = [v.index for v in mesh.vertices if sign * v.co[axis] > .499]
    obj.vertex_groups.new(name=name).add(ids, 1, "REPLACE")
    hems.update(ids)
obj.vertex_groups.new(name="HEM_OTHER").add([60], 1, "REPLACE")
bpy.context.view_layer.update()
initial = [obj.matrix_world @ v.co for v in mesh.vertices]
preset["ENABLE_ROOF_PIN_DURING_SIMULATION"] = False
preset["PREVIEW_STEPS"] = 12
preset["main"]()
cloth = next(m for m in obj.modifiers if m.type == "CLOTH")
assert scene.frame_current == scene.frame_start
assert obj["cloth_hem_level_vertex_count"] == len(hems)
assert cloth.settings.vertex_group_shrink == "CC_HEM_SHRINK"
assert not cloth.settings.use_dynamic_mesh
assert preset["vertex_indices_in_groups"](obj, ["CC_HEM_PULL"]) == hems
assert obj.modifiers.find("CC Hem Pull") < obj.modifiers.find(cloth.name)
pull = mesh.shape_keys.key_blocks["CC_HEM_LIVE_LEVEL_PULL"]
for i, vertex in enumerate(mesh.vertices):
    delta = obj.matrix_world.to_3x3() @ (pull.data[i].co - vertex.co)
    assert Vector(delta.xy).length < 1e-6
    if i in hems:
        assert -.23001 <= delta.z <= 1e-6, (i, delta)
    else:
        assert delta.length < 1e-6

for offset in range(15):
    scene.frame_set(scene.frame_start + offset)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if offset <= 9:
        assert obj.modifiers["CC Hem Pull"].mask_constant == 0 and pull.value == 0
    if offset >= 13:
        assert obj.modifiers["CC Hem Pull"].mask_constant == 1 and pull.value == 1
final = [(ev.matrix_world @ ev.data.vertices[i].co).z for i in hems]
assert max(final) < max(initial[i].z for i in hems) - .03
assert max(final) - min(final) < .8 * (max(initial[i].z for i in hems) - min(initial[i].z for i in hems))

scene.frame_set(scene.frame_start)
preset["main"]()
assert len([k for k in mesh.shape_keys.key_blocks if k.name.startswith("CC_HEM_LIVE_LEVEL")]) == 2
assert len([m for m in obj.modifiers if m.type == "VERTEX_WEIGHT_MIX"]) == 1
obj["cc_hem_pull"] = False
preset["main"]()
assert "CC Hem Pull" not in obj.modifiers and "CC_HEM_PIN" not in obj.vertex_groups
assert not any(k.name.startswith("CC_HEM_LIVE_LEVEL") for k in mesh.shape_keys.key_blocks)
assert not any("CC Hem Pull" in d.data_path for d in obj.animation_data.drivers)
assert cloth.settings.vertex_group_mass == ""
assert cloth.settings.vertex_group_shrink == "CC_HEM_SHRINK"
assert "cloth_hem_target_z_world" not in obj
print("PASS perimeter pull, offset timing, vertical goals, replay and cleanup")
