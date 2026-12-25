"""Discover without evaluating scenes. Freeze only the requested pair on the UI thread."""

import runpy
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path

import bpy

FIT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "_fit_views.py"))


def is_cloth(obj):
    return (obj.type == "MESH" and not obj.get("car_cover_generated_collision_proxy")
            and not any(m.type == "COLLISION" for m in obj.modifiers)
            and FIT["is_cover"](obj))


def caches(obj):
    return [modifier.point_cache for modifier in obj.modifiers
            if modifier.type == "CLOTH" and modifier.show_viewport]


def discover(context):
    rows = []
    for scene in bpy.data.scenes:
        for obj in scene.objects:
            if is_cloth(obj):
                points = caches(obj)
                rows.append({
                    "scene": scene.name, "scene_id": scene.session_uid, "cloth": obj.name,
                    "object_id": obj.session_uid, "frame": scene.frame_current,
                    "subframe": scene.frame_subframe, "current": scene == context.scene,
                    "end": scene.frame_end, "cloth_end": min((p.frame_end for p in points), default=scene.frame_end),
                    "baked": [p.is_baked for p in points],
                })
    counts = Counter(row["cloth"].casefold() for row in rows)
    for row in rows:
        row["shared"] = counts[row["cloth"].casefold()] > 1
    return sorted(rows, key=lambda row: (not row["current"], row["scene"].casefold(), row["cloth"].casefold()))


def plan_frames(items, mode, number):
    for item in items:
        item["original_frame"] = item["frame"]
        item["original_subframe"] = item["subframe"]
        if mode != 'CURRENT':
            item["frame"] = {"END": item["end"], "CACHE": item["cloth_end"], "CUSTOM": number}[mode]
            item["subframe"] = 0.0
        item["seek"] = (item["frame"] != item["original_frame"] or item["subframe"] != item["original_subframe"]
                        or (mode != "CURRENT" and False in item["baked"]))
    return items


def vehicle(context, graph, cloth):
    scene = context.scene
    name = cloth.get("cloth_placement_vehicle")
    linked = cloth.get("cc_vehicle") or (scene.objects.get(name) if name else None)
    if linked:
        source = linked.get("cc_source_vehicle")
        if not source and linked.get("car_cover_generated_collision_proxy"):
            # Legacy copies can have unrelated suffixes, e.g. shell .001 and body .004.
            # Compare with the shell first, even before the cover has fallen onto it.
            bodies = FIT["vehicle_candidates"](context, graph, linked, None)
            if len(bodies) == 1:
                return bodies[0][1], "碰撞壳唯一重叠车体"
            exact = [obj for _, obj in bodies if obj.name == linked.name.removesuffix(" Exterior Collision")]
            if len(exact) == 1:
                return exact[0], "碰撞壳同名重叠车体"
            linked = None
        car = source or linked
        if (car and car.type == "MESH" and scene.objects.get(car.name) == car and not FIT["is_cover"](car)
                and not car.get("car_cover_generated_collision_proxy")):
            return car, "车衣绑定"
    candidates = FIT["vehicle_candidates"](context, graph, cloth, None)
    if len(candidates) == 1:
        return candidates[0][1], "唯一重叠车体"
    if candidates:
        return None, "存在多个重叠车体，请核对绑定"
    return None, "未找到重叠车体"


def freeze(path, graph, scene, cloth, car):
    # Write meshes only: no modifiers, collision pointers, scene, or simulation caches.
    # New meshes retain evaluated weights, UVs and material nodes. Never edit originals.
    with ExitStack() as cleanup:
        meshes = set()

        def capture(obj, fabric):
            evaluated = obj.evaluated_get(graph)
            if not evaluated.is_evaluated or not evaluated.data.polygons:
                raise ValueError(f"{obj.name} 在当前视图层无法求值或没有面")
            matrix = [list(row) for row in evaluated.matrix_world]
            mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=fabric, depsgraph=graph)
            cleanup.callback(bpy.data.meshes.remove, mesh)
            if fabric:
                # The frozen mesh has no undeformed coordinates for unit calibration.
                mm = scene.unit_settings.scale_length * 1000
                mesh["cc_flat_mm_per_unit"] = FIT["pattern_scale"](obj, mm) or 0.
                for i, slot in enumerate(obj.material_slots):
                    if slot.link == 'OBJECT' and i < len(mesh.materials):
                        mesh.materials[i] = slot.material
            else:
                mesh.materials.clear()
            meshes.add(mesh)
            return {"mesh": mesh.name, "matrix": matrix}

        data = {"scale": scene.unit_settings.scale_length, "cover": capture(cloth, True)}
        if "cc_longitudinal" in cloth:
            data["axis"] = list(cloth["cc_longitudinal"])
        if car:
            data["body"] = capture(car, False)
        bpy.data.libraries.write(str(path), meshes, path_remap='ABSOLUTE', fake_user=True)
        return data


def scene_copy(path, scene):
    # libraries.write({scene}) strips Blender's internal point caches. A full
    # save-copy retains the bake. All workers in this batch share this one file.
    if any(p.use_disk_cache or p.use_external for obj in scene.objects for p in caches(obj)):
        raise ValueError("场景使用磁盘或外部布料缓存，请在目标帧用「当前帧」导出")
    if not path.exists():
        tmp = path.with_name("saving.blend")
        result = bpy.ops.wm.save_as_mainfile(filepath=str(tmp), copy=True,
                                             compress=False, relative_remap=True)
        if 'FINISHED' not in result:
            raise RuntimeError("无法保存跨帧导出的临时工程副本")
        tmp.replace(path)
    return {"source": str(path)}


@contextmanager
def resolve(item):
    context = bpy.context
    scene = next((s for s in bpy.data.scenes if s.session_uid == item["scene_id"]), None)
    if not scene or scene.name != item["scene"]:
        raise ValueError("场景已被删除或重命名，请重新扫描")
    expected = item.get("original_frame", item["frame"]), item.get("original_subframe", item["subframe"])
    if (scene.frame_current, scene.frame_subframe) != expected:
        raise ValueError("扫描后帧号已改变，请停在目标帧重新扫描")
    cloth = next((o for o in scene.objects if o.session_uid == item["object_id"]), None)
    if not cloth or cloth.name != item["cloth"] or not is_cloth(cloth) or cloth.mode != 'OBJECT':
        raise ValueError("布料已改变或正在编辑，请重新扫描")
    layers = list(scene.view_layers)
    if scene == context.scene:
        layers.sort(key=lambda layer: layer != context.view_layer)
    layer = next((v for v in layers if v.objects.get(cloth.name) == cloth), None)
    if not layer:
        raise ValueError("所有视图层均排除了此布料，请启用相应集合")
    with context.temp_override(scene=scene, view_layer=layer):
        graph = context.evaluated_depsgraph_get()
        car, reason = vehicle(context, graph, cloth)
        item.update(vehicle=car.name if car else "", match=reason, layer=layer.name)
        if item.get("seek"):
            yield lambda path: scene_copy(path, scene)
        else:
            yield lambda path: freeze(path, graph, scene, cloth, car)
