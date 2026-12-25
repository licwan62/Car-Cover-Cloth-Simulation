from pathlib import Path
import json, sys, subprocess, time, hashlib
import bpy, numpy as np

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
plans = json.loads((OUT.parent / "plan.json").read_bytes())["cars"]
dest = OUT / "shells"
dest.mkdir(exist_ok=True)
py = sys.argv[sys.argv.index("--") + 1]
worker = subprocess.Popen(
    [py, str(OUT / "envelope.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE
)
start = time.perf_counter()


def read_mat(n, kind):
    return np.frombuffer(worker.stdout.read(12 * n), dtype=kind).reshape((n, 3))


def points(m):
    a = np.empty((len(m.vertices), 3), np.float32)
    m.vertices.foreach_get("co", a.ravel())
    return a


def faces(m):
    t = np.empty((len(m.loop_triangles), 3), np.int32)
    m.loop_triangles.foreach_get("vertices", t.ravel())
    return t


def shell(v, t):
    worker.stdin.write(("%d %d\n" % (len(v), len(t))).encode())
    worker.stdin.write(v.tobytes())
    worker.stdin.write(t.tobytes())
    worker.stdin.flush()
    nv, nt = map(int, worker.stdout.readline().split())
    return read_mat(nv, np.float32), read_mat(nt, np.int32)


def reduce(v, t):
    m = bpy.data.meshes.new("Display")
    m.vertices.add(len(v))
    m.vertices.foreach_set("co", v.ravel())
    m.loops.add(t.size)
    m.loops.foreach_set("vertex_index", t.ravel())
    m.polygons.add(len(t))
    m.polygons.foreach_set("loop_start", np.arange(0, t.size, 3, dtype=np.int32))
    m.update(calc_edges=True)
    o = bpy.data.objects.new("Display", m)
    bpy.context.scene.collection.objects.link(o)
    dec = o.modifiers.new("Reduce", "DECIMATE")
    dec.ratio = min(1.0, 10500 / len(t))
    dg = bpy.context.evaluated_depsgraph_get()
    mesh = o.evaluated_get(dg).data
    return points(mesh), faces(mesh)


try:
    for i, p in enumerate(plans):
        target = dest / (p["id"] + ".npz")
        if target.exists():
            continue
        bpy.ops.wm.read_factory_settings(use_empty=True)
        path = ROOT / p["file"]
        with path.open("rb") as source:
            assert hashlib.file_digest(source, "sha256").hexdigest() == p["sha"], p[
                "name"
            ]
        with bpy.data.libraries.load(str(path), link=True) as (src, dst):
            dst.objects = [p["name"]]
        o = dst.objects[0]
        assert o.get("model_asset_id") == p["id"]
        bpy.context.scene.collection.objects.link(o)
        bpy.context.view_layer.update()
        mat = np.array(o.matrix_world, np.float32)
        v = points(o.data) @ mat[:3, :3].T + mat[:3, 3]
        tri = faces(o.data)
        sizes = np.array(p["dims"], np.float32)[[1, 0, 2]] / 1000
        assert np.max(np.abs(np.ptp(v, axis=0) - sizes)) < 0.001
        v, tri = shell(v, tri)
        v, tri = reduce(v, tri)
        span = np.ptp(v, axis=0)
        err = np.rint((span - sizes) * 1000).astype(int)
        v = (v - v.min(0)) * (sizes / span) - sizes * np.array(
            [0.5, 0.5, 0], np.float32
        )
        assert np.isfinite(v).all() and len(tri) < 11000
        np.savez_compressed(target, verts=v, faces=tri, err=err, sha=p["sha"])
        print(
            "SHELL",
            p["slot"],
            p["name"],
            len(tri),
            err.tolist(),
            round(time.perf_counter() - start, 1),
            flush=True,
        )
finally:
    worker.stdin.close()
    worker.wait()
print("FINISHED", len(list(dest.glob("*.npz"))))
