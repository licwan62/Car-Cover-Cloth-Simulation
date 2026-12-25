"""Mesh each reconstructed panel separately, retaining exact paired stitch indices."""

from collections import defaultdict
from math import ceil, floor
import xml.etree.ElementTree as ET

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt


def _ring(strokes):
    # Shared endpoints close the boundary within this panel only.
    remaining = [list(points) for points in strokes]
    ring = remaining.pop()
    while remaining:
        for i, path in enumerate(remaining):
            if path[-1] == ring[-1]:
                path.reverse()
            if path[0] == ring[-1]:
                ring.extend(path[1:])
                remaining.pop(i)
                break
        else:
            raise ValueError("Discontinuous seam/hem boundary on reconstructed panel")
    if ring.pop() != ring[0] or len(set(ring)) != len(ring):
        raise ValueError("Reconstructed panel boundary is open or self-touching")
    return ring


def _triangulate(ring):
    points = list(ring)
    # The 18 mm rim exclusion can only reach the two rows next to y.
    bins = defaultdict(list)
    for a, b in ring:
        bins[floor(b / 45)].append((a, b))
    # Even-odd scanline fill on a staggered 50 mm lattice. Keep the rim clear
    # of interior seeds to avoid sliver triangles right beside a seam station.
    edges = list(zip(ring, ring[1:] + ring[:1]))
    for row in range(
        ceil(min(p[1] for p in ring) / 45), ceil(max(p[1] for p in ring) / 45)
    ):
        y = row * 45
        nearby = bins[row - 1] + bins[row]
        cross = sorted(
            x + (y - t) * (u - x) / (v - t)
            for (x, t), (u, v) in edges
            if (t > y) != (v > y)
        )
        offset = 25 * (row % 2)
        for lo, hi in zip(cross[::2], cross[1::2]):
            for col in range(
                ceil((lo + 18 - offset) / 50), floor((hi - 18 - offset) / 50) + 1
            ):
                x = col * 50 + offset
                if all((x - a) ** 2 + (y - b) ** 2 > 18**2 for a, b in nearby):
                    points.append((x, y))
    ring_ids = list(range(len(ring)))
    verts, _, faces, sources, _, _ = delaunay_2d_cdt(
        [Vector(p) for p in points], [], [ring_ids], 1, 0.0001
    )
    original = {old: new for new, ids in enumerate(sources) for old in ids}
    if len({original[j] for j in ring_ids}) != len(ring):
        raise ValueError("Triangulation merged distinct stitch stations")
    return verts, faces, {p: original[j] for j, p in enumerate(ring)}


# Initial clearance and stitch opening, in Blender metres.
BODY_CLEARANCE = 0.20
PANEL_GAP = 0.12
FRONT_MODE = "AUTO"


def _shell_points(body):
    xyz = np.empty(3 * len(body.data.vertices), dtype=np.float32)
    body.data.vertices.foreach_get("co", xyz)
    matrix = np.asarray(body.matrix_world)
    return xyz.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def _proxy_source(obj):
    if not obj.get("car_cover_generated_collision_proxy"):
        return None
    source = obj.get("cc_source_vehicle")
    if not source and obj.name.endswith(" Exterior Collision"):
        source = bpy.context.scene.objects.get(obj.name.removesuffix(" Exterior Collision"))
    return source


def _cab_axis(points, axis):
    """Return the rearward axis for a short cab with a clear long bed."""
    if not len(points):
        return axis
    along = points[:, :2] @ axis
    height = points[:, 2]
    length = np.ptp(along)
    if length < 1e-6 or np.ptp(height) < 1e-6:
        return axis
    # Equal-length bins give the roof and bed the same influence regardless
    # of modelling detail. Ignore isolated antenna peaks and small mesh gaps.
    bins = np.clip(((along - along.min()) * (30 / length)).astype(int), 0, 29)
    profile = np.full(30, -1.0)
    np.maximum.at(profile, bins, height - height.min())
    if np.count_nonzero(profile >= 0) < 24:
        return axis
    smooth = np.median(np.lib.stride_tricks.sliding_window_view(profile, 3), axis=1)
    high = np.flatnonzero(smooth >= .84 * smooth.max()) + 1
    if not 5 <= len(high) <= 13 or np.any(np.diff(high) > 1):
        return axis
    left, right = high[0], 29 - high[-1]
    if min(left, right) < 4 or max(left, right) < 12 or abs(left - right) < 5:
        return axis
    # The positive longitudinal axis runs from the short hood to the bed.
    return axis if left < right else -axis


