from pathlib import Path
import numpy as np
import cv2, sys, json, numba
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

base = Path(__file__).parent
out = base / "profiles"
out.mkdir(exist_ok=True)
cv2.setNumThreads(1)


# Orthographic silhouette sampled at 4 mm. The masks use source triangles, not display shells.
@numba.njit(cache=True)
def coverage(v, f, a, b, w, h):
    img = np.zeros((h, w), np.uint8)
    for t in range(len(f)):
        x, y, z = f[t, 0], f[t, 1], f[t, 2]
        u, r = v[x, a], v[x, b]
        du, dr = v[y, a] - u, v[y, b] - r
        eu, er = v[z, a] - u, v[z, b] - r
        det = du * er - eu * dr
        if abs(det) < 1.0e-7:
            continue
        start = max(0, int(np.ceil(u + min(0.0, du, eu))))
        stop = min(w, int(np.floor(u + max(0.0, du, eu))) + 1)
        first = max(0, int(np.ceil(r + min(0.0, dr, er))))
        last = min(h, int(np.floor(r + max(0.0, dr, er))) + 1)
        for j in range(first, last):
            for i in range(start, stop):
                if img[j, i]:
                    continue
                k = ((i - u) * er - (j - r) * eu) / det
                l = ((j - r) * du - (i - u) * dr) / det
                if k >= -1.0e-5 and l >= -1.0e-5 and k + l <= 1.00001:
                    img[j, i] = 255
    return img


def outline(v, f, dims):
    d = np.ceil(dims / 4).astype(int)
    coords = np.asarray((v - v.min(0)) / np.ptp(v, axis=0) * (d - 1), np.float32)
    result = {}
    for mode, a, b in [("SIDE", 1, 2), ("FRONT", 0, 2), ("TOP", 0, 1)]:
        mask = coverage(coords, f, a, b, d[a], d[b])
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        outlines, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        paths = []
        for path in sorted(outlines, key=cv2.contourArea, reverse=True):
            if cv2.arcLength(path, True) < 13:
                continue
            xy = cv2.approxPolyDP(path, 0.90, True).reshape(-1, 2)
            if len(xy) < 2:
                continue
            xy = np.rint(xy * dims[[a, b]] / (d[[a, b]] - 1)).astype(int)
            paths.append(xy.tolist())
        result[mode] = paths
    return result


def tips(v, f, roof):
    # Trace small connected parts down to their mounting point instead of stretching the body.
    z = v[:, 2]
    candidates = f[(z[f] > (roof - 0.75)).all(axis=1)]
    nodes, idx = np.unique(candidates, return_inverse=True)
    tri = idx.reshape(-1, 3)
    graph = coo_matrix(
        (np.ones(tri.size, np.uint8), (tri.ravel(), np.roll(tri, -1, axis=1).ravel())),
        shape=(len(nodes),) * 2,
    )
    n, lab = connected_components(graph, directed=False)
    high = np.unique(lab[z[nodes] > roof + 0.006])
    keep = np.zeros(len(v), bool)
    for k in high:
        vertices = nodes[lab == k]
        near = v[vertices]
        if len(vertices) > 2400 or np.ptp(near, axis=0)[:2].max() > 1.1:
            vertices = vertices[z[vertices] > roof - 0.012]
        keep[vertices] = True
    selected = f[keep[f].any(axis=1)]
    used, indices = np.unique(selected, return_inverse=True)
    return v[used], indices.astype(np.int32).reshape(-1, 3)


while True:
    line = sys.stdin.buffer.readline()
    if not line:
        break
    job = json.loads(line)
    v = np.frombuffer(sys.stdin.buffer.read(12 * job["nv"]), np.float32).reshape(-1, 3)
    f = np.frombuffer(sys.stdin.buffer.read(12 * job["nt"]), np.int32).reshape(-1, 3)
    dims = np.array(job["dims"])[[1, 0, 2]]
    paths = outline(v, f, dims)
    assert all(paths.values())
    slot = job["slot"]
    if job["deviation"] < -16:
        pts, tri = tips(v, f, (dims[2] + job["deviation"]) / 1000)
        assert pts[:, 2].max() >= dims[2] / 1000 - 0.001
        np.savez_compressed(out / (slot + ".npz"), verts=pts, faces=tri)
    (out / (slot + ".json")).write_text(json.dumps(paths, separators=(",", ":")))
    print(slot, flush=True)
