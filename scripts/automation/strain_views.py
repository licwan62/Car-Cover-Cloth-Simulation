"""Export six matched strain and fit views from an isolated automation/simulate.py job.
Launch a private windowed Blender process with result.blend -P this_file.py.
Uses the flat key before welding, checks against cover.npz, never saves the scene,
and exits Blender. Do not run in an interactive work session.
"""

import json
import runpy
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np

D = Path(bpy.data.filepath).parent


def main():
    try:
        ctx = bpy.context
        obj = next(
            o
            for o in ctx.scene.objects
            if any(m.type == "CLOTH" and m.point_cache.is_baked for m in o.modifiers)
        )
        ctx.view_layer.objects.active = obj
        ctx.view_layer.update()

        job = json.loads((D / "metrics.json").read_text("utf8"))
        car = bpy.data.objects[job["vehicle"]]
        if obj.name != job["cloth"] or ctx.scene.frame_current != job["frame"]:
            raise ValueError("烘焙对象或帧与任务不符")
        api = runpy.run_path(
            str(Path(__file__).resolve().parents[2] / "scripts/blender/_fit_views.py")
        )
        mesh = obj.data
        flat = mesh.shape_keys.key_blocks["Flat pattern (1:1)"]
        points = api["array_of"](flat.data, "co")
        attr = mesh.attributes.get("cc_pattern_xy") or mesh.attributes.new(
            "cc_pattern_xy", "FLOAT_VECTOR", "POINT"
        )
        attr.data.foreach_set("vector", points.ravel())
        mesh["cc_flat_mm_per_unit"] = ctx.scene.unit_settings.scale_length * 1000.0
        mesh.update()
        ctx.view_layer.update()
        env = api["Fit"].__init__.__globals__
        data = {}

        def capture(xyz, edges, normals, flat, seam):
            fold, s, relief = api["fit_fields_original"](
                xyz, edges, normals, flat, seam
            )
            if s is None:
                raise ValueError("缺少有效平铺坐标，无法输出拉伸图")
            data.update(xyz=xyz, stretch=s, seam=seam, fold=fold)
            return fold, s, relief

        api["fit_fields_original"] = env["fit_fields"]
        env["fit_fields"] = capture
        area = next(a for a in ctx.screen.areas if a.type == "VIEW_3D")
        with ctx.temp_override(
            area=area, region=next(r for r in area.regions if r.type == "WINDOW")
        ):
            fit = api["Fit"](ctx, area.spaces.active, car=car)
            tri = api["geometry"](obj.evaluated_get(ctx.evaluated_depsgraph_get()))[1]
            reference = np.load(D / "cover.npz")["v"] * 1000
            if not np.allclose(reference, data["xyz"], atol=0.01, rtol=0):
                raise ValueError("当前网格与末帧快照不符")
            np.savez(D / "fields.npz", **data, tri=tri)
            body = np.load(D / "truck.npz")["v"] * 1000
            span = np.ptp(body, axis=0)
            factor = max(1, span[0] / 2053, span[1] / 4722, span[2] / 1452)
            for mode in ("fit", "stretch"):
                if mode == "stretch":
                    from gpu_extras.batch import batch_for_shader

                    s = data["stretch"]
                    colors = np.array(
                        [
                            [0.13, 0.28, 0.40],
                            [0.12, 0.57, 0.66],
                            [0.99, 0.86, 0.34],
                            [1, 0.43, 0.08],
                            [0.79, 0.06, 0.07],
                            [0.5, 0.0, 0.13],
                        ]
                    )
                    levels = [0, 0.005, 0.01, 0.018, 0.027, 0.04]
                    rgb = np.stack([np.interp(s, levels, c) for c in colors.T], 1)
                    rgb[data["seam"]] = [0.55, 0.61, 0.66]
                    fit.surface = batch_for_shader(
                        fit.solid,
                        "TRIS",
                        {
                            "pos": fit.xyz,
                            "color": np.column_stack([rgb, np.ones(len(s))]).astype(
                                "f"
                            ),
                        },
                        indices=tri,
                    )
                    fit.wires = None
                    fit.seam_layers = []
                    fit.trim = {}
                for key, d, w, h in [
                    ("front", [0, -1, 0], 2580, 1760),
                    ("rear", [0, 1, 0], 2580, 1760),
                    ("left", [1, 0, 0], 5300, 2020),
                    ("right", [-1, 0, 0], 5300, 2020),
                    ("high", [1, -1.5, 0.95], 5300, 3650),
                    ("low", [-1, 1.5, -0.55], 5300, 3050),
                ]:
                    z = np.array(d) / np.linalg.norm(d)
                    x = np.cross([0, 0, 1], z)
                    x /= np.linalg.norm(x)
                    axes = np.array([x, np.cross(z, x), z])
                    (D / f"{mode}-{key}.png").write_bytes(
                        fit.draw(
                            axes,
                            np.array([0, 0, 750 * factor]) / fit.mm,
                            w * factor / fit.mm,
                            h * factor / fit.mm,
                            int(w * 0.41),
                            int(h * 0.41),
                            2,
                        )
                    )
        print("SIX OK", fit.vehicle, fit.has_strain, flush=True)
    except Exception:  # noqa: BLE001 - report callback errors before closing the worker
        traceback.print_exc()
    finally:
        bpy.ops.wm.quit_blender()


if "--strain-worker" not in sys.argv or Path(bpy.data.filepath).name != "result.blend":
    raise RuntimeError("仅供独立套车任务使用，请在命令末尾加 -- --strain-worker")
bpy.app.timers.register(main, first_interval=0.8)
