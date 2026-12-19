"""Derive a sewn presentation shell from an evaluated Blender Cloth frame.

Only the display mesh is joined/relaxed. Keep scene cache, source triangles
and the measured hem independent of these finishing operations.
"""

import re
from collections import Counter, defaultdict

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def unit(x):
    return x / np.maximum(1e-10, np.linalg.norm(x, axis=-1, keepdims=True))


def paths(edges):
    """Split boundary paths at intersections. Consume every edge once."""
    nbr = defaultdict(set)
    for a, b in edges:
        if a != b:
            nbr[a].add(b)
            nbr[b].add(a)
    starts = sorted(nbr, key=lambda i: (len(nbr[i]) == 2, i))
    junctions = {i for i in nbr if len(nbr[i]) != 2}
    for i in starts:
        while nbr[i]:
            run = [i]
            a = i
            while nbr[a]:
                b = min(nbr[a])
                nbr[a].remove(b)
                nbr[b].remove(a)
                run.append(b)
                a = b
                if b == i or b in junctions:
                    break
            yield run


def join_stations(cloth):
    # Evaluate the solver before the display weld, keeping both endpoints
    # and all panel memberships. A sewing spring is a loose edge.
    for mod in cloth.modifiers:
        if mod.type in ("WELD", "SUBSURF", "SOLIDIFY"):
            mod.show_viewport = False
    bpy.context.view_layer.update()
    obj = cloth.evaluated_get(bpy.context.evaluated_depsgraph_get())
    m = obj.data
    xyz = np.asarray([obj.matrix_world @ v.co for v in m.vertices])
    if not np.isfinite(xyz).all():
        raise ValueError("Invalid baked vertices")
    labels = {
        g.index: g.name
        for g in cloth.vertex_groups
        if re.fullmatch(r"(?:SEAM_)?S\d{3,}_[A-Z0-9]+", g.name)
    }
    tags = [
        {labels[g.group] for g in v.groups if g.group in labels and g.weight > 0.1}
        for v in m.vertices
    ]
    # Read face ownership before stitching: the two sides of a welded edge
    # belong to different materials even though they share a position.
    group = cloth.vertex_groups.get("CC_FABRIC_FIRM")
    firm = {
        v.index
        for v in m.vertices
        if group and any(g.group == group.index and g.weight > 0.5 for g in v.groups)
    }
    face_mats = []
    parent = list(range(len(xyz)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    gaps = []
    for e in m.edges:
        if e.is_loose:
            i, j = e.vertices
            gaps.append(np.linalg.norm(xyz[i] - xyz[j]))
            parent[find(i)] = find(j)
    if not gaps or not labels:
        raise ValueError("No semantic sewing springs in this bake")
    _, indices = np.unique([find(i) for i in range(len(xyz))], return_inverse=True)
    indices = indices.ravel()
    points = (
        np.array([np.bincount(indices, t) for t in xyz.T]).T
        / np.bincount(indices)[:, None]
    )
    strokes = defaultdict(set)
    faces = []
    edge_counts = Counter()
    firm_edges = set()
    for p in m.polygons:
        ids = list(p.vertices)
        face = tuple(dict.fromkeys(int(indices[i]) for i in ids))
        if len(face) < 3:
            continue
        faces.append(face)
        face_mats.append(int(all(i in firm for i in ids)))
        for a, b in zip(ids, ids[1:] + ids[:1]):
            edge = tuple(sorted([int(indices[a]), int(indices[b])]))
            if edge[0] == edge[1]:
                continue
            edge_counts[edge] += 1
            if face_mats[-1]:
                firm_edges.add(edge)
            for s in tags[a] & tags[b]:
                key = re.search(r"S\d{3,}", s)[0]
                strokes[key].add(edge)
    seams = {
        s: list(paths([e for e in edges if edge_counts[e] == 2]))
        for s, edges in strokes.items()
    }
    hem = [k for k, n in edge_counts.items() if n == 1]
    stats = {
        "stations": len(gaps),
        "max_gap_mm": round(1000 * float(max(gaps)), 1),
        "over_20mm": sum(int(g > 0.02) for g in gaps),
        "seams": {k: len(v) for k, v in seams.items()},
        "plain_seams": sorted(
            k for k, edges in strokes.items() if not edges & firm_edges
        ),
    }
    if not seams:
        raise ValueError("No connected seam edges")
    stats["eva_faces"] = sum(face_mats)
    stats["oxford_faces"] = len(faces) - sum(face_mats)
    return (
        points,
        faces,
        np.array(list(edge_counts)),
        np.array(hem),
        seams,
        stats,
        np.array(face_mats, dtype="i"),
    )


def mean_filter(points, edges):
    a, b = np.vstack([edges, edges[:, ::-1]]).T
    inv = 1 / np.maximum(1, np.bincount(a, minlength=len(points)))

    def mean(x):
        return np.stack(
            [np.bincount(a, q[b], minlength=len(points)) * inv for q in x.T], axis=1
        )

    return mean


def tension(v, edges, hem, steps):
    avg = mean_filter(v, edges)
    edgeavg = mean_filter(v, hem)
    border = np.unique(hem)
    orig = v.copy()
    scale = np.clip((v[:, 2:3] - 0.17) * 2, 0.15, 1)
    for n in range(steps):
        goal = avg(v)
        goal[border] = edgeavg(v)[border]
        v += 0.49 * (goal - v) * (0.42 + 0.58 * scale)
        if n > 4:
            v += 0.012 * (orig - v)
    return v


def mesh_object(name, points, faces, mats):
    m = bpy.data.meshes.new(name)
    m.from_pydata(points, [], faces)
    m.update()
    for mat in mats:
        m.materials.append(mat)
    m.polygons.foreach_set("use_smooth", np.ones(len(m.polygons), dtype=bool))
    o = bpy.data.objects.new(name, m)
    bpy.context.collection.objects.link(o)
    return o


def retained_folds(cloth, edges, points, normals):
    """Display-only crease memory: keep part of the largest late bend per vertex."""
    scene = bpy.context.scene
    final = scene.frame_current
    average = mean_filter(points, edges)
    peak = np.zeros(len(points))
    try:
        for frame in range(max(1, final - 6), final + 1, 2):
            scene.frame_set(frame)
            p = join_stations(cloth)[0] if frame != final else points
            if p.shape != points.shape:
                raise ValueError("Inconsistent cloth topology across baked frames")
            # Project onto the final normal to avoid storing tangential motion.
            bend = np.sum((p - average(p)) * normals, axis=1)
            peak = np.where(abs(bend) > abs(peak), bend, peak)
    finally:
        scene.frame_set(final)
    threshold = cloth.get("cloth_target_edge_mm", 50) * 0.000055
    return np.sign(peak) * np.clip((abs(peak) - threshold) * 0.82, 0, 0.009)


def triangular_folds(cover, seams, hem, strength, seed):
    """Split a tension crease into two tapering facets in the local tangent plane."""
    mesh = cover.data
    weights = np.ones(len(mesh.vertices), dtype="f")
    if "EVA" in mesh.attributes:
        mesh.attributes["EVA"].data.foreach_get("value", weights)
        weights = 1 - weights
    for lines in seams.values():
        for route in lines:
            weights[route] = 0
    weights[np.unique(hem)] = 0
    mesh.attributes.new("Oxford drape", "FLOAT", "POINT").data.foreach_set(
        "value", weights
    )
    bpy.context.view_layer.objects.active = cover
    cover.select_set(True)
    subdiv = cover.modifiers.new("Fold resolution", "SUBSURF")
    subdiv.subdivision_type = "CATMULL_CLARK"
    subdiv.levels = subdiv.render_levels = 2
    bpy.ops.object.modifier_apply(modifier=subdiv.name)
    mesh = cover.data
    n = len(mesh.vertices)
    mask = np.empty(n, "f")
    mesh.attributes["Oxford drape"].data.foreach_get("value", mask)
    # Subdivision interpolates the mask across material boundaries.
    # Pin all EVA vertices, including the ones shared with the binding.
    if "EVA" in mesh.attributes:
        foam = np.empty(n, "f")
        mesh.attributes["EVA"].data.foreach_get("value", foam)
        mask[foam > 0.0001] = 0
    xyz = np.empty((n, 3), "f")
    normals = np.empty_like(xyz)
    mesh.vertices.foreach_get("co", xyz.ravel())
    mesh.vertices.foreach_get("normal", normals.ravel())
    indices = np.flatnonzero(mask > 0.001)
    pos = xyz[indices]
    rng = np.random.default_rng(seed)
    field = np.zeros(len(pos), "f")
    silver = mesh.materials[0].get("silver", False)
    half_length = np.ptp(pos[:, 1]) / 2
    # Work in small neighbourhoods so a fold cannot continue onto the opposite face.
    for j in rng.choice(len(pos), size=142):
        normal = normals[indices[j]]
        tangent = np.cross([0, 0, 1], normal)
        if np.linalg.norm(tangent) < 0.4:
            continue
        tangent /= np.linalg.norm(tangent)
        vertical = np.cross(normal, tangent)
        angle = rng.uniform(-1.25, 1.25)
        direction = tangent * np.cos(angle) + vertical * np.sin(angle)
        across = np.cross(normal, direction)
        length = rng.uniform(0.085, 0.32)
        width = rng.uniform(0.028, 0.092)
        radius = length + width
        x, y, z = pos.T
        a, b, c = pos[j]
        near = np.flatnonzero(
            (abs(x - a) < radius) & (abs(y - b) < radius) & (abs(z - c) < radius)
        )
        delta = pos[near] - pos[j]
        u = (delta @ direction) / length
        v = (delta @ across) / width
        t = np.clip((u + 1) * 0.5, 0, 1)
        # Asymmetric wedge with a sharp valley, a raised lip and a Y junction.
        q = v + 0.14 * u
        envelope = np.maximum(0, 1 - abs(u)) ** 0.72

        def ridge(d, w):
            return np.maximum(0, 1 - abs(d) / w)

        core = ridge(q, 0.12 + 0.75 * t)
        lip = ridge(q - 0.55 * t, 0.13 + 0.39 * t)
        branch = ridge(q + 1.28 * np.maximum(u, 0), 0.21 + 0.16 * t) * np.clip(
            u * 8, 0, 1
        )
        fold = envelope * (0.91 * lip - core - 0.72 * branch)
        weight = 1.0
        if silver:
            weight = 0.72 + 0.28 * np.clip((abs(b) / half_length - 0.42) / 0.32, 0, 1)
        field[near] += weight * fold * rng.uniform(0.004, 0.014) * rng.choice([-1, 1])
    # Oblique tension fans from the shoulder down to the wheel arch.
    x, y, z = pos.T
    for sign in (-1, 1):
        t = (y * sign / half_length - 0.27) / 0.55
        fan = np.clip(1 - abs(t - 0.58) * 1.83, 0, 1) * np.clip(
            (abs(x) - 0.56) / 0.26, 0, 1
        )
        for slope, offset in [(0.49, 0.0), (0.31, -0.05), (0.66, 0.02)]:
            d = z - (0.97 + offset - slope * t)
            field += (
                fan
                * 0.015
                * (
                    np.maximum(0, 1 - abs(d) / 0.052)
                    - 0.77 * np.maximum(0, 1 - abs(d + 0.041) / 0.023)
                )
            )
    displacement = np.clip(field, -0.012, 0.012) * mask[indices]
    cover.shape_key_add(name="Physics")
    if "EVA" in mesh.attributes:
        # Wide stored folds on the foam, kept independent of skirt folds.
        x, y, z = xyz.T
        rolled = foam_memory(x, y, z, normals, foam, seed)
        for k in (-0.71, -0.27, 0.12, 0.52, 0.82):
            t = y - k * half_length + 0.10 * x + 0.018 * np.sin(6 * x + k * 5)
            rolled += (
                foam
                * 0.013
                * (
                    np.exp(-(((t - 0.085) / 0.095) ** 2))
                    - 0.83 * np.exp(-((t / 0.03) ** 2))
                )
                * (0.65 + 0.35 * np.sin(4 * x + k * 9))
            )
        foam_key = cover.shape_key_add(name="EVA | Storage folds", from_mix=False)
        foam_key.data.foreach_set("co", (xyz + normals * rolled[:, None]).ravel())
        foam_key.value = 0.64 if silver else 1.0
        foam_key.slider_max = 2
    if "Retained fold" in mesh.attributes:
        residual = np.empty(n, "f")
        mesh.attributes["Retained fold"].data.foreach_get("value", residual)
        memory = cover.shape_key_add(name="Oxford | Crease memory", from_mix=False)
        memory.data.foreach_set(
            "co", (xyz + normals * (mask * residual)[:, None]).ravel()
        )
        memory.value = 0.34 if silver else 0.58
    key = cover.shape_key_add(name="Oxford | Triangle folds", from_mix=False)
    xyz[indices] += displacement[:, None] * normals[indices]
    key.data.foreach_set("co", xyz.ravel())
    key.slider_max = 2
    key.value = strength
    mesh.update()
    bpy.context.view_layer.update()
    return float(np.max(abs(displacement))) * strength * 1000


def surface(cloth, mat, steps, eva=None, creases=0, gathers=0, triangles=0):
    v, faces, edges, hem, seams, stats, face_mats = join_stations(cloth)
    if steps:
        v = tension(v, edges, hem, steps)
    cover = mesh_object("01 | Fitted textile", v.tolist(), faces, [mat])
    m = cover.data
    if eva:
        if not stats["eva_faces"] or not stats["oxford_faces"]:
            raise ValueError("Missing fabric in evaluated mesh")
        m.materials.append(eva)
        m.polygons.foreach_set("material_index", face_mats)
        firmness = np.zeros(len(v), dtype="f")
        for f, flag in zip(faces, face_mats):
            if flag:
                firmness[list(f)] = 1.0
        m.attributes.new("EVA", "FLOAT", "POINT").data.foreach_set("value", firmness)
    bm = bmesh.new()
    bm.from_mesh(m)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    if sum(q.normal.z for q in bm.verts if q.co.z > v[:, 2].max() * 0.89) < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
    bm.to_mesh(m)
    bm.free()
    m.update()
    v = np.array([q.co for q in m.vertices])
    stats["solver_only"] = not (steps or creases or gathers or triangles)
    stats["triangles"] = triangles
    stats["edge_mm"] = cloth.get("cloth_target_edge_mm")
    if not (steps or creases or gathers):
        if triangles:
            if cloth.vertex_groups.get("Studio Oxford") is not None:
                normals = np.array([q.normal for q in m.vertices])
                residual = retained_folds(cloth, edges, v, normals)
                m.attributes.new("Retained fold", "FLOAT", "POINT").data.foreach_set(
                    "value", residual.astype("f")
                )
                stats["crease_memory"] = (
                    "Peak bend from the final seven frames, sampled every other frame"
                )
            stats["triangle_peak_mm"] = triangular_folds(
                cover, seams, hem, triangles, len(faces)
            )
        bpy.context.view_layer.update()
        bvh = BVHTree.FromObject(cover, bpy.context.evaluated_depsgraph_get())
        return cover, v, bvh, seams, list(paths(hem)), stats
    normals = np.array([q.normal for q in m.vertices])
    # Add bulk to the foam cap. Feather the transition across its sewn edge.
    lift = np.full(len(v), 0.009)
    if eva:
        avg = mean_filter(v, edges)
        lift += 0.006 * (0.5 * firmness + 0.5 * avg(firmness[:, None]).ravel())
    v += lift[:, None] * normals
    m.vertices.foreach_set("co", v.astype("f").ravel())
    m.update()
    sub = cover.modifiers.new("Smooth weave", "SUBSURF")
    sub.levels = sub.render_levels = 2
    bpy.context.view_layer.update()
    wrinkles(
        cover, v, edges, hem, creases, gathers, len(faces), mat.get("crisp", False)
    )
    bvh = BVHTree.FromObject(cover, bpy.context.evaluated_depsgraph_get())
    return cover, v, bvh, seams, list(paths(hem)), stats


def resample(points, step=0.008):
    dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    count = max(3, int(dist[-1] / step) + 1)
    return np.stack(
        [np.interp(np.linspace(0, dist[-1], count), dist, col) for col in points.T],
        axis=1,
    )


def smooth(line, steps, loop=False):
    line = line.copy()
    for _ in range(steps):
        if loop:
            a = line[:-1]
            a[:] = 0.5 * a + 0.25 * (np.roll(a, 1, axis=0) + np.roll(a, -1, axis=0))
            line[-1] = line[0]
        else:
            line[1:-1] = 0.5 * line[1:-1] + 0.25 * (line[:-2] + line[2:])
    return line


def plain_seam(name, route, v, bvh, thread, double=False):
    """Tone-on-tone lockstitch. Each stitch dips below the skin."""
    line = resample(smooth(v[route], 3, route[0] == route[-1]), step=0.0045)
    hits = [bvh.find_nearest(Vector(p)) for p in line]
    x = np.array([p[:] for p, *_ in hits])
    up = unit(smooth(np.array([n[:] for _, n, *_ in hits]), 2))
    side = unit(np.cross(np.gradient(x, axis=0), up))
    t = np.array([0, 0.14, 0.5, 0.86, 1])[None, :, None]
    rise = np.array([-0.00032, 0.00025, 0.00036, 0.00025, -0.00032])[None, :, None]
    center = x[:-1, None] * (1 - t) + x[1:, None] * t + rise * up[:-1, None]
    half = 0.00034 * side[:-1, None]
    verts = np.stack([center - half, center + half], axis=2).reshape(-1, 3)
    i = 10 * np.arange(len(x) - 1)[:, None] + 2 * np.arange(4)
    quads = np.stack([i, i + 1, i + 3, i + 2], axis=-1).reshape(-1, 4)
    if double:
        offset = np.repeat(side[:-1], 10, axis=0) * 0.003
        quads = np.vstack([quads, quads + len(verts)])
        verts = np.vstack([verts - offset, verts + offset])
    return mesh_object(name, verts.tolist(), quads.tolist(), [thread])


def binding(name, route, v, bvh, mats, width, hem=False, thread=None):
    loop = route[0] == route[-1]
    pts = resample(smooth(v[route], 3 if hem else 5, loop))
    info = [bvh.find_nearest(Vector(p)) for p in pts]
    x = smooth(np.array([p[:] for p, n, *_ in info]), 3, loop)
    normal = unit(smooth(np.array([n[:] for p, n, *_ in info]), 12, loop))
    tan = unit(np.gradient(x, axis=0))
    across = unit(np.cross(tan, normal))
    up = unit(np.cross(across, tan))
    profile = [
        (-0.62, -0.11),
        (-0.61, 0.07),
        (-0.54, 0.13),
        (-0.49, 0.12),
        (-0.44, 0.21),
        (-0.37, 0.225),
        (-0.32, 0.19),
        (-0.27, 0.21),
        (0, 0.25),
        (0.27, 0.21),
        (0.32, 0.19),
        (0.37, 0.225),
        (0.44, 0.21),
        (0.49, 0.12),
        (0.54, 0.13),
        (0.61, 0.07),
        (0.62, -0.11),
    ]
    coords = np.stack([x + width * (across * a + up * b) for a, b in profile], axis=1)
    w = len(profile)
    quads = [
        (p, p + 1, p + w + 1, p + w)
        for i in range(len(x) - 1)
        for k in range(w - 1)
        for p in [i * w + k]
    ]
    o = mesh_object(name, coords.reshape(-1, 3).tolist(), quads, mats)
    if len(mats) > 1:
        tab = [1 if k < 3 or k >= w - 4 else 0 for k in range(w - 1)]
        o.data.polygons.foreach_set(
            "material_index", np.tile(tab, len(x) - 1).astype("i")
        )
    if thread:
        # Two fine rows of lockstitch, set down in the creases of the tape.
        count = len(x) - 1
        section = np.array([0.0, 0.18, 0.53, 0.80])
        h = np.array([-0.00035, 0.00049, 0.00049, -0.00035])
        idx = 2 * np.arange(3)[None, :] + np.arange(count)[:, None] * 8
        stitch_faces = (
            np.stack([idx, idx + 1, idx + 3, idx + 2], axis=-1).reshape(-1, 4).tolist()
        )
        for k in [6, 10]:
            a = coords[:-1, k, None, :]
            b = coords[1:, k, None, :]
            center = (
                a
                + (b - a) * section[None, :, None]
                + h[None, :, None] * up[:-1, None, :]
            )
            side = 0.00036 * across[:-1, None, :]
            strands = np.stack([center - side, center + side], axis=2).reshape(-1, 3)
            mesh_object("Thread | " + name, strands.tolist(), stitch_faces, [thread])
    return o


def foam_memory(x, y, z, normals, rigidity, seed):
    """Press lines from storage, extending across the assembled EVA surface.

    Measure transverse folds in a curved coordinate that follows the hood,
    windshield and roof. Local buckling decays towards the fold tips.
    """
    rng = np.random.default_rng(seed)
    top = z.max()
    span = np.ptp(y) * 0.5
    u = x + 0.32 * np.tanh(3 * x) * (top - z) * np.abs(normals[:, 0])
    v = y + 0.34 * np.tanh(y * 1.6) * (top - z)
    field = np.zeros_like(x)

    def ridge(dist, width):
        t = dist / width
        # Shallow compression valley and the two raised shoulders of the fold.
        return (
            np.exp(-t * t)
            - 0.32 * np.exp(-(((t - 1.58) / 1.24) ** 2))
            - 0.24 * np.exp(-(((t + 1.7) / 1.3) ** 2))
        )

    for index, c in enumerate(np.linspace(-0.91 * span, 0.91 * span, 9)):
        skew = rng.uniform(-0.093, 0.093)
        offset = rng.uniform(-0.075, 0.075)
        phase = rng.uniform(-3, 3)
        dist = v - (
            c
            + offset
            + skew * u
            + 0.013 * np.sin(4.1 * u + phase)
            + 0.003 * np.sin(15 * u + phase)
        )
        width = 0.026 + 0.009 * np.cos(4 * u + phase)
        weight = 0.52 + 0.30 * np.cos(4 * u + phase) + 0.14 * np.sin(9 * u - phase)
        weight *= 0.60 + 0.40 * np.sin(3 * u + phase) ** 2
        amp = rng.uniform(0.008, 0.015) * (-1 if index % 3 else 1)
        field += amp * weight * ridge(dist, width)
        field += (
            0.23
            * amp
            * ridge(dist + 0.065 + 0.019 * np.sin(5 * u), 0.015)
            * np.exp(-(((u - 0.3 * np.sin(phase)) / 0.41) ** 2))
        )
    for c in [-0.64, -0.06, 0.53]:
        dist = u - c - 0.025 * np.sin(v * 2.5 + c * 2.8) - 0.004 * np.cos(v * 9.0)
        field -= 0.0045 * ridge(dist, 0.024) * (0.57 + 0.36 * np.sin(4 * v + c * 4))
    for i in range(68):
        u0, v0 = rng.uniform(-1.14, 1.14), rng.uniform(-span, span)
        angle = rng.uniform(-1.4, 1.4)
        a, b = np.cos(angle), np.sin(angle)
        p = (u - u0) * a + (v - v0) * b
        q = (v - v0) * a - (u - u0) * b + 0.045 * p * p
        field += (
            rng.choice([-1, 1])
            * rng.uniform(0.0028, 0.0082)
            * ridge(q, rng.uniform(0.017, 0.035))
            * np.exp(-((p / rng.uniform(0.105, 0.36)) ** 2))
        )
    return np.clip(field, -0.015, 0.014) * rigidity


def wrinkles(cover, verts, edges, hem, creases, gathers, seed, crisp=False):
    """Dress the high-res surface with small gathers near the actual lower edge."""
    import heapq

    graph = defaultdict(list)
    for a, b in edges:
        d = np.linalg.norm(verts[a] - verts[b])
        graph[a].append((b, d))
        graph[b].append((a, d))
    q = [(0.0, i) for i in np.unique(hem)]
    length = np.full(len(verts), 5.0)
    while q:
        d, i = heapq.heappop(q)
        if d >= length[i]:
            continue
        length[i] = d
        for j, cost in graph[i]:
            if length[j] > d + cost:
                heapq.heappush(q, (d + cost, j))
    m = cover.data
    attr = m.attributes.new("Distance to elastic", "FLOAT", "POINT")
    attr.data.foreach_set("value", length.astype("f"))
    bpy.context.view_layer.objects.active = cover
    cover.select_set(True)
    bpy.ops.object.modifier_apply(modifier=cover.modifiers[-1].name)
    m = cover.data
    n = len(m.vertices)
    dst = np.empty(n, "f")
    m.attributes["Distance to elastic"].data.foreach_get("value", dst)
    pos = np.empty(3 * n, "f")
    normals = pos.copy()
    m.vertices.foreach_get("co", pos)
    m.vertices.foreach_get("normal", normals)
    x, y, z = pos.reshape(-1, 3).T
    sin, cos, exp = np.sin, np.cos, np.exp
    # Parameterise folds around the corners, preserving phase on both sides.
    a = np.arctan2(y / (np.ptp(y) * 0.5), x / (np.ptp(x) * 0.5))

    # Several sizes of fans radiating away from tension points at the hem.
    # Triangular valleys are broad at the edge and disappear at the canopy.
    def flutes(angle):
        k = angle * 35 + 1.6 * sin(14 * angle) + 0.38 * cos(23 * angle)
        return sin(k) + 0.42 * sin(2 * k + 0.7) + 0.13 * sin(3 * k + 0.6)

    base = (
        (0.006 + 0.0025 * cos(18 * a) + 0.002 * sin(37 * a))
        * sin(156 * a + 5 * sin(8 * a) + dst * 9)
        * exp(-dst * 9.5)
    )
    p = a + (0.19 * sin(6 * a) + 0.157 * cos(4 * a)) * dst
    deep = 0.011 * flutes(p) * exp(-dst * 2.55) * (0.72 + 0.28 * cos(17 * a))
    rng = np.random.default_rng(seed + 502)
    for center in np.linspace(-np.pi, np.pi, 47, endpoint=False):
        drift = rng.uniform(-0.36, 0.36)
        rate = rng.uniform(0.009, 0.022)
        h = rng.uniform(0.24, 0.69)
        offset = a - center + drift * dst + 0.02 * sin(5 * dst + center * 6)
        t = np.arctan2(sin(offset), cos(offset)) / (rate * (1 + dst * 0.9))
        deep += (
            rng.uniform(0.011, 0.023)
            * (exp(-t * t) - 0.5 * exp(-0.4 * (t - 1.25) ** 2))
            * exp(-((dst / h) ** 2))
        )
    # Tension lines over the arches, with a small central area left in repose.
    side = abs(normals.reshape(-1, 3)[:, 0])
    fold = z + 0.54 * abs(y) - 1.28
    lines = (
        0.006 * exp(-(((fold + 0.08) / 0.038) ** 2))
        - 0.009 * exp(-((fold / 0.048) ** 2))
        + 0.007 * exp(-(((fold - 0.17) / 0.035) ** 2))
    )
    detail = (base + deep) * (0.6 + 0.4 * np.minimum(dst * 20, 1))
    detail += lines * side * exp(-(((z - 0.48) / 0.38) ** 2))
    detail *= np.clip((1.1 - z) / 0.35, 0, 1)
    detail *= gathers
    if "EVA" in m.attributes:
        rigidity = np.empty(n, dtype="f")
        m.attributes["EVA"].data.foreach_get("value", rigidity)
        # Draw short radial creases toward the elastic, fading on the EVA panel.
        phase = 85 * a + 5 * sin(4 * a) + dst * (7 + 13 * sin(8 * a))
        detail += gathers * 0.0036 * sin(phase) * exp(-dst * 3.9)
        detail *= 1.0 - rigidity

        # Additional gathers at the elastic and tension fans at the wheel arches.
        def ripple(t):
            return sin(108 * t + 3.4 * sin(14 * t) + dst * (22 + 28 * sin(6 * t)))

        longitudinal = np.abs(y) / (np.ptp(y) * 0.5)
        end = np.clip((longitudinal - 0.83) / 0.1, 0, 1)
        scallop = 0.0042 * (end * ripple(x) + (1 - end) * ripple(y)) * exp(-dst * 12)
        offset = longitudinal - 0.61
        fans = np.zeros_like(z)
        for start, tilt in [
            (0.04, -0.76),
            (0.038, -0.43),
            (0.15, -0.8),
            (-0.09, 0.47),
            (-0.14, 0.81),
        ]:
            t = (offset - start + dst * tilt + 0.11 * dst * dst) / (0.010 + 0.025 * dst)
            fans += (
                (exp(-t * t) - 0.5 * exp(-((t - 1.5) ** 2)))
                * 0.014
                * exp(-((dst / 0.37) ** 2))
            )
        detail += (
            gathers * (scallop + fans * side) * np.minimum(1, dst * 30) * (1 - rigidity)
        )
        if creases:
            detail += creases * foam_memory(
                x, y, z, normals.reshape(-1, 3), rigidity, seed
            )

        # Small puckers where the rounded foam cap turns down at the nose.
        front = np.clip((-y / (-y.min()) - 0.88) / 0.08, 0, 1) * np.clip(
            (0.95 - z) / 0.17, 0, 1
        )
        detail += (
            front
            * rigidity
            * creases
            * 0.0023
            * (sin(x * 29 + z * 7) + 0.45 * sin(x * 53 + z * 3))
        )
    if crisp and gathers:
        # Tapered diagonal breaks in the coated cloth, with a sharper
        # inward fold and a wider shoulder. Keep the foam untouched.
        soft = 1 - rigidity if "EVA" in m.attributes else np.ones_like(x)
        folds = np.zeros_like(z)
        for _ in range(210):
            theta = rng.uniform(-np.pi, np.pi)
            mid = rng.uniform(0.04, 0.84)
            da = a - theta
            dx = np.arctan2(sin(da), cos(da)) * 2
            dy = dst - mid
            slope = rng.uniform(-1.15, 1.15)
            u = dx * cos(slope) + dy * sin(slope)
            t = (
                dy * cos(slope) - dx * sin(slope) + 0.016 * abs(u) * sin(32 * u)
            ) / rng.uniform(0.009, 0.024)
            tip = np.maximum(0, 1 - abs(u) / rng.uniform(0.085, 0.34))
            folds += (
                rng.uniform(0.003, 0.011)
                * tip
                * (0.58 * exp(-0.35 * (t - 1.55) ** 2) - exp(-t * t))
            )
        detail += gathers * soft * np.clip(folds, -0.013, 0.012)
    pos.reshape(-1, 3)[:] += detail[:, None] * normals.reshape(-1, 3)
    m.vertices.foreach_set("co", pos)
    m.update()
    bpy.context.view_layer.update()


def reflectors(v, bvh, mat, solid=False, hem=None):
    """Drape optional retroreflective patches over the finished surface."""

    def patch(name, center, w, h, axis, sign, hollow):
        tri = np.array([[-w / 2, -h / 3], [w / 2, -h / 3], [0, 2 * h / 3]])
        points, faces = [], []
        for i in range(3):
            across = 10 if hollow else 28
            steps = 52
            for k, s in enumerate(np.linspace(0, 1, steps + 1)):
                for l, r in enumerate(
                    np.linspace(1, 0.49 if hollow else 0.0005, across + 1)
                ):
                    a, b = (tri[i] * (1 - s) + tri[(i + 1) % 3] * s) * r
                    p = Vector(center)
                    p[1 - axis] += a
                    p.z += b
                    d = Vector((0, 0, 0))
                    d[axis] = -sign
                    hit, normal, _idx, _dist = bvh.ray_cast(p, d)
                    if hit is None:
                        return
                    points.append(tuple(hit - 0.002 * d + 0.0005 * normal))
                    if k and l:
                        index = len(points) - 1
                        faces.append(
                            (index - across - 2, index - 1, index, index - across - 1)
                        )
        mesh_object(name, points, faces, [mat])

    z = v[:, 2].max()
    height = z * 0.33
    if solid and hem:
        # Locate the trim relative to the front apron, including short covers.
        edge = v[np.unique(np.concatenate(hem))]
        front = edge[(edge[:, 1] < v[:, 1].min() + 0.45) & (abs(edge[:, 0]) < 0.16)]
        if len(front) == 0:
            return
        height = float(front[:, 2].max()) + 0.148
    patch(
        "04 | Front reflector",
        (0, v[:, 1].min() - 0.4, height),
        0.19 if solid else 0.244,
        0.153 if solid else 0.202,
        1,
        -1,
        not solid,
    )
    if solid:
        return
    for sign in [-1, 1]:
        patch(
            "04 | Side marker",
            (sign * (abs(v[:, 0]).max() + 0.4), v[:, 1].max() * 0.42, z * 0.50),
            0.048,
            0.108,
            0,
            sign,
            False,
        )