def _orient_target(target, graph):
    vehicle, axis = target
    if FRONT_MODE == "MODEL":
        return target
    body = vehicle.evaluated_get(graph)
    axis = _cab_axis(_shell_points(body), axis)
    if FRONT_MODE == "REVERSE":
        axis = -axis
    return vehicle, axis


def _vehicle_targets(length, selection=None, *, batch=False):
    """Resolve one preferred car or one target per explicitly selected vehicle."""
    graph = bpy.context.evaluated_depsgraph_get()
    candidates = []
    active, selected = selection if selection is not None else (
        bpy.context.view_layer.objects.active, set(bpy.context.selected_objects)
    )
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or not obj.visible_get() or obj.get("cloth_panel_count"):
            continue
        source = _proxy_source(obj)
        if batch and (not obj.is_editable or (obj not in selected and source not in selected)):
            continue
        if any(m.type == "CLOTH" for m in obj.modifiers):
            continue
        evaluated = obj.evaluated_get(graph)
        corners = np.array(
            [tuple(evaluated.matrix_world @ Vector(p)) for p in evaluated.bound_box]
        )
        axes = corners[[4, 3, 1]] - corners[0]
        horizontal = np.linalg.norm(axes[:, :2], axis=1)
        longest = horizontal.argmax()
        extent = horizontal[longest]
        height = np.ptp(corners[:, 2])
        width = np.sort(horizontal)[-2]
        axis = axes[longest, :2]
        if obj.get("car_cover_generated_collision_proxy"):
            if "cc_axis_local" in obj:
                axis = np.asarray(evaluated.matrix_world.to_3x3() @ Vector(obj["cc_axis_local"]))[:2]
            elif source:
                base = source.evaluated_get(graph)
                pts = np.array([base.matrix_world @ Vector(p) for p in base.bound_box])
                dirs = pts[[4, 3, 1], :2] - pts[0, :2]
                axis = dirs[np.linalg.norm(dirs, axis=1).argmax()]
            if np.linalg.norm(axis) < 1e-8 or not evaluated.data.vertices:
                continue
            axis = axis / np.linalg.norm(axis)
            xy = _shell_points(evaluated)[:, :2]
            extent, width = np.ptp(xy @ np.column_stack((axis, [axis[1], -axis[0]])), axis=0)
        if not (
            0.55 * length < extent < 1.65 * length
            and 0.17 * extent < width < 0.85 * extent
            and 0.10 * extent < height < 0.95 * extent
        ):
            continue
        collider = any(m.type == "COLLISION" for m in obj.modifiers)
        center = corners.mean(axis=0)
        priority = (
            obj is active and obj in selected,
            obj in selected,
            collider,
            -np.linalg.norm(center[:2]),
        )
        candidates.append((priority, obj, source, axis / np.linalg.norm(axis)))

    # Preserve active-object priority, but use a valid shell for its source.
    # Selecting both, or multiple shells of the same car, still produces one cover.
    targets = {}
    shells = {}
    for _, obj, source, axis in sorted(candidates, key=lambda item: item[0], reverse=True):
        targets.setdefault(source or obj, (obj, axis))
        if source:
            shells.setdefault(source, (obj, axis))
    resolved = [shells.get(car, target) for car, target in targets.items()]
    if not batch:
        return [_orient_target(resolved[0], graph)] if resolved else [None]
    if not resolved:
        raise ValueError("所选物体中没有与版型尺寸匹配的可编辑车身或碰撞壳。")
    skipped = sorted(o.name for o in selected if (_proxy_source(o) or o) not in targets)
    if skipped:
        print("[CC WORKFLOW] 跳过不匹配的选中物体：" + "、".join(skipped))
    return [_orient_target(target, graph) for target in resolved]


