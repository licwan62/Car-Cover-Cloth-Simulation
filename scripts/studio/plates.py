"""Blender background: 301 six-view layout with a Cycles material pass."""

import runpy
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Matrix, Vector

api = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "blender/301_export_six_views.py")
)
export = api["fit_tools"]()["export_atlas"]
out = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
out.mkdir(parents=True, exist_ok=True)
scene = bpy.context.scene
cam = scene.camera
cloth = scene.objects["01 | Fitted textile"]
bpy.context.view_layer.objects.active = cloth
devices = bpy.context.preferences.addons["cycles"].preferences
devices.compute_device_type = "OPTIX"
devices.refresh_devices()
for d in devices.devices:
    d.use = d.type == "OPTIX"
scene.cycles.device = "GPU"
scene.cycles.samples = 16
points = np.array([tuple(v) for v in cloth.bound_box])
points = np.vstack([points, points * [1, 1, 0]])
fit = SimpleNamespace(
    points=points,
    span=np.ptp(points, axis=0),
    mm=1000,
    center=points.mean(0),
    sections={},
    vehicle=True,
    floor=0,
)


def cycles(context, fit, output, sewing, suffix, plates, *args, **kwargs):
    for row in plates:
        for angle, label, axes, center, w, h, _ in row:
            file = output / (angle + ".png")
            if angle == "LEFT_FRONT_HIGH":
                # Keep the original slightly elevated front three-quarter view exactly.
                shutil.copyfile(Path(bpy.data.filepath).with_name("hero.png"), file)
                continue
            if file.exists() and file.stat().st_size > 1000:
                continue
            rear = angle == "RIGHT_REAR_LOW"
            if rear:
                # Keep the camera above the shadow catcher, below the centre of the car.
                z = Vector(axes[2])
                z.z = -0.024
                z.normalize()
                cam.rotation_euler = (-z).to_track_quat("-Z", "Y").to_euler()
                cam.data.type = "PERSP"
                cam.data.lens = 82
                cam.location = Vector(center) + z * (max(fit.span) * 2.8)
            else:
                cam.data.type = "ORTHO"
                cam.data.ortho_scale = max(w, h * 1.7) * 0.00108
                cam.rotation_euler = Matrix(axes.T.tolist()).to_euler()
                cam.location = Vector(center) + Vector(axes[2]) * 12
            scene.render.resolution_x = 1326
            scene.render.resolution_y = 780
            scene.render.filepath = str(file)
            bpy.ops.render.render(write_still=True)


export.__globals__["write_plates"] = cycles
# The studio car faces -Y, driver's side +X.
export(bpy.context, out, "studio", "SIX_VIEWS", 6, "16", 1, -1, fit=fit)
