"""Run with Blender --background --factory-startup --python-exit-code 1."""
from pathlib import Path
import runpy

import bpy

root = Path(__file__).resolve().parents[2]
workflow = runpy.run_path(str(root / "scripts/blender/000_svg_to_cloth.py"))
scene = bpy.context.scene
scene.frame_start = 7
scene.frame_set(7)
operator = workflow["CC_OT_svg_cloth_workflow"]
bpy.utils.register_class(operator)
props = bpy.ops.cc.svg_cloth_workflow.get_rna_type().properties
assert props["fast"].default and not props["auto_bake"].default

# A batch must leave unrelated point caches unbaked.
objects = []
for x in range(3):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, location=(3*x, 0, 0))
    obj = bpy.context.object
    cache = obj.modifiers.new("Cloth", "CLOTH").point_cache
    cache.frame_start, cache.frame_end = 7, 16
    objects.append(obj)
scene.frame_end = 16
frames = []


def track(scene, depsgraph):
    frames.append(scene.frame_current)


# Closing the generator between frames must leave the caches available for retry.
steps = workflow["_bake_steps"](objects[:2])
next(steps)
next(steps)
next(steps)
steps.close()
assert all(not obj.modifiers[0].point_cache.is_baked for obj in objects)
assert bpy.context.active_object == objects[0]
bpy.app.handlers.frame_change_post.append(track)
try:
    workflow["_bake_covers"](objects[:2])
finally:
    bpy.app.handlers.frame_change_post.remove(track)
assert frames == list(range(7, 17)), frames
assert [o.modifiers[0].point_cache.is_baked for o in objects] == [True, True, False]
assert bpy.context.active_object == objects[0] and scene.frame_current == 16

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.frame_start = 7
scene.frame_set(7)
cover = workflow["run_workflow"](root / "SVG/示例/PK-L_0814_sewing.svg", fast=True)
cloth = next(m for m in cover.modifiers if m.type == "CLOTH")
assert not cloth.point_cache.is_baked
assert cloth.point_cache.frame_start == 7
assert scene.frame_end == cloth.point_cache.frame_end == 16
assert cloth.settings.quality == 34
assert abs(cloth.collision_settings.distance_min - 0.013) < 1e-6
print("SVG preview and scoped batch bake passed")
