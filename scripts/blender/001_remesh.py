import bpy
import math
import re
from mathutils import Vector
from mathutils import geometry


# ============================================================
# USER SETTINGS
# ============================================================

TARGET_EDGE_MM = 50.0

# 多大的转角视为真实版型拐角。
# 拐角会被强制保留，避免圆角化/削角。
CORNER_ANGLE_DEG = 20.0

# 内部采样点距离版型边缘至少多少个网格尺寸。
# 越大越不容易产生细长三角形。
BOUNDARY_CLEARANCE_FACTOR = 0.28

# 平面容差
PLANAR_TOLERANCE_MM = 2.0

# CDT 数值容差
CDT_EPSILON = 1e-7


# Blender 中按：
# 1 BU = 1 m
TARGET = TARGET_EDGE_MM / 1000.0
PLANAR_TOL = PLANAR_TOLERANCE_MM / 1000.0


# ============================================================
# HELPERS
# ============================================================

def ensure_active_mesh(obj):
    """Convert the active Curve in place and return the resulting Mesh object."""

    if obj.type == 'MESH':
        return obj

    if obj.type != 'CURVE':
        raise RuntimeError(
            f"当前对象类型为 {obj.type}，只支持 Mesh 或 Curve。"
        )

    if obj.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    # Object Convert acts on every selected convertible object. Isolate the
    # active pattern so unrelated selected curves are not modified.
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    source_name = obj.name
    result = bpy.ops.object.convert(
        target='MESH',
        keep_original=False,
    )

    if result != {'FINISHED'}:
        raise RuntimeError(
            f"Curve '{source_name}' 自动转换 Mesh 失败。"
        )

    converted = bpy.context.active_object

    if converted is None or converted.type != 'MESH':
        raise RuntimeError(
            f"Curve '{source_name}' 转换后没有得到活动 Mesh。"
        )

    print(
        f"Curve 自动转换完成: {source_name} → {converted.name} "
        f"({len(converted.data.vertices)} vertices)"
    )

    return converted


def polygon_area_2d(poly):
    area = 0.0
    n = len(poly)

    for i in range(n):
        p = poly[i]
        q = poly[(i + 1) % n]
        area += p.x * q.y - q.x * p.y

    return area * 0.5


def polyline_length(poly):
    total = 0.0
    n = len(poly)

    for i in range(n):
        total += (poly[(i + 1) % n] - poly[i]).length

    return total


def newell_normal(points):
    n = Vector((0.0, 0.0, 0.0))

    count = len(points)

    for i in range(count):
        p = points[i]
        q = points[(i + 1) % count]

        n.x += (p.y - q.y) * (p.z + q.z)
        n.y += (p.z - q.z) * (p.x + q.x)
        n.z += (p.x - q.x) * (p.y + q.y)

    if n.length < 1e-10:
        raise RuntimeError("无法计算版片平面法线。")

    n.normalize()
    return n


def find_boundary_loops(mesh):
    """
    从 Mesh 找最外层闭合 Boundary。
    有 Face 时：
        只使用仅连接 1 个面的边。
    没有 Face 时：
        使用所有边。
    """

    edge_face_count = {}

    for e in mesh.edges:
        key = tuple(sorted(e.vertices))
        edge_face_count[key] = 0

    for poly in mesh.polygons:
        verts = list(poly.vertices)

        for i in range(len(verts)):
            key = tuple(sorted((
                verts[i],
                verts[(i + 1) % len(verts)]
            )))

            edge_face_count[key] = edge_face_count.get(key, 0) + 1

    if len(mesh.polygons) > 0:
        boundary_edges = [
            key
            for key, count in edge_face_count.items()
            if count == 1
        ]
    else:
        boundary_edges = [
            tuple(e.vertices)
            for e in mesh.edges
        ]

    if not boundary_edges:
        raise RuntimeError("没有找到版型 Boundary Edge。")

    adjacency = {}

    for a, b in boundary_edges:
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)

    # 找所有闭合 component
    unvisited = set(adjacency.keys())
    loops = []

    while unvisited:

        seed = next(iter(unvisited))

        component = set()
        stack = [seed]

        while stack:
            v = stack.pop()

            if v in component:
                continue

            component.add(v)
            unvisited.discard(v)

            for nb in adjacency.get(v, []):
                if nb not in component:
                    stack.append(nb)

        # 闭合环要求每个点 degree = 2
        if not all(
            len([x for x in adjacency[v] if x in component]) == 2
            for v in component
        ):
            continue

        start = next(iter(component))
        loop = [start]

        prev = None
        current = start

        while True:

            neighbors = [
                n for n in adjacency[current]
                if n in component and n != prev
            ]

            if not neighbors:
                break

            nxt = neighbors[0]

            if nxt == start:
                break

            loop.append(nxt)

            prev = current
            current = nxt

            if len(loop) > len(component) + 5:
                break

        if len(loop) >= 3:
            loops.append(loop)

    if not loops:
        raise RuntimeError(
            "没有找到完整闭合边界。\n"
            "请先在 Edit Mode 执行：A → M → By Distance。"
        )

    # 按周长排序，但保留 Ctrl+J 后的全部独立版片。
    def loop_perimeter(loop):
        result = 0.0

        for i in range(len(loop)):
            p = mesh.vertices[loop[i]].co
            q = mesh.vertices[loop[(i + 1) % len(loop)]].co
            result += (q - p).length

        return result

    loops.sort(key=loop_perimeter, reverse=True)

    return loops


