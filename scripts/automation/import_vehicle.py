"""Import an isolated Sketchfab GLB with the project's resize operator."""

import json
import math
import runpy
import struct
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).parent))
from split_library import ROOT, _inspect, checksum, verify


def preview(car, folder, mesh):
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = 1040
    scene.render.resolution_y = 520
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.display.render_aa = "8"
    look = scene.display.shading
    look.light = "STUDIO"
    look.color_type = "SINGLE"
    look.single_color = (0.54, 0.64, 0.71)
    look.show_cavity = True
    look.cavity_type = "BOTH"
    scene.view_settings.view_transform = "Standard"
    cam = bpy.data.cameras.new("Review")
    camera = bpy.data.objects.new("Review", cam)
    scene.collection.objects.link(camera)
    scene.camera = camera
    cam.type = "ORTHO"
    center = Vector((0, 0, mesh["height_mm"] / 2000))
    for file, axis, factor in [
        ("side.webp", (12, 0, 0), 1.07),
        ("rear.png", (-12, 6, 3), 1.32),
    ]:
        camera.location = center + Vector(axis)
        camera.rotation_euler = (
            (center - camera.location).to_track_quat("-Z", "Y").to_euler()
        )
        cam.ortho_scale = max(mesh["length_mm"], mesh["height_mm"] * 2) * factor / 1000
        scene.render.image_settings.file_format = (
            "WEBP" if file.endswith("webp") else "PNG"
        )
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.filepath = str(folder / file)
        bpy.ops.render.render(write_still=True)


def import_model(job, target):
    spec = job["spec"]
    src = job["source"]
    path = ROOT / "blender/vehicle-sources" / src["uid"] / "original.glb"
    if checksum(path) != src["sha256"]:
        raise ValueError("来源 GLB 校验失败")
    with path.open("rb") as f:
        magic, version, size, n, kind = struct.unpack("<4sIII4s", f.read(20))
        if (
            (magic, version, kind) != (b"glTF", 2, b"JSON")
            or size != path.stat().st_size
            or n > 64 * 1024**2
        ):
            raise ValueError("不是有效的 GLB 2.0")
        meta = json.loads(f.read(n))
        if any(
            "uri" in item for k in ("buffers", "images") for item in meta.get(k, [])
        ):
            raise ValueError("只允许嵌入式 GLB 资源")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(path)):
        raise ValueError("GLB 导入失败")
    bpy.context.view_layer.update()
    objects = [o for o in scene.objects if o.type == "MESH" and o.data.polygons]
    # Only omit the two verified helper half-cubes in this precise GLB revision.
    omitted = []
    if (
        src["sha256"]
        == "acadc644bf2a6a4f25b49bc8a5d39109e951ebfc4673f90995f0519a295fcc66"
    ):
        omitted = [
            o.name
            for o in objects
            if o.name in ("Object_6", "Object_7") and len(o.data.vertices) == 26
        ]
        if len(omitted) != 2:
            raise ValueError("辅助网格变化，需核对")
    keep = [o for o in objects if o.name not in omitted]
    if not keep or any(o.modifiers or o.data.shape_keys for o in keep):
        raise ValueError("缺少静态网格或含骨骼、形变，请单独清理")
    transforms = [(o, o.matrix_world.copy()) for o in keep]
    bounds = [m @ Vector(c) for o, m in transforms for c in o.bound_box]
    dims = [max(x) - min(x) for x in zip(*bounds)]
    if not all(math.isfinite(x) and x > 0 for x in dims) or max(dims[:2]) <= dims[2]:
        raise ValueError("车辆轴向异常")
    turns = int(dims[0] > dims[1]) + 2 * int(job.get("reverse", False))
    rot = Matrix.Rotation(turns * math.pi / 2, 4, "Z")
    for o, m in transforms:
        o.parent = None
        o.matrix_world = rot @ m
        o.select_set(True)
    for o in list(bpy.data.objects):
        if o not in keep:
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.objects.active = keep[0]
    bpy.context.view_layer.update()
    runpy.run_path(str(ROOT / "scripts/blender/resize_vehicle.py"))["register"]()
    if "FINISHED" not in bpy.ops.object.standardize_vehicle(
        target_length_mm=spec["length_mm"], output_name=job["label"], center_ground=True
    ):
        raise ValueError("Resize 失败")
    car = bpy.context.view_layer.objects.active
    bpy.context.view_layer.update()
    mesh = _inspect(car, scene, job["label"] + ".blend")
    if (
        len(bpy.data.objects) != 1
        or car.name != job["label"]
        or mesh["length_axis"] != "Y"
        or abs(mesh["length_mm"] - spec["length_mm"]) > 2
    ):
        raise ValueError("导入后身份、朝向或车长异常")
    if (
        abs(mesh["width_mm"] - spec["width_mm"]) > 600
        or abs(mesh["height_mm"] - spec["height_mm"]) > 250
    ):
        raise ValueError("宽高偏差过大，请先核对场景和实车配置")
    job.update(
        sha256=mesh["sha256"],
        mesh=mesh,
        removed_helpers=omitted,
        source_extents=dims,
        scale_factor=spec["length_mm"] / 1000 / max(dims),
        rotation_deg=turns * 90,
        missing_images=[],
    )
    for k, v in {
        "model_asset_id": job["id"],
        "source_object": src["title"],
        "source_file": job["origins"][0]["file"],
        "a0_candidate_id": spec["id"],
        "a0_version": job["a0_version"],
        "market": spec["market"],
        "cab": spec["cab"],
        "bed_ft": spec["bed"],
        "review_at_import": job["review"],
        "geometry_sha256": mesh["sha256"],
        "fingerprint_version": "catalog_blender/v1",
        "attribution": src["author"],
        "source_url": src["url"],
        "license_url": src["license_url"],
    }.items():
        car[k] = v
    file = target / mesh["file"]
    if file.exists():
        raise FileExistsError(file)
    bpy.ops.wm.save_as_mainfile(filepath=str(file), compress=True, copy=True)
    check = verify(file, job)
    job["file_sha256"] = checksum(file)
    preview(bpy.data.objects[job["label"]], target, check)
    (target / "asset.json").write_text(
        json.dumps(job, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print("VERIFIED", job["id"], check)


if __name__ == "__main__":
    config, target = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    import_model(json.loads(config.read_bytes()), target)
