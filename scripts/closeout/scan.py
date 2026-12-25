"""Background Blender scan. Never save changes to the production scene."""

import json
import runpy
import sys
from pathlib import Path

import bpy

target = Path(sys.argv[sys.argv.index("--") + 1])
patterns = json.loads((target / "patterns.json").read_bytes())
snapshot = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "blender/batch_views/snapshot.py")
)
rows = []
for item in snapshot["discover"](bpy.context):
    scene = bpy.data.scenes[item["scene"]]
    cloth = scene.objects[item["cloth"]]
    src = Path(cloth.get("semantic_sewing_svg", "")).resolve()
    for p in patterns:
        if src != Path(p["sewing"]) or not item["cloth"].startswith(src.stem):
            continue
        item["size"] = p["size"]
        item["materials"] = [m.name for m in cloth.data.materials if m]
        rows.append(item)
        try:
            if src.stat().st_mtime_ns > Path(bpy.data.filepath).stat().st_mtime_ns:
                raise ValueError("缝线文件比工程新")
            if not item["baked"] or not all(item["baked"]):
                raise ValueError("未完成烘焙")
            if item["end"] > item["cloth_end"]:
                raise ValueError("缓存未覆盖末帧")
            layer = next(
                v for v in scene.view_layers if v.objects.get(cloth.name) == cloth
            )
            bpy.context.window.scene = scene
            bpy.context.window.view_layer = layer
            scene.frame_set(item["end"])
            item.update(frame=item["end"], subframe=0, layer=layer.name)
            car, reason = snapshot["vehicle"](
                bpy.context, bpy.context.evaluated_depsgraph_get(), cloth
            )
            if not car:
                raise ValueError(reason)
            item.update(vehicle=car.name, match=reason)
        except Exception as exc:  # noqa: BLE001 - isolate per-item Blender or service errors
            item["error"] = str(exc) or type(exc).__name__
(target / "scan.json").write_text(
    json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8"
)