def _vehicle_target(length, selection=None):
    return _vehicle_targets(length, selection)[0]


def _vehicle_frame(target):
    vehicle, axis = target
    frame = np.array([[axis[1], -axis[0], 0], [*axis, 0], [0, 0, 1]])
    body = vehicle.evaluated_get(bpy.context.evaluated_depsgraph_get())
    points = (_shell_points(body) if vehicle.get("car_cover_generated_collision_proxy")
              else np.array([body.matrix_world @ Vector(p) for p in body.bound_box]))
    corners = points @ frame.T
    lo, hi = corners.min(axis=0), corners.max(axis=0)
    origin = ((hi + lo) / 2) @ frame
    return frame, origin, lo, hi


def _bind_vehicle(obj, target):
    vehicle = target[0]
    obj["cloth_placement_vehicle"] = vehicle.name
    obj["cc_vehicle"] = vehicle
    obj["cc_longitudinal"] = (*target[1].tolist(), 0.0)
    if not any(m.type == "COLLISION" for m in vehicle.modifiers):
        vehicle.modifiers.new(name="Car cover collision", type="COLLISION")


def place_three_panels(obj, selection, *, batch=False):
    '''Place folded panels in vehicle axes, independent of SVG page margins.'''
    names = ("PANEL_TOP", "PANEL_LEFT", "PANEL_RIGHT")
    if obj.get("cloth_panel_count") != 3 or not all(obj.vertex_groups.get(k) for k in names):
        if batch:
            raise ValueError("批量套车需要顶片、左片和右片，或重建拼片版型。")
        return [obj]
    mesh = obj.data
    xyz = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", xyz)
    xyz = xyz.reshape(-1, 3).astype(float)
    groups = {obj.vertex_groups[k].index: [] for k in names}
    for v in mesh.vertices:
        for g in v.groups:
            if g.group in groups:
                groups[g.group].append(v.index)
    top, left, right = groups.values()
    targets = _vehicle_targets(np.ptp(xyz[left, 1]), selection, batch=batch)
    if targets[0] is None:
        return [obj]
    # SVG import can mirror the transverse axis. Follow the actual sewing
    # edges on the folded top instead of assigning a sign by panel name.
    top_ids = set(top)
    side_ids = {v: i for i, panel in enumerate((left, right)) for v in panel}
    anchors = [[], []]
    for edge in mesh.edges:
        if not edge.is_loose:
            continue
        a, b = edge.vertices
        if b in top_ids:
            a, b = b, a
        if a in top_ids and b in side_ids:
            anchors[side_ids[b]].append(xyz[a, 0])
    if not all(anchors):
        raise ValueError("左右裁片必须分别有缝线连接顶片。")
    top_mid = (xyz[top, 0].min() + xyz[top, 0].max()) / 2
    offsets = [np.median(values) - top_mid for values in anchors]
    if offsets[0] * offsets[1] >= 0:
        raise ValueError("左右裁片没有连接到顶片的两侧，请检查 SVG 缝线。")
    top_width = np.ptp(xyz[top, 0])
    for indices in (top, left, right):
        points = xyz[indices]
        center = (points.min(axis=0) + points.max(axis=0)) / 2
        center[2] = points[:, 2].max()
        xyz[indices] = points - center
    # Copy before binding. Each result owns its mesh, pin groups and physics.
    covers = [obj]
    for _ in targets[1:]:
        copy = obj.copy()
        copy.data = mesh.copy()
        obj.users_collection[0].objects.link(copy)
        covers.append(copy)
    for cover, target in zip(covers, targets):
        frame, origin, lo, hi = _vehicle_frame(target)
        roof = (hi[2] - lo[2]) / 2 + BODY_CLEARANCE
        width = max(hi[0] - lo[0], top_width) / 2 + BODY_CLEARANCE
        placed = xyz.copy()
        placed[top, 2] += roof
        for indices, sign in zip((left, right), np.sign(offsets)):
            placed[indices] += (sign * width, 0, roof - PANEL_GAP)
        cover.data.vertices.foreach_set("co", (placed @ frame).astype(np.float32).ravel())
        cover.data.update()
        cover.location = origin.tolist()
        _bind_vehicle(cover, target)
    bpy.context.view_layer.update()
    return covers


