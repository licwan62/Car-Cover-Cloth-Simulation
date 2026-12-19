"""Background Blender check for fitted multipanel sewing and loose-only Weld."""
from pathlib import Path
import math
import runpy

import bpy


root = Path(__file__).resolve().parents[2]
workflow = runpy.run_path(str(root / "scripts/blender/000_svg_to_cloth.py"))
setup = workflow["_load_script"]("003_cloth_setup.py", "_test_setup")
scene = bpy.context.scene
scene.frame_start = 7
car = bpy.context.object

# Two close pairs, a 40 mm opening and a 3 mm same-panel edge. A broad
# proximity weld would collapse the triangles as well as the two stitches.
mesh = bpy.data.meshes.new("Seam test")
mesh.from_pydata(
    [(0, 0, 0), (.003, 0, 0), (0, 1, 0),
     (0, 0, .008), (.003, 0, .012), (0, 1, .040)],
    [(0, 3), (1, 4), (2, 5)],
    [(0, 1, 2), (3, 4, 5)],
)
mesh.update(calc_edges_loose=True)
cover = bpy.data.objects.new("Cover", mesh)
scene.collection.objects.link(cover)
cover.vertex_groups.new(name="PANEL_CENTER").add([0, 1, 2], 1, "REPLACE")
cloth = cover.modifiers.new("Cloth", "CLOTH")
cloth.show_viewport = False  # Keep the known test gaps for the Weld check.
cover["cloth_panel_count"] = 4
assert not setup["use_reinforced_seams"](cover)
cover["cc_vehicle"] = car
assert setup["use_reinforced_seams"](cover)
cover["cloth_panel_count"] = 3
assert not setup["use_reinforced_seams"](cover)
cover["cloth_panel_count"] = 4


def configure(enabled):
    cover["cc_reinforce_seams"] = enabled
    setup["configure_sewing_force_driver"](cover, cloth)
    setup["configure_post_cloth_seam_weld"](cover, cloth)
    return cover.modifiers[setup["SEAM_WELD_MODIFIER_NAME"]]


def check_frame(offset, force, distance_mm):
    scene.frame_set(scene.frame_start + offset)
    evaluated = cover.evaluated_get(bpy.context.evaluated_depsgraph_get())
    assert math.isclose(evaluated.modifiers["Cloth"].settings.sewing_force_max, force)
    weld = evaluated.modifiers[setup["SEAM_WELD_MODIFIER_NAME"]]
    assert math.isclose(weld.merge_threshold * 1000, distance_mm, abs_tol=1e-5)
    return evaluated.data


weld = configure(True)
assert weld.mode == "CONNECTED" and weld.loose_edges
assert len(check_frame(0, 4, 0).vertices) == 6
check_frame(5, 32, 0)
check_frame(7, 32, 0)
assert len(check_frame(10, 64, 0).vertices) == 6
for offset in range(11, 15):
    result = check_frame(offset, 64, 50)
    assert len(result.vertices) == 3
    assert not any(e.is_loose for e in result.edges)
assert len(mesh.vertices) == 6 and sum(e.is_loose for e in mesh.edges) == 3

# Leave gross placement errors visible even on reinforced covers.
mesh.vertices[5].co.z = .080
mesh.update()
result = check_frame(14, 64, 50)
assert len(result.vertices) == 4 and len(result.polygons) == 2
assert sum(e.is_loose for e in result.edges) == 1

weld = configure(False)
assert weld.mode == "ALL" and not weld.loose_edges
check_frame(5, 12, 0)
check_frame(14, 6, 6)
assert len(cover.modifiers) == 2 and len(cover.animation_data.drivers) == 2
print("PASS reinforced sewing, stage timing, selective Weld and original settings")
