"""blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_batch_six_views.py"""

import json
import runpy
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

import bpy

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "blender"
FOLDER = SCRIPTS / "batch_views"
JOB = runpy.run_path(str(FOLDER / "job.py"))
SNAP = runpy.run_path(str(FOLDER / "snapshot.py"))
ROOT = Path(tempfile.mkdtemp(prefix="cc-六视图-"))
print("BATCH_TEST_OUTPUT", ROOT, flush=True)


def fixture():
    c = bpy.context
    car = c.object
    car.name = "车身 A"
    car.scale = (2, 1, 1)
    bpy.ops.mesh.primitive_cube_add()
    proxy = c.object
    proxy.scale = car.scale
    proxy["cc_source_vehicle"] = car
    proxy["car_cover_generated_collision_proxy"] = True
    proxy.modifiers.new("Collision", "COLLISION")
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0.2))
    cloth = c.object
    cloth.name = "HAIL 车衣"
    cloth["cc_vehicle"] = proxy
    cloth.scale = (2.1, 1.1, 1)
    for name in ("HEM_LEFT", "S001_CENTER", "S001_UPPERGREY"):
        cloth.vertex_groups.new(name=name).add([0, 4], 1, "REPLACE")
    cloth.modifiers.new("布料", "CLOTH")
    c.scene.frame_set(1)
    c.scene.frame_set(2)
    other = bpy.data.scenes.new("其他场景")
    other.frame_current = 9
    loose = bpy.data.objects.new("hail 2", car.data.copy())
    loose.vertex_groups.new(name="HEM_LEFT")
    other.collection.objects.link(loose)
    c.view_layer.update()
    return cloth


def state():
    return (bpy.context.scene.name, bpy.context.active_object.name, bpy.context.scene.frame_current,
            tuple(o.name for o in bpy.context.selected_objects), tuple(bpy.data.meshes.keys()),
            tuple(bpy.data.objects.keys()), tuple(bpy.data.scenes.keys()))


def batch(items, mode="SKIP"):
    options = {"mode": mode, "timeout": 2, "quality": "8", "visibility": 60}
    job = JOB["Batch"](ROOT, items, options, bpy.app.binary_path, SNAP["resolve"])
    last = ""
    while not job.finished:
        job.tick()
        if job.status != last:
            print("STATUS", job.status, flush=True)
            last = job.status
        time.sleep(0.1)
    print("RESULT", job.items, flush=True)
    assert not job.error, job.error
    assert json.loads((job.report / "progress.json").read_text(encoding="utf-8"))["finished"]
    assert not list(job.report.glob(".six-*"))
    return job


def read_atlas(path):
    with ZipFile(path) as bundle:
        assert bundle.testzip() is None
        names = bundle.namelist()
        assert len(names) == 7
        assert all(Path(name).parent.name == path.stem for name in names)
        assert sum(name.endswith(".png") for name in names) == 6
        return ET.fromstring(bundle.read(f"{path.stem}/SIX_VIEWS.svg"))


def check():
    cloth = fixture()
    before = state()
    rows = SNAP["discover"](bpy.context)
    assert [row["cloth"] for row in rows] == [cloth.name, "hail 2"], rows
    ui = runpy.run_path(str(SCRIPTS / "303_batch_six_views.py"))
    ui["register"]()
    ui["register"]()  # A second menu invocation must replace all classes, including PropertyGroups.
    properties = bpy.ops.cc.batch_destination.get_rna_type().properties
    assert properties["frame_mode"].default == "END" and properties["zip_output"].default
    ui["CC_OT_batch_pick"].rows = rows
    settings = bpy.context.window_manager.cc_six
    for index in range(len(rows)):
        settings.items.add().row = index
    bpy.ops.cc.batch_mark(action="ONLY")
    assert settings.selected() == rows[:1]
    settings.scope = "FILE"
    settings.query = "HaIl"
    bpy.ops.cc.batch_mark(action="ONLY")
    assert settings.selected() == rows
    settings.query = "车衣"
    bpy.ops.cc.batch_mark(action="REMOVE")
    assert settings.selected() == rows[1:]
    settings.query = "HAIL 2"
    bpy.ops.cc.batch_mark(action="ADD")
    assert settings.selected() == rows[1:]
    bpy.ops.cc.batch_mark(action="CLEAR")
    assert not settings.selected()
    proxy = cloth["cc_vehicle"]
    old_name = proxy.name
    del proxy["cc_source_vehicle"]
    proxy.name = "车身 A Exterior Collision.001"
    bpy.context.view_layer.update()
    with SNAP["resolve"](rows[0]):
        assert rows[0]["vehicle"] == "车身 A"
        assert rows[0]["match"] == "碰撞壳唯一重叠车体"
    proxy["cc_source_vehicle"] = bpy.data.objects["车身 A"]
    proxy.name = old_name
    bad = dict(rows[0], frame=33)
    job = batch([bad, *rows])
    assert job.counts == {"failed": 1, "success": 2}, job.counts
    assert before == state()
    target = ROOT / "HAIL 车衣_车身 A_第2帧.zip"
    fit = read_atlas(target)
    assert "S001" in fit.find("{*}desc").text
    assert "第 2 帧" in "".join(fit.itertext())
    other = read_atlas(ROOT / "hail 2_仅布料_第9帧.zip")
    assert "第 9 帧" in "".join(other.itertext())
    assert "距车身" not in "".join(other.itertext())
    original = target.read_bytes()
    assert batch(SNAP["discover"](bpy.context)).counts == {"skipped": 2}
    assert target.read_bytes() == original
    replace = batch(SNAP["discover"](bpy.context)[:1], "REPLACE")
    assert replace.counts == {"success": 1}
    assert Path(replace.items[0]["backup"]).read_bytes() == original
    assert before == state()
    bpy.context.scene.frame_end = 6
    cloth.modifiers["布料"].point_cache.frame_end = 8
    for mode, frame in [("CURRENT", 2), ("CACHE", 8), ("END", 6), ("CUSTOM", 4)]:
        selected = SNAP["plan_frames"](SNAP["discover"](bpy.context)[:1], mode, 4)
        assert selected[0]["frame"] == frame and selected[0]["seek"] == (mode != "CURRENT")
    source = bpy.data.filepath
    previous_frame = target.read_bytes()
    custom = batch(selected)
    assert custom.counts == {"success": 1}
    assert not list(custom.report.glob("*.blend*"))
    log = (custom.report / "0001.log").read_text(encoding="utf-8", errors="replace")
    assert all(f"模拟 {i}/4 帧" in log for i in range(1, 5)), log
    assert "第 4 帧" in "".join(read_atlas(ROOT / "HAIL 车衣_车身 A_第4帧.zip").itertext())
    assert target.read_bytes() == previous_frame
    assert before == state() and source == bpy.data.filepath
    print("BATCH_CHECK_OK", flush=True)


if __name__ == "__main__":
    check()