def _panel_planes(panels, hems, seams, pairs, *, target=None):
    """Return an isometric paper-to-world transform for each independent piece."""
    bounds = {}
    for name, points in panels.items():
        xy = np.asarray(points)[:, :2] / 1000
        bounds[name.removeprefix("PANEL_")] = (*xy.min(axis=0), *xy.max(axis=0))
    cx0, cy0, cx1, cy1 = bounds["CENTER"]
    cx, cy = (cx0 + cx1) / 2, (cy0 + cy1) / 2
    # Direct SVG plans can have any number of panels per placement role.
    flanks = {prefix: [k for k in bounds if k.startswith(prefix)] for prefix in ("UPPER", "LOWER")}
    baseline = {}
    for prefix, name in (("UPPER", "HEM_LEFT"), ("LOWER", "HEM_RIGHT")):
        values = [bounds[k][1 if prefix == "UPPER" else 3] for k in flanks[prefix]]
        baseline[prefix] = (hems[name][0].y / 1000 if name in hems else
                            (min if prefix == "UPPER" else max)(values, default=cy))
    flank_x = max((bounds[k] for k in flanks["UPPER"] or flanks["LOWER"]),
                  key=lambda box: box[2]-box[0], default=bounds["CENTER"])
    flank_center = (flank_x[0] + flank_x[2]) / 2
    flank_height = max([0.0] + [bounds[k][3]-baseline["UPPER"] for k in flanks["UPPER"]]
                       + [baseline["LOWER"]-bounds[k][1] for k in flanks["LOWER"]])
    half_width = max(abs(bounds[k][i]-cy) for k in bounds
                     if k.startswith(("CENTER", "TOP", "STRIP")) for i in (1, 3))
    half_length = (cx1 - cx0) / 2
    if target is None:
        target = _vehicle_target(flank_x[2] - flank_x[0])
    frame, origin = np.eye(3), np.zeros(3)
    roof = flank_height + BODY_CLEARANCE
    if target:
        frame, origin, lo, hi = _vehicle_frame(target)
        half_width = max(half_width, (hi[0] - lo[0]) / 2)
        half_length = max(half_length, (hi[1] - lo[1]) / 2)
        roof = (hi[2] - lo[2]) / 2 + BODY_CLEARANCE
    # Each plane is defined by an origin and two unit paper axes. The source
    # positions of shared stitches never influence the initial 3D positions.
    planes = {}

    def plane(key, anchor, dx, dy):
        planes[key] = (np.asarray(anchor) @ frame + origin, np.array([dx, dy]) @ frame)

    for key in bounds:
        if not key.startswith(("CENTER", "TOP", "STRIPUPPER", "STRIPLOWER")):
            continue
        shift = 0 if key == "CENTER" else (PANEL_GAP if key.startswith("STRIPUPPER") else -PANEL_GAP)
        if key.startswith("TOP"):
            shift = PANEL_GAP if bounds[key][1]+bounds[key][3] < 2*cy else -PANEL_GAP
        plane(key, (cy + shift, cx, roof), (0, -1, 0), (-1, 0, 0))
    for prefix, sign in [("UPPER", 1), ("LOWER", -1)]:
        for key in flanks[prefix]:
            z = roof - PANEL_GAP - flank_height - sign * baseline[prefix]
            if key.endswith("WHITE") or (key[-1].isdigit() and key == flanks[prefix][0]):
                z -= PANEL_GAP
            plane(
                key,
                (sign * (half_width + BODY_CLEARANCE), flank_center, z),
                (0, -1, 0),
                (0, 0, sign),
            )
    for prefix, sign in [("LEFTEND", 1), ("RIGHTEND", -1)]:
        ends = sorted(
            (key for key in bounds if key.startswith(prefix)),
            key=lambda key: bounds[key][0],
            reverse=sign == 1,
        )
        level = roof - PANEL_GAP
        for key in ends:
            x0, _, x1, _ = bounds[key]
            inner = x1 if sign == 1 else x0
            plane(
                key,
                (cy, sign * (half_length + BODY_CLEARANCE), level - sign * inner),
                (0, 0, sign),
                (-1, 0, 0),
            )
            level -= x1 - x0 + PANEL_GAP
        # Balance every external seam of the stack by arc length. Internal
        # end-to-end joins move together and cannot affect its translation.
        moment = length = 0.0
        for a, b in pairs:
            if b.split("_")[1] in ends:
                a, b = b, a
            end, side = a.split("_")[1], b.split("_")[1]
            if end not in ends or side in ends or side not in planes:
                continue
            edge = np.asarray(seams[a])[:, :2] / 1000
            flank = np.asarray(seams[b])[:, :2] / 1000
            if len(edge) != len(flank):
                raise ValueError(f"Unequal stitch counts on {a} and {b}")
            anchor, axes = planes[end]
            side_anchor, side_axes = planes[side]
            dz = (side_anchor[2] + flank @ side_axes[:, 2]
                  - anchor[2] - edge @ axes[:, 2])
            weights = np.linalg.norm(np.diff(edge, axis=0), axis=1)
            moment += weights @ ((dz[:-1] + dz[1:]) / 2)
            length += weights.sum()
        if length:
            for key in ends:
                planes[key][0][2] += moment / length
    return planes, target


