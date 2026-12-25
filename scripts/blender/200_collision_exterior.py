"""Standalone Blender exterior-envelope collider; run on selected vehicle meshes.

World Z is up. Millimetres respect scene.unit_settings.scale_length.
Only the nearest surface from each of six axial directions contributes. Fill
between opposing hits, close small gaps, and remesh this solid envelope, never
the original high-poly/interior topology. This intentionally bridges undercuts,
wheel wells and spaces under wings; it is a drape collider, not a fit reference.
Open bodywork can expose interior parts; details below the voxel size can vanish.
"""

import math
import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


VOXEL_SIZE_MM = 40.0
GAP_CLOSE_CELLS = 1
TARGET_TRIANGLES = 12000
MAX_GRID_CELLS = 2000000
MAX_SOURCE_TRIANGLES = 8000000
SMOOTH_ITERATIONS = 2
SMOOTH_FACTOR = 0.15
COLLISION_THICKNESS_MM = 1.0
SURFACE_CLEARANCE_MM = 6.0
GENERATED_TAG = "car_cover_generated_collision_proxy"
SUFFIX = " Exterior Collision"
COLLECTION_NAME = "CC Collision"


def log(message):
    print(f"[CC EXTERIOR] {message}", flush=True)


def select_only(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def apply(obj, modifier):
    select_only(obj)
    if "FINISHED" not in bpy.ops.object.modifier_apply(modifier=modifier.name):
        raise RuntimeError(f"Failed to apply {modifier.name}")


def collision_collection(scene):
    """One collection per scene holds every generated collider.

    Per-scene (not a global name lookup) so colliders never leak into another
    vehicle's scene, where every Collision mesh would join the cloth solve.
    """
    for collection in scene.collection.children_recursive:
        if collection.get(GENERATED_TAG):
            return collection
    collection = bpy.data.collections.new(COLLECTION_NAME)
    collection[GENERATED_TAG] = True
    scene.collection.children.link(collection)
    return collection


def antenna_faces(points, triangles, scale):
    """Find a single thin mast above the roof, in world Z, without editing the car.

    Work before ray casting so discarded tips cannot reappear in clearance
    samples. Reject broad roof furniture, paired rails and ambiguous peaks.
    """
    xyz = np.asarray(points, dtype=np.float64) * (1000.0 * scale)
    faces = np.asarray(triangles, dtype=np.int32)
    referenced = np.zeros(len(xyz), dtype=bool)
    referenced[faces] = True
    used = xyz[referenced]
    span = np.ptp(used, axis=0)
    if min(span[:2]) < 1000 or span[2] < 850:
        return None
    top = used[:, 2].max()
    tip = used[used[:, 2] >= top - 70, :2]
    if min(np.ptp(tip, axis=0)) > 32 or max(np.ptp(tip, axis=0)) > 125:
        return None
    # The first point outside the narrow mast footprint bounds the roof.
    center = (tip.max(axis=0) + tip.min(axis=0)) / 2
    # A sparsely tessellated whip may have only its round cap in the top
    # slice. In that case allow tilt along the length of the vehicle.
    narrow = int(np.argmin(span[:2] if max(np.ptp(tip, axis=0)) < 32
                           else np.ptp(tip, axis=0)))
    limits = np.full(2, 255.0)
    limits[narrow] = 42.0
    outside = np.any(np.abs(used[:, :2] - center) > limits, axis=1)
    roof = used[outside, 2].max()
    if not 70 <= top - roof <= 550:
        return None
    # Keep bases and other surfaces below the roof. Long thin triangles
    # spanning from a fender to the tip are removed as a whole.
    remove = (xyz[:, 2] > roof + 0.01)[faces].any(axis=1)
    if not remove.any() or remove.all():
        return None
    footprint = xyz[faces[remove].ravel(), :2]
    if np.any(np.abs(footprint - center) > limits + 30):
        return None
    return remove


def source_trees(sources, *, antenna_stats=None):
    """Evaluate one mesh at a time; no source decimation or normal dependency."""
    trees = []
    low = Vector((math.inf,) * 3)
    high = Vector((-math.inf,) * 3)
    total = 0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for source in sources:
        evaluated = source.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            mesh.calc_loop_triangles()
            if not mesh.loop_triangles:
                continue
            total += len(mesh.loop_triangles)
            if total > MAX_SOURCE_TRIANGLES:
                raise RuntimeError("Evaluated triangle budget exceeded; disable unnecessary subdivision.")
            points = [evaluated.matrix_world @ v.co for v in mesh.vertices]
            triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
            remove = antenna_faces(points, triangles, bpy.context.scene.unit_settings.scale_length)
            if remove is not None:
                count = int(remove.sum())
                triangles = [tri for tri, drop in zip(triangles, remove) if not drop]
                if antenna_stats is not None:
                    antenna_stats.append(count)
                log(f"Excluded {count} antenna triangles from {source.name}")
            used = {index for tri in triangles for index in tri}
            for index in used:
                point = points[index]
                if not all(math.isfinite(value) for value in point):
                    raise RuntimeError(f"Non-finite geometry: {source.name}")
                for axis in range(3):
                    low[axis] = min(low[axis], point[axis])
                    high[axis] = max(high[axis], point[axis])
            trees.append(BVHTree.FromPolygons(points, triangles, all_triangles=True))
        finally:
            evaluated.to_mesh_clear()
    if not trees:
        raise RuntimeError("No evaluated faces in selection")
    log(f"BVH ready: {total:,} evaluated triangles in {len(trees)} meshes")
    return trees, low, high


def nearest_hit(trees, origin, direction, distance):
    nearest = None
    for tree in trees:
        point, _normal, _index, hit_distance = tree.ray_cast(origin, direction, distance)
        if point is not None and (nearest is None or hit_distance < nearest[0]):
            nearest = hit_distance, point
    return None if nearest is None else nearest[1]


def sample_envelope(trees, low, high, voxel, samples=None):
    padding = GAP_CLOSE_CELLS + 3
    origin = low - Vector((padding * voxel,) * 3)
    shape = tuple(math.ceil((high[a] - low[a]) / voxel) + 2 * padding for a in range(3))
    if math.prod(shape) > MAX_GRID_CELLS:
        raise RuntimeError(f"Grid {shape} exceeds {MAX_GRID_CELLS:,} cells; check units or increase VOXEL_SIZE_MM")
    occupied = np.zeros(shape, dtype=bool)
    for axis in range(3):
        log(f"Sampling opposing exterior views on axis {axis + 1}/3; grid {shape}")
        transverse = [a for a in range(3) if a != axis]
        direction = Vector((0.0, 0.0, 0.0))
        direction[axis] = 1.0
        length = shape[axis] * voxel
        for i in range(shape[transverse[0]]):
            for j in range(shape[transverse[1]]):
                start = origin.copy()
                start[transverse[0]] += (i + 0.5) * voxel
                start[transverse[1]] += (j + 0.5) * voxel
                end = start + direction * length
                first = nearest_hit(trees, start, direction, length)
                last = nearest_hit(trees, end, -direction, length)
                if first is None or last is None:
                    continue
                lower, upper = sorted((first[axis], last[axis]))
                begin = max(0, math.floor((lower - origin[axis]) / voxel))
                finish = min(shape[axis] - 1, math.floor((upper - origin[axis]) / voxel))
                index = [slice(None)] * 3
                index[axis] = slice(begin, finish + 1)
                index[transverse[0]], index[transverse[1]] = i, j
                occupied[tuple(index)] = True
                if samples is not None:
                    for point, cell in zip(sorted((first, last), key=lambda p: p[axis]), (begin, finish)):
                        index[axis] = cell
                        samples.append((tuple(index), point))
    if not occupied.any():
        raise RuntimeError("Exterior sampling is empty; reduce VOXEL_SIZE_MM")
    return occupied, origin


def remove_mirror_pair(grid, cell_mm):
    """Clip one paired local bulge in the sampled envelope, never the source."""
    # Work in (length, height, width), in either horizontal orientation.
    length_axis = int(grid.shape[1] > grid.shape[0])
    rows = grid.transpose(length_axis, 2, 1 - length_axis)
    valid = rows.any(axis=2)
    y, z = np.nonzero(valid)
    length, height = np.ptp(y) + 1, np.ptp(z) + 1
    width = np.ptp(np.nonzero(grid.any(axis=(length_axis, 2)))[0]) + 1
    if length < 1.35 * width or cell_mm > 80:
        return 0
    # Inset from either side. A mirror must stick out beyond BOTH neighbouring
    # sections of the door, on both sides, at several adjacent heights.
    edges = np.stack((rows.argmax(2), rows[:, :, ::-1].argmax(2)), axis=2)
    radius = math.ceil(240 / cell_mm)
    if length <= 2 * radius:
        return 0
    mid = slice(radius, -radius)
    before, after = edges[:-2*radius], edges[2*radius:]
    depth = np.minimum(before, after) - edges[mid]
    paired = valid[mid] & valid[:-2*radius] & valid[2*radius:]
    paired &= depth.min(2) * cell_mm >= 80
    paired &= depth.max(2) * cell_mm <= 480
    paired &= (np.abs(before - after).max(2) * cell_mm <= 120)
    paired &= (rows.shape[2] - edges[mid].sum(2)) >= width * 0.88
    position = (np.arange(len(rows))[mid] - y.min()) / length
    elevation = (np.arange(rows.shape[1]) - z.min()) / height
    paired &= (position[:, None] > .15) & (position[:, None] < .85)
    paired &= (elevation > .44) & (elevation < .89)
    candidates = []
    # Group adjacent hits before editing. Reject tall/wide features and
    # ambiguous vehicles with multiple equally plausible pairs.
    hits = set(zip(*np.nonzero(paired)))
    while hits:
        stack = [hits.pop()]
        group = []
        while stack:
            i, j = stack.pop()
            group.append((i, j))
            for p in ((i-1, j), (i+1, j), (i, j-1), (i, j+1)):
                if p in hits:
                    hits.remove(p)
                    stack.append(p)
        a, b = np.array(group).T
        if (80 <= (np.ptp(a)+1)*cell_mm <= 400 and
                80 <= (np.ptp(b)+1)*cell_mm <= 440 and len(group) >= 4):
            candidates.append((a + radius, b))
    if len(candidates) != 1:
        return 0
    a, b = candidates[0]
    # The paired hits locate the mirror, but its cap and stalk can be
    # asymmetric or too narrow to pass the detection thresholds themselves.
    lo, hi = a.min(), a.max()
    margin = math.ceil(160 / cell_mm)

    def trim_row(j):
        # The windscreen can end inside the sampling window. Use the wider
        # available body section at this height, never the empty padding.
        # Exclude isolated trim or a thin pillar beyond the window.
        refs = [i for i in (lo-radius, hi+radius)
                if valid[i, j] and rows.shape[2] - edges[i, j].sum() >= width * .55]
        if not refs:
            return 0
        limit = edges[refs, j].min(axis=0)
        protrudes = valid[:, j] & (edges[:, j] < limit).any(axis=1)
        if not protrudes[lo:hi+1].any():
            return 0
        start, stop = lo, hi
        while start > lo-radius+1 and protrudes[start-1]:
            start -= 1
        while stop < hi+radius-1 and protrudes[stop+1]:
            stop += 1
        band = rows[start:stop+1, j]
        left, right = limit
        count = 0
        for side in (band[:, :left], band[:, rows.shape[2]-right:]):
            count += int(side.sum())
            side[:] = False
        return count

    removed = sum(trim_row(j) for j in range(b.min(), b.max()+1))
    for end, step in ((b.min(), -1), (b.max(), 1)):
        for offset in range(1, margin+1):
            j = end + step * offset
            if not 0 <= j < rows.shape[1]:
                break
            count = trim_row(j)
            if not count:
                break
            removed += count
    return removed


def fold_mirror_pair(grid, cell_mm):
    """Compress only the detected mirror profiles towards the wheel arches."""
    extended = grid.copy()
    if not remove_mirror_pair(grid, cell_mm):
        return 0

    # Use the same length/height/width coordinates as the pair detector.
    length_axis = int(grid.shape[1] > grid.shape[0])
    body = grid.transpose(length_axis, 2, 1 - length_axis)
    original = extended.transpose(length_axis, 2, 1 - length_axis)
    valid = body.any(axis=2)
    y, z = np.nonzero(valid)
    along = np.arange(len(body))
    ends = np.minimum(along - y.min(), y.max() - along) / max(1, np.ptp(y))
    elevation = (np.arange(body.shape[1]) - z.min()) / max(1, np.ptp(z))
    axles = (ends >= .10) & (ends <= .34)
    heights = (elevation >= .12) & (elevation <= .43)
    region = np.ix_(axles, heights)
    if not valid[region].any():
        grid[:] = extended
        return 0

    for side, opened in ((body, original), (body[:, :, ::-1], original[:, :, ::-1])):
        door = side.argmax(2)
        # A wheel or fender is wide across several heights. Discard thin
        # running boards first, then ignore isolated longitudinal outliers.
        band = np.where(valid[region], door[region], body.shape[2])
        insets = np.percentile(band, 35, axis=1, method="nearest")
        rim = int(np.percentile(insets, 5, method="nearest"))
        depth = door - opened.argmax(2)
        # Compress the curved cap and stalk together. Keep a small shoulder
        # even on slab-sided cars where the door is flush with the arches.
        shoulder = max(1, round(40 / cell_mm))
        keep = np.minimum(np.rint(depth * .65).astype(int), np.maximum(shoulder, door - rim))
        for i, j in zip(*np.nonzero(keep > 0)):
            span = slice(door[i, j] - keep[i, j], door[i, j])
            side[i, j, span] = opened[i, j, span]
    return int(np.count_nonzero(extended != grid))


def close_gaps(grid, iterations):
    """Six-neighbour morphological closing; padding prevents wraparound."""
    result = grid.copy()
    for dilate in (True, False):
        for _ in range(iterations):
            previous = result
            result = previous.copy()
            for axis in range(3):
                for shift in (-1, 1):
                    neighbour = np.roll(previous, shift, axis=axis)
                    if dilate:
                        result |= neighbour
                    else:
                        result &= neighbour
            for axis in range(3):
                for side in (0, -1):
                    boundary = [slice(None)] * 3
                    boundary[axis] = side
                    result[tuple(boundary)] = False
    return result


def boundary_mesh(grid, origin, voxel):
    """Emit only exposed voxel faces, sharing integer-grid corner vertices."""
    vertices, faces, lookup = [], [], {}
    for axis in range(3):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        for sign in (-1, 1):
            exposed = grid & ~np.roll(grid, -sign, axis=axis)
            for cell in np.argwhere(exposed):
                corners = []
                for du, dv in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    corner = [int(x) for x in cell]
                    corner[axis] += int(sign > 0)
                    corner[u] += du
                    corner[v] += dv
                    key = tuple(corner)
                    if key not in lookup:
                        lookup[key] = len(vertices)
                        vertices.append(tuple(origin[a] + key[a] * voxel for a in range(3)))
                    corners.append(lookup[key])
                faces.append(corners if sign > 0 else corners[::-1])
    mesh = bpy.data.meshes.new("CC Exterior Envelope")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    return mesh


def retain_exterior_and_validate(mesh):
    """Drop enclosed cavity surfaces/islands and reject broken final topology."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        unseen = set(bm.verts)
        components = []
        while unseen:
            seed = unseen.pop()
            component, stack = {seed}, [seed]
            while stack:
                for edge in stack.pop().link_edges:
                    for vertex in edge.verts:
                        if vertex in unseen:
                            unseen.remove(vertex)
                            component.add(vertex)
                            stack.append(vertex)
            components.append(component)
        if not components or not bm.faces:
            raise RuntimeError("Empty exterior mesh")
        # Largest enclosed spatial volume selects the body, not a dense small part.
        def extent(component):
            return math.prod(max(v.co[a] for v in component) - min(v.co[a] for v in component) for a in range(3))
        keep = max(components, key=extent)
        remove = [v for v in bm.verts if v not in keep]
        bmesh.ops.delete(bm, geom=remove, context="VERTS")
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        if any(not edge.is_manifold for edge in bm.edges) or any(not v.is_manifold for v in bm.verts):
            raise RuntimeError("Exterior is not manifold; increase VOXEL_SIZE_MM or GAP_CLOSE_CELLS")
        if abs(bm.calc_volume(signed=True)) <= 1e-12:
            raise RuntimeError("Exterior has no enclosed volume")
        if bm.calc_volume(signed=True) < 0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def surface_gaps(mesh, samples):
    """Signed distance at exterior ray hits. Negative means the shell cut inward."""
    tree = BVHTree.FromPolygons([v.co for v in mesh.vertices],
                                [p.vertices[:] for p in mesh.polygons])
    for point in samples:
        near, normal, face, distance = tree.find_nearest(point)
        yield face, distance if (near - point).dot(normal) >= 0 else -distance


def protect_surface(mesh, samples, clearance, voxel):
    """Lift close patches on the regular remesh before decimation creates thin faces."""
    lift = np.zeros(len(mesh.vertices))
    for face, gap in surface_gaps(mesh, samples):
        if -voxel <= gap < clearance:
            # Leave a small reserve for decimation. Bound the correction near
            # disconnected details so they cannot pull spikes out of the body.
            delta = min(0.4 * voxel, clearance - gap + 0.05 * voxel)
            for i in mesh.polygons[face].vertices:
                lift[i] = max(lift[i], delta)
    if not lift.any():
        return
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    a, b = edges.reshape(-1, 2).T
    for _ in range(3):
        spread = lift * 0.65
        np.maximum.at(lift, a, spread[b])
        np.maximum.at(lift, b, spread[a])
    coords = np.empty(len(lift) * 3, dtype=np.float32)
    normals = np.empty_like(coords)
    mesh.vertices.foreach_get("co", coords)
    mesh.vertices.foreach_get("normal", normals)
    coords.reshape(-1, 3)[:] += normals.reshape(-1, 3) * lift[:, None]
    mesh.vertices.foreach_set("co", coords)
    mesh.update()


def main(ignore_mirrors=False, clearance_mm=SURFACE_CLEARANCE_MM, *, mirror_mode=None):
    # Legacy callers can still request folding via ignore_mirrors.
    if mirror_mode is None:
        mirror_mode = "FOLD" if ignore_mirrors else "KEEP"
    if mirror_mode not in {"KEEP", "FOLD", "REMOVE"}:
        raise ValueError("Invalid mirror mode")
    if bpy.context.mode != "OBJECT":
        raise RuntimeError("Switch to Object Mode and select the original vehicle meshes")
    if (not math.isfinite(VOXEL_SIZE_MM) or VOXEL_SIZE_MM <= 0
            or not isinstance(GAP_CLOSE_CELLS, int) or GAP_CLOSE_CELLS < 0
            or TARGET_TRIANGLES < 100 or MAX_GRID_CELLS < 1000
            or SMOOTH_ITERATIONS < 0 or not 0 <= SMOOTH_FACTOR <= 1
            or not 0 <= clearance_mm <= 15 or COLLISION_THICKNESS_MM <= 0):
        raise ValueError("Invalid exterior collision settings")
    selected = list(bpy.context.selected_objects)
    active = bpy.context.view_layer.objects.active
    sources = [o for o in selected if o.type == "MESH" and o.visible_get()
               and not any(o.get(tag) for tag in (GENERATED_TAG, "car_cover_generated_collision_shell_test", "car_cover_generated_outer_shell_test"))
               and not any(m.type == "CLOTH" for m in o.modifiers)]
    if not sources:
        raise RuntimeError("Select visible original vehicle meshes, excluding cloth/proxies")
    scale = bpy.context.scene.unit_settings.scale_length
    voxel = VOXEL_SIZE_MM / (1000.0 * scale)
    obj = None
    try:
        antenna_stats = []
        trees, low, high = source_trees(sources, antenna_stats=antenna_stats)
        hits = [] if clearance_mm else None
        grid, origin = sample_envelope(trees, low, high, voxel, hits)
        del trees
        removed = 0
        # Probe a copy only. KEEP must retain every contact cell.
        open_pair = mirror_mode == "KEEP" and bool(remove_mirror_pair(grid.copy(), VOXEL_SIZE_MM))
        if mirror_mode == "FOLD":
            removed = fold_mirror_pair(grid, VOXEL_SIZE_MM)
        elif mirror_mode == "REMOVE":
            removed = remove_mirror_pair(grid, VOXEL_SIZE_MM)
        if mirror_mode != "KEEP":
            log(f"Mirror mode {mirror_mode}: removed {removed} cells")
        samples = [point for cell, point in (hits or ()) if grid[cell]]
        del hits
        log("Closing small gaps and extracting envelope boundary")
        grid = close_gaps(grid, GAP_CLOSE_CELLS)
        mesh = boundary_mesh(grid, origin, voxel)
        basis = active if active in sources else sources[0]
        obj = bpy.data.objects.new(basis.name + SUFFIX, mesh)
        collision_collection(bpy.context.scene).objects.link(obj)
        log("Remeshing the envelope and removing enclosed/disconnected surfaces")
        modifier = obj.modifiers.new("Exterior envelope remesh", "REMESH")
        modifier.mode = "VOXEL"
        modifier.voxel_size = voxel
        modifier.use_smooth_shade = True
        apply(obj, modifier)
        retain_exterior_and_validate(obj.data)
        modifier = obj.modifiers.new("Exterior smooth", "SMOOTH")
        modifier.factor = SMOOTH_FACTOR
        modifier.iterations = SMOOTH_ITERATIONS
        apply(obj, modifier)
        if samples:
            protect_surface(obj.data, samples, clearance_mm / (1000 * scale), voxel)
        obj.data.calc_loop_triangles()
        count = len(obj.data.loop_triangles)
        if count > TARGET_TRIANGLES:
            modifier = obj.modifiers.new("Exterior decimate", "DECIMATE")
            modifier.ratio = TARGET_TRIANGLES / count
            modifier.use_collapse_triangulate = True
            apply(obj, modifier)
        retain_exterior_and_validate(obj.data)
        if any(not math.isfinite(c) for v in obj.data.vertices for c in v.co):
            raise RuntimeError("Non-finite output geometry")
        obj["antenna_faces_removed"] = sum(antenna_stats)
        obj["surface_clearance_mm"] = clearance_mm
        if samples:
            gaps = np.array([gap for _, gap in surface_gaps(obj.data, samples)]) * (1000 * scale)
            obj["surface_samples"] = len(samples)
            obj["surface_outside_samples"] = int(np.count_nonzero(gaps < -0.1))
            log(f"After decimation: {obj['surface_outside_samples']}/{len(samples)} source samples outside shell")
        obj.modifiers.new("CC Exterior Collision", "COLLISION")
        obj.collision.thickness_outer = COLLISION_THICKNESS_MM / (1000.0 * scale)
        obj.collision.cloth_friction = 3.0
        obj.collision.use_culling = False
        obj.collision.use_normal = True
        obj[GENERATED_TAG] = True
        # The envelope is baked in world coordinates. Preserve the source's
        # longitudinal direction in shell space even if the shell is rotated.
        corners = [basis.matrix_world @ Vector(p) for p in basis.bound_box]
        axis = max((corners[i] - corners[0] for i in (4, 3, 1)),
                   key=lambda v: v.x * v.x + v.y * v.y)
        axis.z = 0
        obj["cc_axis_local"] = tuple(obj.matrix_world.inverted_safe().to_3x3() @ axis.normalized())
        obj["cc_source_vehicle"] = basis
        obj["exterior_method"] = "six_direction_first_hit_envelope"
        obj["voxel_size_mm"] = VOXEL_SIZE_MM
        obj["ignore_mirrors"] = mirror_mode != "KEEP"
        obj["mirror_mode"] = mirror_mode
        obj["cc_open_mirror_pair"] = open_pair
        obj["mirror_cells_removed"] = removed
        obj.hide_render = True
        obj.display_type = "WIRE"
        obj.show_in_front = True
        select_only(obj)
        obj.data.calc_loop_triangles()
        log(f"Created {obj.name}: {len(obj.data.loop_triangles):,} triangles; closed manifold exterior")
        if any(any(m.type == "COLLISION" for m in o.modifiers) for o in sources):
            log("Source Collision remains enabled. Use vehicle-only collision for this shell.")
        return obj
    except Exception:
        if obj is not None:
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        bpy.ops.object.select_all(action="DESELECT")
        for source in selected:
            source.select_set(True)
        bpy.context.view_layer.objects.active = active
        raise


class CC_OT_exterior_collision(bpy.types.Operator):
    bl_idname = "cc.exterior_collision"
    bl_label = "生成车身外包络碰撞体"
    bl_options = {"UNDO"}

    clearance_mm: bpy.props.FloatProperty(
        name="局部防穿透间距（mm）", default=SURFACE_CLEARANCE_MM, min=0, max=15,
        description="仅向外调整贴近车身的碰撞壳区域。0 关闭修正。实际间距受体素和减面影响",
    )

    mirror_mode: bpy.props.EnumProperty(
        name="外后视镜", default="KEEP", options={"SKIP_SAVE"},
        description="仅影响新碰撞体。车长方向应平行世界 X 或 Y 轴",
        items=(
            ("KEEP", "保留原状", "按原车轮廓生成碰撞体"),
            ("FOLD", "模拟折叠", "将成对镜壳收至接近轮拱最宽处，保留局部支撑"),
            ("REMOVE", "完全去除", "将成对镜壳削平至相邻车门轮廓"),
        ),
    )
    # Retain the old bpy.ops.cc.exterior_collision(ignore_mirrors=True) call.
    ignore_mirrors: bpy.props.BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=350)

    def execute(self, context):
        if self.ignore_mirrors and not self.properties.is_property_set("mirror_mode"):
            self.mirror_mode = "FOLD"
        try:
            proxy = main(clearance_mm=self.clearance_mm, mirror_mode=self.mirror_mode)
        except Exception as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        outside = proxy.get("surface_outside_samples", 0)
        if outside:
            self.report({"WARNING"}, f"仍有 {outside} 个车身采样点超出碰撞壳，请检查局部细节")
        if self.mirror_mode != "KEEP":
            message = "已模拟外后视镜折叠" if self.mirror_mode == "FOLD" else "已去除一对外后视镜"
            self.report({"INFO"}, message if proxy["mirror_cells_removed"]
                        else "未能明确识别一对外后视镜，已按原流程生成")
        return {"FINISHED"}


if __name__ == "__main__":
    if bpy.app.background:
        main()
    else:
        previous = getattr(bpy.types, CC_OT_exterior_collision.__name__, None)
        if previous:
            bpy.utils.unregister_class(previous)
        bpy.utils.register_class(CC_OT_exterior_collision)
        bpy.ops.cc.exterior_collision("INVOKE_DEFAULT")
