"""Read-only Blender worker for catalog.py. Run via its refresh command."""

import hashlib
import json
import re
import sys
from array import array
from pathlib import Path


def _geometry_digest(obj):
    # Ignore translations, material slots and unrelated edits to the .blend file.
    mesh = obj.data
    digest = hashlib.sha256()
    digest.update(repr(tuple(tuple(row) for row in obj.matrix_world.to_3x3())).encode())
    for items, field, length, kind in (
        (mesh.vertices, "co", 3, "f"),
        (mesh.loops, "vertex_index", 1, "i"),
        (mesh.polygons, "loop_start", 1, "i"),
    ):
        data = array(kind, [0]) * (len(items) * length)
        items.foreach_get(field, data)
        digest.update(data)
    return digest.hexdigest()


def _inspect(obj, scene, relative):
    from mathutils import Vector

    if obj.type != "MESH" or not obj.data.polygons:
        raise ValueError("不是有面的网格")
    if obj.library or obj.parent:
        raise ValueError("外链或仍带父级，不能作为独立整车")
    if (
        any(m.type == "CLOTH" for m in obj.modifiers)
        or re.search(r"collision|proxy|_cloth|^panel_", obj.name, re.IGNORECASE)
        or any(g.name.startswith("HEM_") for g in obj.vertex_groups)
    ):
        raise ValueError("布料或碰撞代理")
    if abs(scene.unit_settings.scale_length - 1.0) > 1e-6:
        raise ValueError("场景单位与套车流程的 1 BU = 1 m 不一致")
    # Object.dimensions is in local axes, even for a 90° quaternion rotation.
    matrix = obj.matrix_world.to_3x3()
    corners = [matrix @ Vector(corner) for corner in obj.bound_box]
    x, y, z = (round((max(values) - min(values)) * 1000) for values in zip(*corners))
    if abs(max(obj.dimensions) * 1000 - max(x, y, z)) > 2:
        raise ValueError("世界坐标长轴不平行于坐标轴，需先标准化")
    # Reject unscaled imports and fragments; retain vans taller than their width.
    if not (1000 <= max(x, y) <= 30000 and min(x, y) >= 500 and 500 <= z < max(x, y)):
        raise ValueError(f"尺寸异常 {x} × {y} × {z} mm，检查 Resize 和单位")
    warnings = []
    if x > y:
        warnings.append("长轴为 X，需核对车头方向")
    if any(abs(value - 1) > 1e-5 for value in obj.scale):
        warnings.append("存在未应用的缩放")
    if "伪" in obj.name:
        warnings.append("名称标为伪车型")
    if obj.modifiers:
        warnings.append("已有修改器 " + ", ".join(m.type for m in obj.modifiers))
    return {
        "name": obj.name,
        "file": relative,
        "category": Path(relative).stem,
        "scene": scene.name,
        "collections": sorted(c.name for c in obj.users_collection),
        "length_mm": max(x, y),
        "width_mm": min(x, y),
        "height_mm": z,
        "length_axis": "X" if x > y else "Y",
        "vertices": len(obj.data.vertices),
        "faces": len(obj.data.polygons),
        "warnings": warnings,
        "sha256": _geometry_digest(obj),
    }


def main(root, destination):
    import bpy

    models, issues, sources = [], [], []
    for path in sorted((root / "blender/collection").glob("*.blend")):
        relative = path.relative_to(root).as_posix()
        before = path.stat()
        if "FINISHED" not in bpy.ops.wm.open_mainfile(
            filepath=str(path), load_ui=False, use_scripts=False
        ):
            raise RuntimeError(f"不能打开 {relative}")
        if path.stat().st_mtime_ns != before.st_mtime_ns:
            raise RuntimeError(f"扫描期间工程有变动 {relative}")
        sources.append(
            {
                "file": relative,
                "bytes": before.st_size,
                "mtime_ns": str(before.st_mtime_ns),
            }
        )
        for obj in sorted(bpy.data.objects, key=lambda o: o.name):
            scenes = list(obj.users_scene)
            try:
                if not scenes:
                    raise ValueError("未关联到场景")
                if len({s.unit_settings.scale_length for s in scenes}) > 1:
                    raise ValueError("场景单位冲突")
                models.append(_inspect(obj, scenes[0], relative))
            except ValueError as exc:
                issues.append(f"{relative} / {obj.name} — {exc}")
    result = {
        "models": models,
        "issues": issues,
        "blends": sources,
        "blender": bpy.app.version_string,
    }
    destination.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(*(Path(arg) for arg in sys.argv[sys.argv.index("--") + 1 :]))