def turning_angle(poly, i):

    n = len(poly)

    prev = poly[(i - 1) % n]
    cur = poly[i]
    nxt = poly[(i + 1) % n]

    a = cur - prev
    b = nxt - cur

    if a.length < 1e-9 or b.length < 1e-9:
        return 180.0

    a.normalize()
    b.normalize()

    d = max(-1.0, min(1.0, a.dot(b)))

    return math.degrees(math.acos(d))


def interpolate_polyline(points, distance):

    if distance <= 0:
        return points[0].copy()

    remain = distance

    for i in range(len(points) - 1):

        a = points[i]
        b = points[i + 1]

        seg = b - a
        length = seg.length

        if length < 1e-12:
            continue

        if remain <= length:
            return a + seg * (remain / length)

        remain -= length

    return points[-1].copy()


def resample_segment(points, spacing):
    """
    对一个开放 polyline 均匀重采样。
    保留起点，不包含终点。
    """

    total = 0.0

    for i in range(len(points) - 1):
        total += (points[i + 1] - points[i]).length

    if total < 1e-9:
        return [points[0].copy()]

    segments = max(1, math.ceil(total / spacing))

    real_spacing = total / segments

    result = []

    for i in range(segments):

        d = i * real_spacing
        result.append(interpolate_polyline(points, d))

    return result


def resample_closed_boundary(poly, spacing):

    n = len(poly)

    corners = []

    for i in range(n):

        angle = turning_angle(poly, i)

        if angle >= CORNER_ANGLE_DEG:
            corners.append(i)

    # 完全光滑轮廓时至少保留一个 anchor
    if not corners:
        corners = [0]

    result = []

    for ci in range(len(corners)):

        start = corners[ci]
        end = corners[(ci + 1) % len(corners)]

        path = [poly[start]]

        idx = start

        while True:

            idx = (idx + 1) % n

            path.append(poly[idx])

            if idx == end:
                break

        sampled = resample_segment(path, spacing)

        result.extend(sampled)

    # 去掉可能出现的重复点
    cleaned = []

    for p in result:

        if not cleaned:
            cleaned.append(p)
        elif (p - cleaned[-1]).length > spacing * 0.05:
            cleaned.append(p)

    if len(cleaned) >= 2:
        if (cleaned[0] - cleaned[-1]).length < spacing * 0.05:
            cleaned.pop()

    return cleaned


def boundary_row(boundary, y, clearance):
    """Reuse ray crossings and possible clearance violations along a lattice row."""
    crossings, nearby = [], []
    # Match the single-precision y of the Vector candidates below.
    y = Vector((0, y)).y
    pad = clearance + 1e-6
    for i, a in enumerate(boundary):
        b = boundary[i - 1]
        if (a.y > y) != (b.y > y):
            crossings.append((b.x - a.x) * (y - a.y) / ((b.y - a.y) + 1e-30) + a.x)
        if min(a.y, b.y) - pad <= y <= max(a.y, b.y) + pad:
            nearby.append((min(a.x, b.x) - pad, max(a.x, b.x) + pad, b, a))
    return crossings, nearby


def point_segment_distance(p, a, b):

    ab = b - a

    denom = ab.length_squared

    if denom < 1e-16:
        return (p - a).length

    t = (p - a).dot(ab) / denom
    t = max(0.0, min(1.0, t))

    nearest = a + ab * t

    return (p - nearest).length


# ============================================================
# MAIN
# ============================================================

