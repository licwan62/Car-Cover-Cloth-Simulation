"""Regression for a short pickup cab under only one automatic roof patch."""
from pathlib import Path
import runpy

import bpy


scripts = Path(__file__).resolve().parents[2] / "scripts/blender"
workflow = runpy.run_path(str(scripts / "000_svg_to_cloth.py"))
setup = workflow["_load_script"]("003_cloth_setup.py", "_roof_grip")
scene = bpy.context.scene
scene.frame_start = 7
scene.frame_set(7)
cab = bpy.context.object
cab.dimensions = (2, 1.4, 2)
cab.location.y = -.8
cab.modifiers.new("Cab", "COLLISION")
bpy.ops.mesh.primitive_grid_add(x_subdivisions=24, y_subdivisions=80, size=4,
                               location=(0, 0, 1.2))
cover = bpy.context.object
cover["cc_vehicle"] = cab
cover["cloth_panel_count"] = 5
cover.vertex_groups.new(name="PANEL_CENTER").add(list(range(len(cover.data.vertices))), 1, "REPLACE")
for name, sign in (("HEM_TOP_FRONT", -1), ("HEM_TOP_REAR", 1)):
    ids = [v.index for v in cover.data.vertices if sign * v.co.y > 1.99]
    cover.vertex_groups.new(name=name).add(ids, 1, "REPLACE")
cloth = cover.modifiers.new("Cloth", "CLOTH")
cloth.show_viewport = False


def configure():
    bpy.context.view_layer.update()
    group, candidates, _ = setup["ensure_roof_pin_group"](cover)
    setup["configure_roof_pin_driver"](cover, cloth, group, candidates)
    return setup["source_group_vertex_weights"](cover, group.name)


grip = configure()
assert 0 < len(grip) == cover["cloth_roof_contact_count"] < setup["AUTO_ROOF_PIN_VERTEX_COUNT"]
assert cloth.settings.vertex_group_mass == "PIN_ROOF"
key = cover.data.shape_keys.key_blocks["CC_ROOF_CONTACT"]
for i, weight in grip:
    assert 0 < weight < 1 and cover.data.vertices[i].co.y < -.1
    assert abs((cover.matrix_world @ key.data[i].co).z - 1.01) < 1e-5
scene.frame_set(scene.frame_start + setup["ROOF_SETTLE_FRAMES"])
assert key.value == 1

# Reapplying after moving the cab away must remove the now unsupported goals.
scene.frame_set(scene.frame_start)
cab.location.y = -5
assert not configure()
assert not cover["cloth_roof_surface_contact"] and not cloth.settings.vertex_group_mass
assert "CC_ROOF_CONTACT" not in cover.data.shape_keys.key_blocks
assert cloth.settings.pin_stiffness == 0
print("PASS partial cab contact, soft weights, early settling and unsupported grip cleanup")
