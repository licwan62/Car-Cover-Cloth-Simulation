"""Blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_vehicle_panel.py"""

import runpy
from pathlib import Path

import bpy
from mathutils import Vector

root = Path(__file__).resolve().parents[2]
menu = runpy.run_path(str(root / "scripts/startup/car_cover_tools.py"))
menu["register"]()
panel = menu["register"].__globals__["vehicle_panel"]
try:
    items = panel.catalog()
    assert items and not panel._skipped
    assert len(items) == len(list(panel.ROOT.glob("m-*/asset.json")))
    assert panel.matches("2021 explorer ford", "suv")
    assert not panel.matches("RAV4", "pickup")
    car = panel.matches("rav-4 toyota 2023", "suv")[0]
    assert car in panel.matches("hybrid", "")
    wm = bpy.context.window_manager
    bpy.ops.cc.vehicle_browse(action="page", value="2")
    assert wm.cc_page == 2
    wm.cc_query = "toyota"
    assert wm.cc_page == 0
    bpy.ops.cc.vehicle_browse(action="category", value="suv")
    assert wm.cc_body == "suv"
    bpy.ops.cc.vehicle_browse(action="refresh")
    before = set(bpy.data.objects)
    try:
        panel.append_vehicle(bpy.context, dict(car, file_sha256="invalid"))
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid file digest accepted")
    assert set(bpy.data.objects) == before
    copies = []
    for _ in range(2):
        assert bpy.ops.cc.vehicle_append(asset_id=car["id"]) == {"FINISHED"}
        obj = bpy.context.object
        assert obj["model_asset_id"] == car["id"] and obj.library is None
        assert obj in bpy.context.collection.objects.values()
        assert bpy.context.selected_objects == [obj]
        x, y, z = zip(*(obj.matrix_world @ Vector(v) for v in obj.bound_box))
        assert max(abs(min(x) + max(x)), abs(min(y) + max(y)), abs(min(z))) < 1e-5
        copies.append(obj)
    assert copies[0].data != copies[1].data
    assert set(bpy.data.objects) == before.union(copies)
    print("Vehicle panel checks passed", len(items))
finally:
    menu["unregister"]()