def imported_panels():
    """Resolve one imported SVG, including Blender's duplicate name suffixes."""
    selected = set(bpy.context.selected_objects)
    candidates = {}
    for curve in bpy.context.visible_objects:
        if curve.type != 'CURVE' or not curve.name.upper().startswith("PANEL_"):
            continue
        for collection in curve.users_collection:
            if re.search(r"\.svg(?:\.\d+)?$", collection.name, re.I):
                candidates.setdefault(collection, []).append(curve)
    matches = [
        (collection, panels) for collection, panels in candidates.items()
        if not selected or any(o in selected and o.type == 'CURVE' for o in collection.objects)
    ]
    if len(matches) > 1:
        raise RuntimeError("存在多个 SVG，请只选中目标 SVG 中的一个 PANEL 裁片。")
    if not matches:
        return None
    collection, panels = matches[0]
    if any(o.type == 'CURVE' and o.name.upper().startswith("PANEL_") and o not in panels
           for o in collection.objects):
        raise RuntimeError("请先显示该 SVG 集合中的所有 PANEL 裁片，避免生成不完整的网格。")
    if any(not s.use_cyclic_u for panel in panels for s in panel.data.splines):
        raise RuntimeError("SVG 中存在未闭合的 PANEL 裁片，请先修复边界。")
    return collection, sorted(panels, key=lambda panel: panel.name)


def svg_boundaries(panels):
    # Read evaluated curves without joining or converting the source objects.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    loops = []
    for panel in panels:
        evaluated = panel.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            for loop in find_boundary_loops(mesh):
                loops.append([evaluated.matrix_world @ mesh.vertices[i].co for i in loop])
        finally:
            evaluated.to_mesh_clear()
    return loops


svg_group = imported_panels() if bpy.context.mode == 'OBJECT' else None
obj = bpy.context.active_object

if not svg_group and (obj is None or not obj.select_get()):
    raise RuntimeError("请先选中一块车罩版片。")

if svg_group:
    output_collection, panels = svg_group
    source_name = re.sub(r"\.svg(?:\.\d+)?$", "", output_collection.name, flags=re.I) + "_PANELS"
    boundary_3d_loops = svg_boundaries(panels)
else:
    obj = ensure_active_mesh(obj)
    if any(abs(scale - 1.0) > 1e-4 for scale in obj.scale):
        raise RuntimeError("请先对版片执行 Ctrl + A → Scale，确保 Scale = 1,1,1")
    source_name = obj.name
    output_collection = obj.users_collection[0]
    mesh = obj.data
    boundary_3d_loops = [
        [mesh.vertices[index].co.copy() for index in loop]
        for loop in find_boundary_loops(mesh)
    ]

all_boundary_3d = [
    point
    for loop in boundary_3d_loops
    for point in loop
]


# ============================================================
# 建立版片二维坐标系
# ============================================================

normal = newell_normal(boundary_3d_loops[0])

origin = boundary_3d_loops[0][0].copy()


# 找最长边作为 U 轴，数值更稳定
longest = None
longest_len = 0.0

for boundary_3d in boundary_3d_loops:

    for i in range(len(boundary_3d)):

        a = boundary_3d[i]
        b = boundary_3d[(i + 1) % len(boundary_3d)]

        d = b - a

        if d.length > longest_len:
            longest = d
            longest_len = d.length

if longest is None or longest.length < 1e-9:
    raise RuntimeError("版片边界无有效长度。")

u_axis = longest.normalized()

# 去掉可能存在的法线方向分量
u_axis = (
    u_axis
    - normal * u_axis.dot(normal)
).normalized()

v_axis = normal.cross(u_axis).normalized()


def project_2d(p):

    d = p - origin

    return Vector((
        d.dot(u_axis),
        d.dot(v_axis)
    ))


def reconstruct_3d(p):

    return (
        origin
        + u_axis * p.x
        + v_axis * p.y
    )


boundary_2d_raw_loops = [
    [project_2d(point) for point in boundary_3d]
    for boundary_3d in boundary_3d_loops
]


# 检查平面程度
max_plane_error = 0.0

for p in all_boundary_3d:

    error = abs((p - origin).dot(normal))

    max_plane_error = max(
        max_plane_error,
        error
    )

if max_plane_error > PLANAR_TOL:
    raise RuntimeError(
        f"版片不是足够平的二维 Mesh。\n"
        f"最大平面误差：{max_plane_error * 1000:.2f} mm"
    )


# 保证每块独立版片 CCW
for boundary_2d_raw in boundary_2d_raw_loops:
    if polygon_area_2d(boundary_2d_raw) < 0:
        boundary_2d_raw.reverse()


# ============================================================
# 重采样 Boundary
# ============================================================

boundary_loops = [
    resample_closed_boundary(boundary_2d_raw, TARGET)
    for boundary_2d_raw in boundary_2d_raw_loops
]

