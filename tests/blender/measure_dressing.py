"""Measure a staged, unbaked car cover in a fresh background Blender process.

blender -b staged.blend -P tests/blender/measure_dressing.py -- --object Cloth --output run.json
Optional: --quality 24 --collision-quality 4 --preset baseline.py --samples positions.npz
The input blend is never saved. Supply one aligned exterior collider for penetration measurements.
"""
import argparse
import json
from pathlib import Path
import runpy
import sys
from time import perf_counter

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np


def positions(mesh, transform):
    values = np.empty(3 * len(mesh.vertices), dtype=np.float32)
    mesh.vertices.foreach_get("co", values)
    matrix = np.asarray(transform)
    return values.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def group_indices(obj, name):
    group = obj.vertex_groups[name].index
    return np.array([v.index for v in obj.data.vertices
                     if any(m.group == group and m.weight > 0 for m in v.groups)], dtype=int)


def lengths(points, edges):
    return np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1)


def deepest_contact(tree, points, bounds):
    """Use ray parity on the closed shell; restrict nearest queries to its bounding box."""
    directions = [Vector(v).normalized() for v in ((0.831, 0.413, 0.279),
                                                        (-0.357, 0.924, -0.142),
                                                        (0.131, -0.265, 0.955))]
    candidates = points[np.all((points >= bounds[0]) & (points <= bounds[1]), axis=1)]
    depth = 0.0
    for point in candidates:
        _, _, _, distance = tree.find_nearest(point)
        if distance <= depth:
            continue
        # A ray grazing a face or a shared triangle edge can miscount a hit.
        # Confirm parity in independent directions before recording depth.
        votes = 0
        for attempt, direction in enumerate(directions):
            origin = Vector(point)
            count = 0
            while True:
                hit, _, _, _ = tree.ray_cast(origin, direction)
                if hit is None:
                    break
                count += 1
                origin = hit + direction * 0.0001
            votes += count % 2
            if attempt == 1 and votes != 1:
                break
        if votes >= 2:
            depth = distance
    return depth * 1000


def roof_clearance(points, top, shell, bounds):
    """Measure vertical clearance above the central roof on a Y-long vehicle."""
    low, high = bounds
    center_x = (low[0] + high[0]) / 2
    half_width = min(0.6, 0.3 * (high[0] - low[0]))
    down = Vector((0, 0, -1))
    clearances = []
    for x, y, z in points[top]:
        if abs(x - center_x) > half_width:
            continue
        hit, _, _, _ = shell.ray_cast(Vector((x, y, high[2] + 1)), down)
        if hit is not None and hit.z >= high[2] - 0.18:
            clearances.append(1000 * (z - hit.z))
    if not clearances:
        return {"samples": 0, "median_mm": None, "p95_mm": None}
    return {"samples": len(clearances), "median_mm": float(np.median(clearances)),
            "p95_mm": float(np.percentile(clearances, 95))}


def measure(args):
    scene = bpy.context.scene
    obj = scene.objects[args.object]
    mesh = obj.data
    scene.frame_set(scene.frame_start)
    ns = runpy.run_path(str(args.preset))["main"].__globals__
    _, colliders, _ = ns["resolve_collision_scope"](obj)
    if len(colliders) != 1:
        raise RuntimeError(f"Expected exactly one collision shell, found {len(colliders)}.")
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if args.quality:
        obj["cc_fast"] = False
        ns["QUALITY_STEPS"] = args.quality
        ns["GUIDED_STEPS"] = args.quality
    if args.collision_quality:
        ns["COLLISION_QUALITY"] = args.collision_quality

    edges = np.array([tuple(e.vertices) for e in mesh.edges if not e.is_loose])
    springs = np.array([tuple(e.vertices) for e in mesh.edges if e.is_loose])
    faces = [tuple(p.vertices) for p in mesh.polygons]
    rest = positions(mesh, obj.matrix_world)
    cut = mesh.shape_keys and mesh.shape_keys.key_blocks.get("CC_DRESS_CUT")
    if cut:
        rest = np.array([obj.matrix_world @ v.co for v in cut.data])
    reference = lengths(rest, edges)
    if not len(springs) or np.any(reference <= 0):
        raise RuntimeError("Expected sewing springs and non-degenerate fabric edges.")
    hems = {g.name: group_indices(obj, g.name) for g in obj.vertex_groups if g.name.startswith("HEM_")}
    hem_edges = {name: edges[np.isin(edges, indices).all(axis=1)] for name, indices in hems.items()}
    panels = {g.name: set(group_indices(obj, g.name)) for g in obj.vertex_groups if g.name.startswith("PANEL_")}

    top = group_indices(obj, "PANEL_TOP")
    proxy = colliders[0].evaluated_get(bpy.context.evaluated_depsgraph_get())
    surface = positions(proxy.data, proxy.matrix_world)
    tree = BVHTree.FromPolygons(surface, [tuple(p.vertices) for p in proxy.data.polygons])
    bounds = surface.min(axis=0), surface.max(axis=0)
    started = perf_counter()
    ns["main"]()
    setup_time = perf_counter() - started
    cloth = next(m for m in obj.modifiers if m.type == "CLOTH")
    for modifier in list(obj.modifiers)[obj.modifiers.find(cloth.name) + 1:]:
        modifier.show_viewport = False
    frames, samples = [], []
    solve_time = 0.0
    for frame in range(scene.frame_start, cloth.point_cache.frame_end + 1):
        started = perf_counter()
        scene.frame_set(frame)
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = positions(evaluated.data, evaluated.matrix_world)
        solve_time += perf_counter() - started
        if len(points) != len(rest):
            raise RuntimeError("Cloth output no longer matches the cutting mesh.")
        if args.samples:
            samples.append(points.astype(np.float32))
        stretch = lengths(points, edges) / reference - 1
        gaps = lengths(points, springs) * 1000
        peak = int(stretch.argmax())
        i, j = map(int, edges[peak])
        frames.append(dict(
            frame=frame, maximum=float(stretch[peak]), p95=float(np.percentile(stretch, 95)),
            edge=[i, j], point=points[i].tolist(), panel=next(name for name, sel in panels.items() if i in sel),
            gap95=float(np.percentile(gaps, 95)), gapMax=float(gaps.max()),
            penetration_mm=deepest_contact(tree, points, bounds),
            roof=roof_clearance(points, top, tree, bounds),
            hem={k: [float(points[ids, 2].mean()), float(lengths(points, hem_edges[k]).sum())]
                 for k, ids in hems.items()},
        ))
    result = dict(frames=frames, setup=setup_time, solve=solve_time,
                  capture=obj.get("cloth_handoff_seconds", 0), quality=cloth.settings.quality,
                  collision=cloth.collision_settings.collision_quality,
                  hem_count=obj.get("cloth_handoff_count", 0))
    args.output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    if args.samples:
        np.savez(args.samples, xyz=samples, faces=faces, edges=edges, loose=springs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--object", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--quality", type=int)
    parser.add_argument("--collision-quality", type=int)
    parser.add_argument("--preset", type=Path, default=Path(__file__).resolve().parents[2] / "scripts/blender/003_cloth_setup.py")
    measure(parser.parse_args(sys.argv[sys.argv.index("--") + 1:]))

