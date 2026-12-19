"""Install one package in an isolated Blender user directory."""

import os
import sys
from pathlib import Path

import bpy

directory = Path(os.environ["BLENDER_USER_SCRIPTS"]).resolve()
assert directory.parent.name.startswith("cc-test-")
assert Path(bpy.utils.user_resource("SCRIPTS")).resolve() == directory
archive = Path(sys.argv[-1]).resolve()
assert bpy.ops.preferences.addon_install(filepath=str(archive)) == {"FINISHED"}
assert bpy.ops.preferences.addon_enable(module="car_cover_suite") == {"FINISHED"}
suite = sys.modules["car_cover_suite"]
assert Path(suite.__file__).is_relative_to(directory)
panel = suite.menu.vehicle_panel
if archive.stem.endswith("Tools"):
    assert not panel.catalog()
    prefs = bpy.context.preferences.addons["car_cover_suite"].preferences
    prefs.library = str(Path(__file__).resolve().parents[2] / "blender/vehicle-library")
else:
    assert panel.ROOT.is_relative_to(directory)
print("Loaded", len(panel.catalog()), "vehicles from", panel.ROOT)
item = panel.matches("rav4", "suv")[0]
assert bpy.ops.cc.vehicle_append(asset_id=item["id"]) == {"FINISHED"}
assert bpy.context.object.get("model_asset_id") == item["id"]
bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=10)
assert bpy.ops.cc.run_project_script(
    relative_path="config_driven/003_cloth_setup.py"
) == {"FINISHED"}
assert any(m.type == "CLOTH" for m in bpy.context.object.modifiers)
assert bpy.ops.preferences.addon_disable(module="car_cover_suite") == {"FINISHED"}
assert not hasattr(bpy.types, "CC_PT_vehicle_library")
print("Portable installation passed", archive.name)
