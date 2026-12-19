"""Run in background Blender to verify the standalone 15-frame preset."""
from pathlib import Path
import runpy

import bpy

root = Path(__file__).resolve().parents[2]
workflow = runpy.run_path(str(root / "scripts/blender/000_svg_to_cloth.py"))
scene = bpy.context.scene
scene.frame_start = 7
cloth = workflow["run_workflow"](root / "SVG/示例/PK-L_0814_sewing.svg")
modifier = next(m for m in cloth.modifiers if m.type == "CLOTH")
assert scene.frame_end == modifier.point_cache.frame_end == scene.frame_start + 14
assert modifier.point_cache.frame_start == scene.frame_start
assert not modifier.settings.use_dynamic_mesh
assert not cloth.data.shape_keys or not any(k.name.startswith("CC_DRESS_") for k in cloth.data.shape_keys.key_blocks)
assert not any(getattr(handler, "car_cover_force_stage_handler", False)
               for handler in bpy.app.handlers.frame_change_pre)
top = cloth.vertex_groups["PANEL_TOP"].index
heights = [v.co.z for v in cloth.data.vertices if any(g.group == top for g in v.groups)]
assert max(heights) - min(heights) < 1e-5
for frame in range(scene.frame_start, scene.frame_end + 1):
    scene.frame_set(frame)
    if frame >= scene.frame_start + 13:
        assert modifier.settings.pin_stiffness < 1e-6
assert abs(modifier.settings.shrink_max - 0.32) < 1e-6
assert cloth["cloth_hem_ballast_vertices"] > 0
assert not any(ob.field and ob.field.type != "NONE" for ob in scene.objects)
assert modifier.settings.effector_weights.wind == modifier.settings.effector_weights.force == 0
print("15-frame workflow passed")