def build_covers(filepath, semantic, source, selection, *, batch=False, preview_material=None):
    """Triangulate the paper once, then position it independently on each vehicle."""
    panels, seams, hems, pairs = semantic
    targets = [None]
    if batch:
        lengths = [np.ptp(np.asarray(points)[:, 0] / 1000) for name, points in panels.items()
                   if name.startswith(("PANEL_UPPER", "PANEL_LOWER"))]
        length = max(lengths, default=np.ptp(np.asarray(panels["PANEL_CENTER"])[:, 0] / 1000))
        targets = _vehicle_targets(length, selection, batch=True)
    fabrics = {el.get("id"): el.get("data-fabric")
               for el in source.find(".//*[@id='PANEL']")}
    face_runs = []
    hem_owners = {
        el.get("id"): el.get("data-panel") for el in source.find(".//*[@id='HEM']")
    }
    outlines = defaultdict(dict)
    for name, points in {**seams, **hems}.items():
        owner = hem_owners[name] if name in hems else name.split("_")[1]
        outlines[owner][name] = [(round(p.x, 2), round(p.y, 2)) for p in points]
    if {"PANEL_" + key for key in outlines} != set(panels):
        raise ValueError("Missing panel or stitch ownership")

    pieces, faces, groups, paths = {}, [], defaultdict(list), {}
    flat = []
    offset = 0
    for owner, strokes in outlines.items():
        ring = _ring(strokes.values())
        coords, tris, indices = _triangulate(ring)
        side = owner.startswith(("UPPER", "LOWER"))
        upper = owner.startswith("UPPER")
        xy = np.asarray(coords)[:, :2] / 1000
        pieces[owner] = xy
        flat.append(np.column_stack((-xy[:, 1], -xy[:, 0], np.zeros(len(xy)))))
        # Outward winding: roof points up; the two sides point out.
        for tri in tris:
            a, b, c = [coords[i] for i in tri]
            positive = (b - a).cross(c - a) > 0
            ordered = tri if not positive else tri[::-1]
            faces.append(tuple(offset + j for j in ordered))
        members = list(range(offset, offset + len(xy)))
        groups["PANEL_" + owner] = members
        fabric = fabrics.get("PANEL_" + owner)
        face_runs.append((fabric, len(faces)))
        if fabric == "firm":
            groups["CC_FABRIC_FIRM"].extend(members)
        groups["PANEL_" + (("LEFT" if upper else "RIGHT") if side else "TOP")].extend(
            members
        )
        for name, points in strokes.items():
            path = [offset + indices[p] for p in points]
            groups[name] = paths[name] = path
            if name in seams:
                groups[name + "_A"], groups[name + "_B"] = [path[0]], [path[-1]]
        offset += len(xy)
    # A local rule can split one hem across multiple panels.
    for name, path in paths.items():
        base, _, index = name.rpartition("_")
        if name in hems and index.isdigit() and base in hems:
            groups[base].extend(path)
    # A pickup without end caps has three separate hem strokes at each
    # end. Include all three in the perimeter group used by cloth setup.
    for end in ("HEM_TOP_FRONT", "HEM_TOP_REAR"):
        if end in hems:
            for suffix in ("_UPPER", "_LOWER"):
                if end + suffix in hems:
                    groups[end].extend(paths[end + suffix])
    springs = set()
    for a, b in pairs:
        if len(paths[a]) != len(paths[b]):
            raise ValueError(f"Unequal stitch counts on {a} and {b}")
        springs.update(tuple(sorted(edge)) for edge in zip(paths[a], paths[b]))
    flat = np.vstack(flat).astype(np.float32).ravel()
    springs = sorted(springs)
    # Faces are contiguous by panel. Share the slot indices across the batch.
    materials = []
    if preview_material and any(f in ("firm", "soft") for f, _ in face_runs):
        slots = {}
        indices = np.empty(len(faces), dtype=np.int32)
        start = 0
        for fabric, stop in face_runs:
            key = fabric if fabric in ("firm", "soft") else None
            if key not in slots:
                slots[key] = len(materials)
                materials.append(preview_material(key))
            indices[start:stop] = slots[key]
            start = stop
    covers = []
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for target in targets:
        planes, target = _panel_planes(panels, hems, seams, pairs, target=target)
        verts = np.vstack([xy @ planes[key][1] + planes[key][0] for key, xy in pieces.items()])
        cover = _create_cover(filepath, target, verts, springs, faces, flat, groups, len(panels))
        for material in materials:
            cover.data.materials.append(material)
        if len(materials) > 1:
            cover.data.polygons.foreach_set("material_index", indices)
        covers.append(cover)
    print(f"Reconstructed sewing: {len(panels)} panels, {len(pairs)} pairs, "
          f"{len(springs)} springs × {len(covers)}")
    return covers


