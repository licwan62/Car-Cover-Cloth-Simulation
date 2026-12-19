"""Render and verify a single frozen cover in a disposable headless Blender."""

import base64
import json
import runpy
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import bpy
import gpu
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
JOB = runpy.run_path(str(HERE / "job.py"))


def verify(folder, svg):
    root = ET.parse(svg)
    groups = root.findall("{*}g")
    if tuple(g.get("id") for g in groups) != JOB["VIEWS"]:
        raise ValueError("SVG 缺少预期视图")
    for group in groups:
        image = group.find("{*}image")
        uri = image.get("{http://www.w3.org/1999/xlink}href")
        png = (folder / f"{svg.stem}_{group.get('id')}.png").read_bytes()
        if not png.endswith(b'IEND\xaeB`\x82') or base64.b64decode(uri.split(",", 1)[1], validate=True) != png:
            raise ValueError(f"{group.get('id')} 的 PNG 不完整或与图集不一致")


def compress_output(folder, archive, name):
    files = sorted(folder.iterdir())
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as output:
        for path in files:
            output.write(path, f"{name}/{path.name}")
    with ZipFile(archive) as output:
        if output.namelist() != [f"{name}/{path.name}" for path in files] or output.testzip() is not None:
            raise ValueError("ZIP 文件校验失败")


def frozen_pair(work, request, item):
    scene = bpy.context.scene
    scene.unit_settings.scale_length = request["scale"]
    scene.frame_set(item["frame"], subframe=item["subframe"])
    specs = [request["cover"]]
    if item["vehicle"]:
        specs.append(request["body"])
    with bpy.data.libraries.load(str(work / "meshes.blend"), link=False) as (_, data):
        data.meshes = [spec["mesh"] for spec in specs]
    objects = []
    for name, spec, mesh in zip((item["cloth"], item["vehicle"]), specs, data.meshes):
        if mesh is None:
            raise RuntimeError(f"{name} 的快照无法读取")
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.matrix_world = Matrix(spec["matrix"])
        objects.append(obj)
    cover = objects[0]
    if "axis" in request:
        cover["cc_longitudinal"] = request["axis"]
    return cover, objects[1] if len(objects) == 2 else None


def scene_pair(request, item, progress):
    snapshot = runpy.run_path(str(HERE / "snapshot.py"))
    progress(0, f"读取场景 · 第 {item['frame']} 帧")
    with bpy.data.libraries.load(request["source"], link=False) as (_, data):
        data.scenes = [item["scene"]]
    scene = data.scenes[0]
    if scene is None:
        raise ValueError("快照内未找到场景")
    context = bpy.context
    context.window.scene = scene
    context.window.view_layer = scene.view_layers[item["layer"]]
    cover = scene.objects[item["cloth"]]
    caches = snapshot["caches"](cover)
    if [p.is_baked for p in caches] != item["baked"]:
        raise ValueError("临时工程的布料烘焙状态发生变化，已停止此件导出")
    target = item["frame"]
    live = [p for p in caches if not p.is_baked]
    if live:
        first = min(p.frame_start for p in live)
        last = min(target, max(p.frame_end for p in live))
        for frame in range(first, last + 1):
            progress(0, f"模拟 {frame}/{last} 帧")
            scene.frame_set(frame)
    if not live or target != scene.frame_current:
        progress(0, f"定位第 {target} 帧")
        scene.frame_set(target)
    graph = context.evaluated_depsgraph_get()
    car, item["match"] = snapshot["vehicle"](context, graph, cover)
    item["vehicle"] = car.name if car else ""
    return cover, car


def render(work, progress):
    request = json.loads((work / "request.json").read_text(encoding="utf-8"))
    item, options = request["item"], request["options"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    tools = runpy.run_path(str(HERE.parent / "_fit_views.py"))
    defaults = runpy.run_path(str(HERE.parent / "301_export_six_views.py"))
    if "source" in request:
        cover, car = scene_pair(request, item, progress)
        target = JOB["output_path"](Path(request["root"]), item, options)
        if options["mode"] == "SKIP" and JOB["existing_output"](target, zip_output=options.get("zip_output", True)):
            progress(0, "跳过已有", skipped=True, match=item["match"], vehicle=item["vehicle"])
            return None
    else:
        cover, car = frozen_pair(work, request, item)
    bpy.context.view_layer.objects.active = cover
    bpy.context.view_layer.update()
    progress(0, "分析车衣网格")
    gpu.init()
    fit = tools["Fit"](bpy.context, None, car=car, cloth_only=car is None)
    folder = work / "output"
    folder.mkdir()
    svg = tools["export_atlas"](
        bpy.context, folder, item["cloth"], "SIX_VIEWS", 6, options["quality"],
        defaults["LEFT_SIGN"], defaults["FRONT_SIGN"], options["visibility"] / 100,
        fit=fit, progress=progress, prefix="SIX_VIEWS")
    progress(6, "校验图集")
    verify(folder, svg)
    if options.get("zip_output", True):
        progress(6, "压缩并校验 ZIP")
        compress_output(folder, work / "output.zip", JOB["folder_name"](item))
    return item


def main(work):
    def progress(view, label, **extra):
        text = f"{view}/6 · {label}" if view else label
        JOB["write_json"](work / "status.json", dict(view=view, status=text, **extra))
        print(text, flush=True)

    try:
        item = render(work, progress)
        if item:
            progress(6, "校验通过", verified=True, match=item["match"], vehicle=item["vehicle"])
    except Exception as exc:
        progress(0, "渲染失败", error=str(exc) or type(exc).__name__)
        raise


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
