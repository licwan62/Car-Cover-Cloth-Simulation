"""Run inside a private windowed Blender instance, on a saved bake."""

import runpy
import traceback
from pathlib import Path

import bpy


def export():
    folder = Path(bpy.data.filepath).parent
    try:
        script = Path(__file__).resolve().parents[1] / "blender/301_export_six_views.py"
        api = runpy.run_path(str(script))
        cloth = next(
            o
            for o in bpy.context.scene.objects
            if any(m.type == "CLOTH" and m.point_cache.is_baked for m in o.modifiers)
        )
        bpy.context.view_layer.objects.active = cloth
        cloth.select_set(True)
        window, area, region, _space = api["find_viewport"]()
        with bpy.context.temp_override(window=window, area=area, region=region):
            path = api["export_views"](
                folder, "atlas301", fit_check=True, body_visibility=60
            )
        data = Path(path).read_bytes()
        if data.count(b"<image") != 6 or b"data:image/png" not in data:
            raise ValueError("301 did not generate six embedded images")
        temp = folder / "atlas.tmp"
        temp.write_bytes(data)
        temp.replace(folder / "301.svg")
    except Exception:  # noqa: BLE001 - return to fallback preview after any Blender error
        traceback.print_exc()
    finally:
        bpy.ops.wm.quit_blender()


bpy.app.timers.register(export, first_interval=1.0)