for boundary in boundary_loops:
    if polygon_area_2d(boundary) < 0:
        boundary.reverse()

boundary = [point for loop in boundary_loops for point in loop]
boundary_count = len(boundary)


# ============================================================
# 生成内部六角形采样点
# ============================================================

dx = TARGET
dy = TARGET * math.sqrt(3.0) / 2.0

clearance = TARGET * BOUNDARY_CLEARANCE_FACTOR

interior = []

for panel_boundary in boundary_loops:

    min_x = min(p.x for p in panel_boundary)
    max_x = max(p.x for p in panel_boundary)
    min_y = min(p.y for p in panel_boundary)
    max_y = max(p.y for p in panel_boundary)

    row = 0
    y = min_y + dy * 0.5

    while y < max_y:

        crossings, nearby = boundary_row(panel_boundary, y, clearance)
        offset = 0.5 * dx if row % 2 else 0.0
        x = min_x + dx * 0.5 + offset

        while x < max_x:

            p = Vector((x, y))

            if sum(p.x < cut for cut in crossings) % 2 and all(
                point_segment_distance(p, a, b) >= clearance
                for lo, hi, a, b in nearby if lo <= p.x <= hi
            ):
                interior.append(p)

            x += dx

        y += dy
        row += 1


print(
    "Boundary loops / vertices:",
    len(boundary_loops),
    "/",
    boundary_count
)

print(
    "Interior samples:",
    len(interior)
)


# ============================================================
# Constrained Delaunay Triangulation
# ============================================================

input_vertices = boundary + interior

constraint_edges = []
constraint_faces = []
boundary_offset = 0

for panel_boundary in boundary_loops:

    panel_count = len(panel_boundary)
    panel_indices = list(range(boundary_offset, boundary_offset + panel_count))

    constraint_edges.extend(
        (
            panel_indices[index],
            panel_indices[(index + 1) % panel_count],
        )
        for index in range(panel_count)
    )
    constraint_faces.append(panel_indices)
    boundary_offset += panel_count


result = geometry.delaunay_2d_cdt(
    input_vertices,
    constraint_edges,
    constraint_faces,

    # output_type = 1
    # triangles inside constraints
    1,

    CDT_EPSILON,

    True
)

(
    out_vertices,
    out_edges,
    out_faces,
    orig_verts,
    orig_edges,
    orig_faces
) = result


if not out_faces:
    raise RuntimeError(
        "Delaunay 没有生成任何面。\n"
        "请检查版型是否自交。"
    )


# ============================================================
# 建立新的 Cloth Mesh
# ============================================================

verts_3d = [
    reconstruct_3d(p)
    for p in out_vertices
]


new_mesh = bpy.data.meshes.new(
    source_name + "_CLOTH_MESH"
)

new_mesh.from_pydata(
    verts_3d,
    [],
    out_faces
)

new_mesh.update()


name_mm = int(round(TARGET_EDGE_MM))

new_obj = bpy.data.objects.new(
    f"{source_name}_CLOTH_{name_mm}mm",
    new_mesh
)

output_collection.objects.link(new_obj)

if not svg_group:
    new_obj.matrix_world = obj.matrix_world.copy()


# ============================================================
# 创建 Boundary Vertex Group
# ============================================================

boundary_output_indices = []

for output_index, source_ids in enumerate(orig_verts):

    if any(
        source_id < boundary_count
        for source_id in source_ids
    ):
        boundary_output_indices.append(output_index)


vg = new_obj.vertex_groups.new(
    name="CLOTH_BOUNDARY"
)

if boundary_output_indices:

    vg.add(
        boundary_output_indices,
        1.0,
        'REPLACE'
    )


# ============================================================
# 保存参数
# ============================================================

new_obj["cloth_target_edge_mm"] = TARGET_EDGE_MM
new_obj["cloth_boundary_vertices"] = len(boundary_output_indices)
new_obj["cloth_panel_count"] = len(boundary_loops)


# ============================================================
# 选择生成结果
# ============================================================

bpy.ops.object.select_all(
    action='DESELECT'
)

new_obj.select_set(True)

bpy.context.view_layer.objects.active = new_obj


print("")
print("===================================")
print("车罩 Cloth Mesh 创建完成")
print("===================================")
print(
    "Object:",
    new_obj.name
)
print(
    "Vertices:",
    len(new_mesh.vertices)
)
print(
    "Faces:",
    len(new_mesh.polygons)
)
print(
    "Panels:",
    len(boundary_loops)
)
print(
    "Target:",
    TARGET_EDGE_MM,
    "mm"
)
print("===================================")
