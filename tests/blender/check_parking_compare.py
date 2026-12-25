"""Run in Blender with --factory-startup after opening blender/garbage-lite.blend."""

import json
import runpy
import sys
from pathlib import Path

import bpy
from mathutils import Vector

root = Path(__file__).resolve().parents[2]
menu = runpy.run_path(str(root / "scripts/startup/car_cover_tools.py"))
menu["register"]()
module = menu["register"].__globals__["vehicle_panel"]._parking
scene = bpy.context.scene
wm = bpy.context.window_manager
area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
sp = area.spaces.active
rv = sp.region_3d
slots = module["inventory"](scene)
print("START", len(slots), area.width, area.height, flush=True)
library = root / "blender/vehicle-library"
assets = {p.parent.name for p in library.glob("m-*/asset.json")}
assert len(slots) == len(assets) and not bpy.data.libraries
assert {o["parking_id"] for o in slots.values()} == assets
floors = [c for c in bpy.data.collections if c.get("cc_park_floor")]
assert len(floors) == 1
assert all(o.name in floors[0].all_objects for o in slots.values())
assert all(abs(o.location.z) < 0.0001 for o in slots.values())
assert "入库日期" not in scene
for code, o in slots.items():
    item = json.loads((library / o["parking_id"] / "asset.json").read_bytes())
    assert item["file_sha256"] == o["parking_sha"]
    assert item["label"] == o["parking_name"]
    assert list(o["parking_dimensions_mm"]) == [
        item["mesh"][k + "_mm"] for k in ("length", "width", "height")
    ]
assert len({o["parking_size"] for o in slots.values()}) >= 37
for prefix in {slot[0] for slot in slots}:
    row = sorted(
        (o for k, o in slots.items() if k.startswith(prefix)),
        key=lambda o: o.location.x,
    )
    for left, right in zip(row, row[1:]):
        assert left["parking_dimensions_mm"][0] <= right["parking_dimensions_mm"][0]
        assert (
            right.location.x - left.location.x
            > (left.dimensions.x + right.dimensions.x) / 2
        )
for k, o in slots.items():
    assert o["parking_size"] == o.users_collection[0].name
    dim = o["parking_dimensions_mm"]
    assert (
        max(abs(1000 * o.dimensions[i] - dim[j]) for i, j in enumerate((1, 0, 2)))
        < 0.01
    )
    assert abs(min(v[2] for v in o.bound_box)) < 0.0001
    profile = json.loads(o["parking_profile"])
    assert all(profile[m] for m in ["SIDE", "TOP", "FRONT"])
before = {k: tuple(o.location) for k, o in slots.items()}
initial = set(bpy.data.objects)
original_view = tuple(rv.view_location)


def run(action, value=""):
    assert bpy.ops.cc.parking(action=action, value=value) == {"FINISHED"}, (
        action,
        value,
    )
    bpy.context.view_layer.update()
    print(
        "ACTION",
        action,
        value,
        scene.get("cc_choices"),
        scene.get("cc_park_mode"),
        "LIBS",
        len(bpy.data.libraries),
        "DIST",
        rv.view_distance,
        flush=True,
    )


def shot(name):
    if "--shots" not in sys.argv:
        return
    camera = scene.camera
    camera.rotation_euler = rv.view_rotation.to_euler()
    camera.location = rv.view_location + rv.view_rotation @ Vector((0, 0, 40))
    camera.data.ortho_scale = rv.view_distance * 72 / sp.lens
    scene.render.resolution_x = 1350
    scene.render.resolution_y = (
        int(1350 / max(1, area.width) * max(1, area.height)) if area.height > 1 else 900
    )
    scene.render.filepath = str(root / "output/parking/fast" / (name + ".png"))
    bpy.ops.render.render(write_still=True)


try:
    run("CLEAR")
    run("GROUP", "B")
    run("SIZE", "3XL")
    expected = sorted(
        k for k, o in slots.items() if k.startswith("B") and o["parking_size"] == "3XL"
    )
    assert expected and sorted(module["matching"](wm, slots)) == expected
    wm.cc_park_search = "CAMRY"
    found = module["matching"](wm, slots)
    assert found and all("CAMRY" in slots[k]["parking_name"].upper() for k in found)
    run("RESET")
    for k in ["B09", "F10", "H10"]:
        run("TOGGLE", k)
    run("MODE", "SIDE")
    shot("side")
    run("ANCHOR", "REAR")
    run("MODE", "FRONT")
    shot("front")
    run("TRACE")
    run("MODE", "SIDE")
    run("ANCHOR", "NOSE")
    shot("outline")
    run("MODE", "TOP")
    run("TRACE")
    shot("top")
    run("DETAIL")
    assert len(bpy.data.libraries) == 3
    run("MODE", "SIDE")
    shot("original")
    assert len(bpy.data.libraries) == 3
    run("DETAIL")
    assert not bpy.data.libraries
    run("FIRST", "F10")
    assert scene["cc_choices"].startswith("F10,")
    run("PARK")
    assert set(bpy.data.objects) == initial
    for code in ("A01", "C10", "H16", "B01"):
        slots[code].select_set(True)
    bpy.context.view_layer.objects.active = slots["H16"]
    run("SELECT")
    assert scene["cc_choices"].startswith("H16,")
    run("DETAIL")
    assert len(bpy.data.libraries) == 4
    run("PARK")
    assert not bpy.data.libraries
    assert set(bpy.data.objects) == initial
    assert not bpy.data.curves
    assert {k: tuple(o.location) for k, o in slots.items()} == before
    assert tuple(rv.view_location) == original_view
    assert all(o.visible_get() for o in slots.values())
    print("PASS parking comparison", flush=True)
finally:
    menu["unregister"]()
