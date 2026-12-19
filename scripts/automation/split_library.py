"""Build standalone vehicle assets in an empty staging directory, never in collection.
Run via blender -b --factory-startup --disable-autoexec --python-exit-code 1
-P scripts/automation/split_library.py -- PLAN.json STAGING
"""

import hashlib
import json
import re
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
from catalog_blender import _inspect


def checksum(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(file, item):
    if "FINISHED" not in bpy.ops.wm.open_mainfile(
        filepath=str(file), load_ui=False, use_scripts=False
    ):
        raise ValueError(file)
    if len(bpy.data.objects) != 1:
        raise ValueError(f"非单车工程 {file}")
    car = bpy.data.objects[item["label"]]
    r = _inspect(car, bpy.context.scene, file.name)
    if car.get("model_asset_id") != item["id"] or r["sha256"] != item["sha256"]:
        raise ValueError(f"模型身份或几何变化 {file}")
    if car.get("a0_candidate_id", "") != (item["spec"] or {}).get("id", ""):
        raise ValueError("候选身份不一致")
    return r


def split(item, stage):
    mid = item["id"]
    if not re.fullmatch(r"m-[a-f0-9]{20,32}", mid) or re.search(
        r'[\\/:*?"<>|]', item["label"]
    ):
        raise ValueError(mid)
    directory = (stage / mid).resolve()
    if directory.parent != stage:
        raise ValueError(directory)
    directory.mkdir(exist_ok=True)
    p = directory / (item["label"] + ".blend")
    info = directory / "asset.json"
    if info.exists():
        done = json.loads(info.read_bytes())
        if done["file_sha256"] != checksum(p) or any(
            done[k] != v for k, v in item.items()
        ):
            raise ValueError("已有不同版本 " + mid)
        verify(p, item)
        return
    if p.exists():
        raise FileExistsError(p)
    src = item["origins"][0]
    source = (ROOT / src["file"]).resolve()
    if (
        not source.is_relative_to((ROOT / "blender").resolve())
        or source.suffix != ".blend"
    ):
        raise ValueError(source)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(source), link=False) as (available, lib):
        if src["name"] not in available.objects:
            raise ValueError(src)
        lib.objects = [src["name"]]
    obj = lib.objects[0]
    scene = bpy.context.scene
    scene.collection.objects.link(obj)
    scene.unit_settings.system = "METRIC"
    obj.hide_render = obj.hide_viewport = obj.hide_select = False
    obj.hide_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    before = _inspect(obj, scene, src["file"])
    if before["sha256"] != item["sha256"]:
        raise ValueError("源网格与清单不一致 " + mid)
    obj.name = item["label"]
    if obj.name != item["label"]:
        raise ValueError("命名被截断")
    coords = [obj.matrix_world @ Vector(p) for p in obj.bound_box]
    obj.location -= Vector(
        [(min(v) + max(v)) / 2 if i < 2 else min(v) for i, v in enumerate(zip(*coords))]
    )
    bpy.context.view_layer.update()
    car = item["spec"] or {}
    for key, val in {
        "model_asset_id": mid,
        "source_object": src["name"],
        "source_file": src["file"],
        "a0_candidate_id": car.get("id", ""),
        "a0_version": item["a0_version"],
        "cab": car.get("cab", ""),
        "bed_ft": car.get("bed", ""),
        "market": car.get("market", ""),
        "geometry_sha256": before["sha256"],
        "fingerprint_version": "catalog_blender/v1",
        "review_at_import": item["review"],
    }.items():
        obj[key] = val
    missing = []
    for img in bpy.data.images:
        if img.source != "FILE" or img.packed_file:
            continue
        path = Path(bpy.path.abspath(img.filepath))
        if path.drive and not path.drive.startswith("\\") and path.is_file():
            try:
                img.pack()
            except RuntimeError:
                pass
        if not img.packed_file:
            missing.append(img.name)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(
        filepath=str(p), compress=True, copy=True, relative_remap=True
    ):
        raise ValueError(p)
    after = verify(p, item)
    if any(
        after[k] != before[k]
        for k in ["length_mm", "width_mm", "height_mm", "faces", "vertices"]
    ):
        raise ValueError("几何复核失败 " + mid)
    meta = dict(item, mesh=after, file_sha256=checksum(p), missing_images=missing)
    info.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print("VERIFIED", mid, p.name, flush=True)


if __name__ == "__main__":
    plan, stage = [Path(t).resolve() for t in sys.argv[sys.argv.index("--") + 1 :]]
    if stage.is_relative_to(ROOT / "blender"):
        raise ValueError("请使用独立暂存目录")
    batch = json.loads(plan.read_bytes())
    for row in batch:
        split(row, stage)
    print("COMPLETE", len(batch))
