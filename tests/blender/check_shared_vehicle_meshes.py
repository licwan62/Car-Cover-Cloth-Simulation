"""Run in a disposable Blender: -b --factory-startup --python-exit-code 1 --python <this file>."""

import hashlib
import json
from pathlib import Path
import runpy
import tempfile

import bpy


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/blender/performance/share_vehicle_meshes.py"
entry = runpy.run_path(str(SCRIPT))


def duplicate(obj, name):
    copy = obj.copy()
    copy.data = obj.data.copy()
    copy.name = name
    bpy.context.collection.objects.link(copy)
    return copy


def optimize(path, selection=None):
    temp, process = entry["start_job"](path, selection)
    with temp as folder:
        assert process.wait(timeout=120) == 0, (Path(folder) / "worker.log").read_text(errors="replace")
        return json.loads((Path(folder) / "result.json").read_text(encoding="utf-8"))["merged"]


with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    source = work / "原车.blend"
    destination = work / "副本" / "优化.blend"
    destination.parent.mkdir()
    car = bpy.context.active_object
    car.name = "测试车"
    twin = duplicate(car, "测试车.001")
    different = duplicate(car, "测试车.002")
    different.data.vertices[0].co.x += 0.1
    cloth = duplicate(car, "测试车.003")
    cloth.modifiers.new("布料", 'CLOTH')
    uv = duplicate(car, "测试车.004")
    uv.data.uv_layers.active.uv[0].vector.x += 0.1
    mat = duplicate(car, "测试车.005")
    mat.data.materials.append(bpy.data.materials.new("另一车漆"))
    second_twin = duplicate(car, "测试车.006")
    # A library is outside both the snapshot folder and the chosen output folder.
    linked = bpy.data.objects.new("外部参考", None)
    library = work / "参考库.blend"
    bpy.data.libraries.write(str(library), {linked})
    bpy.data.objects.remove(linked)
    with bpy.data.libraries.load(str(library), link=True) as (_, data):
        data.objects = ["外部参考"]
    bpy.context.scene.collection.objects.link(data.objects[0])
    bpy.ops.wm.save_as_mainfile(filepath=str(source))
    source_hash = hashlib.sha256(source.read_bytes()).digest()
    twin.location.x = 13
    bpy.context.scene["未保存编辑"] = 29
    unused = bpy.data.materials.new("未使用车漆")
    assert car.data != twin.data
    assert optimize(destination, [car.name, twin.name, different.name, cloth.name, uv.name, mat.name]) == 1
    assert bpy.data.filepath == str(source) and car.data != twin.data and not unused.use_fake_user
    assert bpy.context.scene["未保存编辑"] == 29 and twin.location.x == 13
    assert hashlib.sha256(source.read_bytes()).digest() == source_hash
    try:
        entry["start_job"](source, None)
    except ValueError:
        pass
    else:
        raise AssertionError("Source replacement must be rejected")
    bpy.ops.wm.open_mainfile(filepath=str(destination), use_scripts=False)
    meshes = [bpy.data.objects["测试车" + suffix].data for suffix in ("", ".001", ".002", ".003", ".004", ".005", ".006")]
    assert meshes[0] == meshes[1] and len(set(meshes)) == 6
    assert bpy.context.scene["未保存编辑"] == 29 and bpy.data.objects["测试车.001"].location.x == 13
    assert bpy.data.materials.get("未使用车漆")
    external = bpy.data.objects["外部参考"]
    assert not external.is_missing and Path(bpy.path.abspath(external.library.filepath)).resolve() == library
    assert optimize(work / "全工程.blend") == 1
    bpy.ops.wm.open_mainfile(filepath=str(work / "全工程.blend"), use_scripts=False)
    assert optimize(work / "重复运行.blend") == 0
print("Shared mesh export checks passed")
