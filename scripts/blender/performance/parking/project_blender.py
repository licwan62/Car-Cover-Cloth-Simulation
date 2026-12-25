from pathlib import Path
import json, sys, subprocess, time
import bpy, numpy as np

out = Path(__file__).resolve().parent
root = out.parents[2]
plans = json.loads((out.parent / "plan.json").read_bytes())["cars"]
py = sys.argv[sys.argv.index("--") + 1]
worker = subprocess.Popen(
    [py, str(out / "project.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE
)
start = time.perf_counter()
try:
    for p in plans:
        if (out / "profiles" / (p["slot"] + ".json")).exists():
            continue
        with np.load(out / "shells" / (p["id"] + ".npz")) as shell:
            delta = int(shell["err"][2])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(str(root / p["file"]), link=True) as (src, dst):
            dst.objects = [p["name"]]
        obj = dst.objects[0]
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        mesh = obj.data
        v = np.empty((len(mesh.vertices), 3), np.float32)
        mesh.vertices.foreach_get("co", v.ravel())
        mat = np.array(obj.matrix_world, np.float32)
        v = v @ mat[:3, :3].T + mat[:3, 3]
        f = np.empty((len(mesh.loop_triangles), 3), np.int32)
        mesh.loop_triangles.foreach_get("vertices", f.ravel())
        worker.stdin.write(
            (
                json.dumps(
                    dict(
                        nv=len(v),
                        nt=len(f),
                        dims=p["dims"],
                        slot=p["slot"],
                        deviation=delta,
                    )
                )
                + "\n"
            ).encode()
        )
        worker.stdin.write(v.tobytes())
        worker.stdin.write(f.tobytes())
        worker.stdin.flush()
        assert worker.stdout.readline().decode().strip() == p["slot"]
        print(
            "PROJECTION", p["slot"], round(time.perf_counter() - start, 1), flush=True
        )
finally:
    worker.stdin.close()
    worker.wait()
