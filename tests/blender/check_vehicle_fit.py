"""Run with --background --factory-startup. Exercise both embedded and external scripts."""
from pathlib import Path
import math
import runpy

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
scripts = root / "scripts/blender"
workflow = runpy.run_path(str(scripts / "000_svg_to_cloth.py"))
load = workflow["_load_script"]
builder = load("004_reconstructed_cloth.py", "_fit_builder")
setup = load("003_cloth_setup.py", "_fit_setup")
exterior = runpy.run_path(str(scripts / "200_collision_exterior.py"))
svg = next((root / "SVG/缝纫版型").rglob("5XL_HAIL*_sewing.svg"))
car = bpy.context.object
car.dimensions = (2, 5, 1.8)
car.rotation_euler.z = math.radians(30)
car.modifiers.new("Source collision", "COLLISION")
bpy.context.view_layer.update()
shell = exterior["main"]()
car.name = "Renamed source"
shell.name = "Renamed collision"
for degrees in (0, 45, 90, 30):
    car.rotation_euler.z = math.radians(degrees)
    shell.rotation_euler.z = math.radians(degrees - 30)
    bpy.context.view_layer.update()
    for selected in (shell, car):
        exterior["select_only"](selected)
        target, axis = builder["_vehicle_target"](5)
        assert target == shell
        expected = [-math.sin(math.radians(degrees)), math.cos(math.radians(degrees))]
        assert np.allclose(axis, expected, atol=1e-5), (axis, expected)

cover = workflow["run_workflow"](svg, fast=True)
cloth = next(m for m in cover.modifiers if m.type == "CLOTH")
assert cloth.settings.quality == 34
assert cover["cc_vehicle"] == shell
collection = cloth.collision_settings.collection
assert list(collection.all_objects) == [shell]
assert setup["resolve_collision_scope"](cover)[0] == collection
assert setup["resolve_collision_scope"]()[0] is None
assert car.modifiers.get("Source collision")
assert cover["cloth_roof_surface_contact"]
for module in ("100_marks.py", "101_reflective_strips.py"):
    marks = runpy.run_path(str(scripts / module))
    frame = np.asarray(marks["mark_vehicle_frame"](cover))
    assert np.allclose(frame[:2, 1], axis, atol=1e-5)
across = np.array([axis[1], -axis[0], 0])
group = cover.vertex_groups["PANEL_UPPERWHITE"].index
points = np.array([cover.matrix_world @ v.co for v in cover.data.vertices
                   if any(g.group == group for g in v.groups)])
offset = (points @ across).mean()
assert 1.19 < offset < 1.29, offset
cover["cc_fast"] = False
setup["main"]()
assert cloth.settings.quality == 52
assert cloth.collision_settings.collection == collection
cover["cc_vehicle_only"] = False
assert set(setup["resolve_collision_scope"](cover)[1]) == {car, shell}
cover["cc_level"] = False
setup["main"]()
assert cloth.settings.quality == 68
assert cloth.collision_settings.collection is None
pins = cover.vertex_groups["PIN_ROOF"].index
assert sum(any(g.group == pins for g in v.groups) for v in cover.data.vertices) == 24
print("Verified rotated fit, proxy isolation, full-scene fallback and fast mode", offset)
