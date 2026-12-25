"""Blender background worker. One isolated scene per vehicle and sewing pattern."""

import json
import pathlib
import runpy
import sys
from math import pi

import bpy
import numpy as np
from mathutils import Matrix, Vector

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts/blender"
OUT = pathlib.Path(sys.argv[sys.argv.index("--") + 1]).resolve()
job = json.loads((OUT / "input.json").read_text(encoding="utf8"))


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def append_car(model):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(ROOT / model["file"]), link=False) as (src, dst):
        require(model["name"] in src.objects, "模型已更名，请刷新索引")
        dst.objects = [model["name"]]
    car = dst.objects[0]
    bpy.context.collection.objects.link(car)
    car.hide_viewport = car.hide_render = car.hide_select = False
    car.hide_set(False)
    car.select_set(True)
    bpy.context.view_layer.objects.active = car
    bpy.context.view_layer.update()
    require(car.type == "MESH" and not car.parent, "需要独立整车网格")
    if model.get("asset_id"):
        require(car.get("model_asset_id") == model["id"], "单车永久 ID 不符")
        inspect = runpy.run_path(
            str(pathlib.Path(__file__).with_name("catalog_blender.py"))
        )["_geometry_digest"]
        require(inspect(car) == model["sha256"], "单车几何指纹不符")
        car["task_dimension_id"] = model.get("vehicle_id") or ""
    for mod in list(car.modifiers):
        if mod.type == "COLLISION":
            car.modifiers.remove(mod)
    turns = int(model.get("length_axis") == "X") + 2 * int(job.get("reverse", False))
    if turns:
        car.matrix_world = Matrix.Rotation(turns * pi / 2, 4, "Z") @ car.matrix_world
        bpy.context.view_layer.update()
    corners = [car.matrix_world @ Vector(p) for p in car.bound_box]
    lo, hi = (Vector(fn(p[i] for p in corners) for i in range(3)) for fn in (min, max))
    car.location -= Vector(((hi.x + lo.x) / 2, (hi.y + lo.y) / 2, lo.z))
    bpy.context.view_layer.update()
    require(
        abs(max(car.dimensions) * 1000 - float(model["length_mm"])) < 3,
        "模型尺寸与索引不符，请核对模型及单位",
    )
    correction = model.get("calibration")
    if correction and model.get("vehicle_id") == correction["dimension_id"]:
        target = correction["length_mm"]
        ratio = target / model["length_mm"]
        require(
            model.get("sha256") == correction["source_sha256"]
            and (model.get("vehicle") or {}).get("length_mm") == target
            and 0.90 <= ratio <= 1.10,
            "车身或规格已改变，请复核模型校准值",
        )
        car.scale *= ratio
        car["calibration_ratio"] = ratio
        bpy.context.view_layer.update()
        require(abs(max(car.dimensions) * 1000 - target) < 3, "模型等比校准失败")
    car["library_source"] = model["file"]
    return car


def snapshot(obj, name):
    e = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    v = np.array([tuple(e.matrix_world @ x.co) for x in e.data.vertices])
    require(
        len(v) and np.isfinite(v).all() and np.ptp(v, axis=0).max() < 30, "模拟网格异常"
    )
    e.data.calc_loop_triangles()
    np.savez(
        OUT / name, v=v, t=np.array([list(x.vertices) for x in e.data.loop_triangles])
    )
    return e, v


def main():
    car = append_car(job["model"])
    mirror_mode = job.get("mirror_mode", "KEEP")
    shell = runpy.run_path(str(SCRIPTS / "200_collision_exterior.py"))["main"](
        mirror_mode=mirror_mode
    )
    require(
        shell["cc_source_vehicle"] == car and shell["mirror_mode"] == mirror_mode, "外包络生成失败"
    )
    shell["cc_axis_local"] = tuple(
        shell.matrix_world.inverted_safe().to_3x3() @ Vector((0, 1, 0))
    )
    print("PROXY", shell.name, shell["mirror_cells_removed"], flush=True)
    workflow = runpy.run_path(str(SCRIPTS / "000_svg_to_cloth.py"))
    cloth = workflow["run_workflow"](ROOT / job["pattern"]["file"], vehicle_only=True,
                                     front_mode="MODEL" if job.get("reverse") else "AUTO")
    require(cloth.get("cc_vehicle") == shell, "版型未关联到指定外包络，已中止")
    colliders = [
        o
        for o in bpy.context.scene.objects
        if any(m.type == "COLLISION" for m in o.modifiers)
    ]
    require(colliders == [shell], "场景碰撞对象异常")
    mod = next(m for m in cloth.modifiers if m.type == "CLOTH")
    pool = mod.collision_settings.collection
    require(
        mod.collision_settings.use_collision
        and (not pool or shell.name in pool.all_objects),
        "布料未启用指定碰撞体",
    )
    cache = mod.point_cache
    bpy.context.view_layer.objects.active = cloth
    print("BAKING", cache.frame_start, cache.frame_end, flush=True)
    with bpy.context.temp_override(
        point_cache=cache, object=cloth, active_object=cloth
    ):
        bpy.ops.ptcache.bake(bake=True)
    require(cache.is_baked, "烘焙未完成")
    bpy.context.scene.frame_set(cache.frame_end)
    _, body = snapshot(car, "truck")
    evaluated, vertices = snapshot(cloth, "cover")
    hems = {}
    for key in ("TOP_FRONT", "TOP_REAR", "LEFT", "RIGHT"):
        group = cloth.vertex_groups.get("HEM_" + key)
        if group:
            ids = [
                x.index
                for x in evaluated.data.vertices
                if any(g.group == group.index and g.weight > 0.1 for g in x.groups)
            ]
            if ids:
                hems[key] = round(
                    float(np.median(vertices[ids, 2]) - body[:, 2].min()) * 1000
                )
    metrics = {
        "scene": bpy.context.scene.name,
        "layer": bpy.context.view_layer.name,
        "cloth": cloth.name,
        "vehicle": car.name,
        "hem": hems,
        "mirror_mode": shell["mirror_mode"],
        "mirror_cells": shell["mirror_cells_removed"],
        "frame": cache.frame_end,
        "pin": mod.settings.pin_stiffness,
        "proxy": shell.name,
    }
    (OUT / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False), encoding="utf8"
    )
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "result.blend"), compress=True)
    bpy.ops.wm.open_mainfile(
        filepath=str(OUT / "result.blend"), load_ui=False, use_scripts=False
    )
    saved = next(
        m for o in bpy.context.scene.objects for m in o.modifiers if m.type == "CLOTH"
    )
    require(
        saved.point_cache.is_baked
        and bpy.context.scene.frame_current == metrics["frame"],
        "工程缓存复核失败",
    )
    print("VERIFIED", metrics, flush=True)


if __name__ == "__main__":
    main()