def _create_cover(filepath, target, verts, springs, faces, flat, groups, panel_count):
    # Store local mesh coordinates around its placement origin. This keeps
    # object-space pins, rest lengths and the transform well conditioned.
    origin = (verts.min(axis=0) + verts.max(axis=0)) / 2
    mesh = bpy.data.meshes.new(filepath.stem)
    mesh.from_pydata((verts - origin).tolist(), springs, faces)
    mesh.update(calc_edges=True, calc_edges_loose=True)
    obj = bpy.data.objects.new(filepath.stem, mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = origin.tolist()
    if target is not None:
        _bind_vehicle(obj, target)
    obj.shape_key_add(name="Basis")
    original = obj.shape_key_add(name="Flat pattern (1:1)")
    original.data.foreach_set("co", flat)
    original.value = 0.0
    for name, indices in groups.items():
        obj.vertex_groups.new(name=name).add(indices, 1, "REPLACE")
    obj["cloth_panel_count"] = panel_count
    obj["semantic_sewing_svg"] = str(filepath)
    obj["semantic_sewing_edges"] = len(springs)
    obj["cloth_target_edge_mm"] = 50
    return obj


def build(filepath, semantic):
    """Standalone single-cover entry point."""
    obj, = build_covers(filepath, semantic, ET.parse(filepath), None)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj
