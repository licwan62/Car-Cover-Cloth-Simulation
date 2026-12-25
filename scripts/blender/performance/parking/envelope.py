"""Generate a reduced, closed display shell by intersecting orthographic depth spans."""

import sys
import numpy as np
import numba
from scipy import ndimage
from skimage.measure import marching_cubes


@numba.njit(cache=True)
def depth(pts, faces, a, b, c, nu, nv):
    lo = np.full((nu, nv), 1.0e6, dtype=np.float32)
    hi = np.full((nu, nv), -1.0e6, dtype=np.float32)
    for t in range(len(faces)):
        x, y, z = faces[t, 0], faces[t, 1], faces[t, 2]
        u, v, w = pts[x, a], pts[x, b], pts[x, c]
        ru, rv = pts[y, a] - u, pts[y, b] - v
        su, sv = pts[z, a] - u, pts[z, b] - v
        det = ru * sv - su * rv
        if abs(det) < 1e-7:
            continue
        start = max(0, int(np.ceil(u + min(0.0, ru, su))))
        stop = min(nu, int(np.floor(u + max(0.0, ru, su))) + 1)
        first = max(0, int(np.ceil(v + min(0.0, rv, sv))))
        last = min(nv, int(np.floor(v + max(0.0, rv, sv))) + 1)
        for i in range(start, stop):
            for j in range(first, last):
                k = ((i - u) * sv - (j - v) * su) / det
                l = ((j - v) * ru - (i - u) * rv) / det
                if k >= -1.0e-5 and l >= -1.0e-5 and k + l <= 1.00001:
                    h = w + k * (pts[y, c] - w) + l * (pts[z, c] - w)
                    lo[i, j] = min(lo[i, j], h)
                    hi[i, j] = max(hi[i, j], h)
    return lo, hi


def envelope(points, faces):
    low = points.min(0)
    dims = points.max(0) - low
    step = 0.022
    counts = np.ceil(dims / step).astype(int)
    unit = dims / counts
    pts = np.asarray((points - low) / unit - 0.5, dtype=np.float32)
    scores = np.zeros(counts, np.uint8)
    for a, b, c in [(0, 1, 2), (1, 2, 0), (0, 2, 1)]:
        lo, hi = depth(pts, faces, a, b, c, counts[a], counts[b])
        # Close hairline holes before building the surface.
        lo = ndimage.grey_closing(-lo, size=(3, 3)) * -1
        hi = ndimage.grey_closing(hi, size=(3, 3))
        pos = np.arange(counts[c], dtype=np.float32)
        inside = (pos >= lo[..., None] - 0.52) & (pos <= hi[..., None] + 0.52)
        scores.transpose(a, b, c)[:] += inside
    solid = np.pad(scores >= 2, 4)
    solid = ndimage.binary_closing(solid, iterations=1)
    field = ndimage.gaussian_filter(solid.astype(np.float32), sigma=0.80, truncate=2.5)
    labels, n = ndimage.label(field >= 0.44)
    if n > 1:
        take = np.bincount(labels.ravel())
        take[0] = 0
        # Keep detached mirrors and tires, omit tiny scan fragments.
        keep = take >= 12
        field[(labels > 0) & ~keep[labels]] = 0
    verts, tri, *_ = marching_cubes(field, 0.44, allow_degenerate=False)
    verts = (verts - 3.5) * unit + low
    if (
        np.einsum(
            "ij,ij->", np.cross(verts[tri[:, 0]], verts[tri[:, 1]]), verts[tri[:, 2]]
        )
        < 0
    ):
        tri = tri[:, ::-1]
    return np.ascontiguousarray(verts, dtype=np.float32), np.ascontiguousarray(
        tri, dtype=np.int32
    )


while True:
    head = sys.stdin.buffer.readline()
    if not head:
        break
    nv, nf = map(int, head.split())
    v = np.frombuffer(sys.stdin.buffer.read(nv * 12), np.float32).reshape((-1, 3))
    f = np.frombuffer(sys.stdin.buffer.read(nf * 12), np.int32).reshape((-1, 3))
    v, f = envelope(v, f)
    stream = sys.stdout.buffer
    stream.write(("%d %d\n" % (len(v), len(f))).encode())
    stream.write(v.tobytes())
    stream.write(f.tobytes())
    stream.flush()
