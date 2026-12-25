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
# Batch indexing must preserve vertex iteration and edge order for the solver.
names = preset["PERIMETER_GROUPS"]
indexed = preset["group_members"](obj, names)
lookup = preset["vertex_indices_in_groups"]
for subset in [names, names[:2], *[(name,) for name in names]]:
    assert list(lookup(obj, subset, indexed)) == list(lookup(obj, subset))
expected_edges = [[] for _ in mesh.vertices]
for edge in mesh.edges:
    if not edge.is_loose:
        i, j = edge.vertices
        expected_edges[i].append(j)
        expected_edges[j].append(i)
assert preset["panel_adjacency"](obj) == expected_edges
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

# A rotated bumper with 200 mm of clearance. The end nearest either side
# seam stays put, while the middle of each hem passes below the bumper.
vehicle.rotation_euler.z = 0.72
vehicle.scale.y = 1.5
bpy.context.view_layer.update()
ends = ({0, 1, 2}, {3, 4, 5})
points = {
    i: vehicle.matrix_world @ Vector((x, y, -0.94))
    for i, (x, y) in enumerate((x, y) for y in (-1.03, 1.03) for x in (-.5, 0, .5))
}
plan = preset["foam_end_goals"]
goals = dict.fromkeys(points, 2.04)
offsets = plan(vehicle, 1.8, points, ends, goals)
assert set(offsets) == {1, 4}
axis = (points[4] - points[1]).normalized()
for i, direction in ((1, axis), (4, -axis)):
    assert (offsets[i] - direction * .16).length < 1e-5
    assert abs(goals[i] - 1.915) < 1e-5
assert not plan(vehicle, 1.99, points, ends, dict.fromkeys(points, 2.04))
high = {i: p + Vector((0, 0, .5)) for i, p in points.items()}
assert not plan(vehicle, 1.8, high, ends, dict.fromkeys(points, 2.33))

# A short front skirt needs more travel to clear this lip. Keep the same
# underside tests even with the extended stroke and corner springs.
raised = {i: p + Vector((0, 0, .34 if i in ends[0] else .18)) for i, p in points.items()}
goals = dict.fromkeys(points, 2.10)
assert not plan(vehicle, 1.8, raised, ends, goals)
wrap = plan(vehicle, 1.8, raised, ends, goals, front_wrap=True)
assert set(wrap) == {0, 1, 2, 4}
assert abs(wrap[0].length - .06) < 1e-5
assert (wrap[1] - axis * .13).length < 1e-5
assert (wrap[4] + axis * .16).length < 1e-5
assert all(abs(goals[i] - 1.915) < 1e-5 for i in wrap)
assert not plan(vehicle, 1.99, raised, ends, goals, front_wrap=True)
assert not plan(vehicle, 1.8, high, ends, goals, front_wrap=True)

# Reapply at an offset Scene Start. Only side-only vertices lose weight.
obj.vertex_groups.new(name="CC_FABRIC_FIRM").add([60], 1, "REPLACE")
obj["cc_hem_pull"] = True
preset["main"]()
weights = obj.vertex_groups["CC_HEM_PULL"]
end_ids = preset["vertex_indices_in_groups"](obj, ("HEM_TOP_FRONT", "HEM_TOP_REAR"))
for i in hems:
    assert abs(weights.weight(i) - (.7 if i in end_ids else .7 * .76)) < 1e-5
assert cloth.settings.vertex_group_structural_stiffness == "CC_FOAM_TENSION"
assert cloth.settings.vertex_group_bending == "CC_FOAM_BEND"
assert abs(cloth.settings.mass - .30) < 1e-6
assert cloth.settings.bending_stiffness_max == 192
for offset, expected in [(5, 75), (10, 22)]:
    scene.frame_set(scene.frame_start + offset)
    assert cloth.settings.tension_stiffness == expected
scene.frame_set(scene.frame_start)
obj.vertex_groups.remove(obj.vertex_groups["CC_FABRIC_FIRM"])
preset["main"]()
assert cloth.settings.vertex_group_structural_stiffness == cloth.settings.vertex_group_bending == ""
assert cloth.settings.tension_stiffness == 75 and cloth.settings.mass == .25
assert not any(fc.data_path.endswith(".tension_stiffness") for fc in obj.animation_data.drivers)
assert not any(g.name.startswith("CC_FOAM_") for g in obj.vertex_groups)
assert "cloth_firm_bending_final" not in obj
assert "cloth_hem_tuck_vertices" not in obj
print("PASS two-material hem weights, rotated underside, clearance limits and reset")

# A small red arc on one skirt, plus a non-hem mark on the same layer.
values = [1000.0] * (2 * len(mesh.loops))
for loop in mesh.loops:
    v = mesh.vertices[loop.vertex_index].co
    if abs(v.y) < .17 and v.x < .15:
        values[2*loop.index:2*loop.index+2] = [v.y * 20, (v.x + .5) * 20]
preset["mark_write"](obj, "deco_01", values, (1, 0, 0, 1), "semicircle")
for _ in range(2):
    preset["main"]()
    assert preset["vertex_indices_in_groups"](obj, ["CC_HEM_PULL"]) == end_ids
    late = dict(preset["source_group_vertex_weights"](obj, "CC_HEM_BUCKLES"))
    assert set(late) < hems - end_ids and max(late.values()) > .97
    assert min(late.values()) < .5
    assert len([m for m in obj.modifiers if m.type == "VERTEX_WEIGHT_MIX"]) == 2
    assert obj.modifiers.find("CC Buckle Pull") < obj.modifiers.find(cloth.name)
split = obj["cloth_buckle_start_frame"]
assert split == scene.frame_start + 11
keys = mesh.shape_keys.key_blocks
for f in range(scene.frame_start, split + 3):
    scene.frame_set(f)
    if f == split:
        assert keys["CC_HEM_LIVE_LEVEL_PULL"].value == 1
    expected = max(0, (f - split) / 2)
    assert abs(keys["CC_HEM_LIVE_LEVEL_BUCKLES"].value - expected) < 1e-6
    assert abs(obj.modifiers["CC Buckle Pull"].mask_constant - expected) < 1e-6
scene.frame_set(scene.frame_start)
obj["cc_hem_pull"] = False
preset["main"]()
assert "CC Buckle Pull" not in obj.modifiers and "CC_HEM_BUCKLES" not in obj.vertex_groups
assert "cloth_buckle_start_frame" not in obj
assert "CC_HEM_LIVE_LEVEL_BUCKLES" not in mesh.shape_keys.key_blocks
assert not any("CC Buckle Pull" in d.data_path for d in obj.animation_data.drivers)
print("PASS staged buckle pull, local falloff, replay and cleanup")

# A 3.1 m centre over a 3 m body, with 0.3 m more cloth hanging at the rear.
# The projected length and forward direction must survive yaw and scale.
panel = bpy.data.meshes.new("Folded test cut")
panel.from_pydata([(0, -1.55, 1.2), (0, 1.55, 1.2),
                   (0, -1.75, .6), (0, 1.75, .3)], [], [])
cover = bpy.data.objects.new("Front wrap test", panel)
bpy.context.collection.objects.link(cover)
cover.rotation_euler = vehicle.rotation_euler
cover["cc_vehicle"] = vehicle
cover["cloth_panel_count"] = 5
vehicle["cc_axis_local"] = (0, 1, 0)
for name, indices in (("PANEL_CENTER", [0, 1]), ("CC_FABRIC_FIRM", [0, 1]),
                      ("HEM_TOP_FRONT", [2]), ("HEM_TOP_REAR", [3])):
    cover.vertex_groups.new(name=name).add(indices, 1, "REPLACE")
bpy.context.view_layer.update()
grip = preset["roof_front_pull"]
shift, active = grip(cover)
assert active and (shift + axis * .145).length < 1e-5, shift
for option in ("cc_hem_pull", "cc_reinforce_seams"):
    cover[option] = False
    assert not grip(cover)[1]
    cover[option] = True
panel.vertices[2].co.z = .35
assert not grip(cover)[1]
panel.vertices[2].co.z = .6
panel.vertices[0].co.y = -1.95
assert not grip(cover)[1]
print("PASS front wrap direction, cut allowance, height imbalance and opt-outs")
