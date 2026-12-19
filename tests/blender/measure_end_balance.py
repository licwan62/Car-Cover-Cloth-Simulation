"""Compare front/rear hem heights on a lightweight BMW X5 convex collision proxy."""
from pathlib import Path
import runpy
import sys
from time import perf_counter
import xml.etree.ElementTree as ET

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
svg = Path(sys.argv[sys.argv.index("--") + 1])
with bpy.data.libraries.load(str(root / "blender/cars/suv.blend")) as (_, data):
    data.objects = ["2020 BMW X5"]
car, = data.objects
xyz = np.empty(len(car.data.vertices) * 3, dtype=np.float32)
car.data.vertices.foreach_get("co", xyz)
xyz = xyz.reshape(-1, 3) * np.array(car.scale)
xyz -= (xyz.min(axis=0) + xyz.max(axis=0)) / 2
# Default SVG front is at negative world Y. The hood is lower than the rear.
if xyz[xyz[:, 1] < -1.6, 2].max() > xyz[xyz[:, 1] > 1.6, 2].max():
    xyz[:, :2] *= -1
directions = np.random.default_rng(42).normal(size=(256, 3))
hull = xyz[:0]
for block in np.array_split(xyz, 32):
    hull = np.concatenate((hull, block))
    ids = np.unique((hull @ directions.T).argmax(axis=0))
    hull = hull[ids]
mesh = bpy.data.meshes.new("X5 hull")
mesh.from_pydata(hull.tolist(), [], [])
proxy = bpy.data.objects.new("X5 proxy", mesh)
bpy.context.collection.objects.link(proxy)
bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = proxy
proxy.select_set(True)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.convex_hull()
bpy.ops.object.mode_set(mode="OBJECT")
workflow = runpy.run_path(str(root / "scripts/blender/000_svg_to_cloth.py"))
if "--pull-mm" in sys.argv:
    def load_with_pull(script, name):
        module = workflow["_load_script"](script, name)
        if script == "003_cloth_setup.py":
            module["ROOF_FRONT_PULL_MM"] = float(sys.argv[sys.argv.index("--pull-mm") + 1])
        return module
    workflow["run_workflow"].__globals__["_load_script"] = load_with_pull
start = perf_counter()
obj = workflow["run_workflow"](svg, fast="--fast" in sys.argv, level="--no-level" not in sys.argv)
print(f"Build {perf_counter()-start:.2f}s, steps {obj['cloth_quality_steps']}")
springs = np.array([e.vertices[:] for e in obj.data.edges if e.is_loose])
assert obj["cloth_placement_vehicle"] == proxy.name
scene = bpy.context.scene
paths = list(ET.parse(svg).getroot()[1])
color_joins = []
for a, b in zip(paths[::2], paths[1::2]):
    names = [p.get("id") for p in (a, b)]
    for side in ("UPPER", "LOWER"):
        if {name.split("_")[1] for name in names} == {side + "WHITE", side + "GREY"}:
            color_joins.append(names)
print("Roof contact:", obj["cloth_roof_surface_contact"], "pull mm:", obj["cloth_roof_front_pull_mm"])
start = perf_counter()
for frame in range(scene.frame_start, scene.frame_end + 1):
    scene.frame_set(frame)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if frame == scene.frame_start + 9:
        points = np.array([v.co[:] for v in ev.data.vertices])
        gap = np.linalg.norm(points[springs[:, 0]] - points[springs[:, 1]], axis=1) * 1000
        print("Stitch gap p95 / max (mm)", np.percentile(gap, [95, 100]))
    if frame not in (1, 10, 12, 15, scene.frame_end):
        continue
    def height(name):
        group = obj.vertex_groups[name].index
        return np.mean([(ev.matrix_world @ v.co).z for v in ev.data.vertices
                        if any(g.group == group and g.weight > 0 for g in v.groups)]) * 1000
    front, rear = map(height, ("HEM_TOP_FRONT", "HEM_TOP_REAR"))
    assert np.isfinite(front + rear)
    print(f"BALANCE {frame}: front {front:.1f} rear {rear:.1f} delta {front-rear:.1f} mm", flush=True)
    if frame == scene.frame_end:
        for names in color_joins:
            ids = {obj.vertex_groups[name].index for name in names}
            points = np.array([ev.matrix_world @ v.co for v in ev.data.vertices
                               if any(g.group in ids for g in v.groups)])
            slope = np.polyfit(-points[:, 1], points[:, 2], 1)[0]
            print(names[0], "side seam slope (mm/m)", round(slope * 1000, 2))
print(f"Playback {perf_counter()-start:.2f}s")
