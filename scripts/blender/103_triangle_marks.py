"""Place equilateral triangles by their apex below the local panel seams."""

import json
import re
import runpy
from collections import defaultdict
from math import sqrt
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils.geometry import intersect_point_tri_2d

# Share the evaluated vehicle frame, panel selection and mark overlay.
source = Path(__file__).with_name("101_reflective_strips.py")
if source.is_file():
    marks = SimpleNamespace(**runpy.run_path(str(source)))
else:
    # Blender's Text Editor can supply a path inside the .blend file.
    from project_config import load_blender_script
    marks = load_blender_script(source.name)


CONFIG_PROPERTY = "cc_triangle_config"
HOLLOW = {
    "enabled": True, "offset_mm": 0.0, "edge_mm": 220.0, "stroke_mm": 40.0,
    "color_rgba": (1.0, 1.0, 1.0, 1.0),
}
# Keep the original front mark key so updating a cloth replaces its old decal.
DEFAULTS = {
    "top": {**HOLLOW, "seam_drop_mm": 150.0},
    "rear": {**HOLLOW, "seam_drop_mm": 100.0},
    "side": {
        "enabled": True, "sides": "BOTH", "offset_mm": 0.0, "seam_drop_mm": 100.0,
        "edge_mm": 90.0, "color_rgba": (1.0, 1.0, 1.0, 1.0),
    },
}
LABELS = {"top": "前部空心三角", "rear": "后部空心三角", "side": "侧片实心三角"}
SEAM = re.compile(r"(?:SEAM_)?(S\d{3,})_([A-Z][A-Z0-9]*)")
END = re.compile(r"(LEFTEND|RIGHTEND)\d*")


class PlacementError(ValueError):
    """The current simulated pose cannot accommodate the requested mark."""


def initial_config(cloth):
    saved = marks.mark_last_config(CONFIG_PROPERTY, marks._stored_config(cloth, CONFIG_PROPERTY))
    axis = marks._stored_config(cloth, marks.MARKS_CONFIG_PROPERTY).get("front_axis", "-Y")
    axis = marks._stored_config(cloth).get("front_axis", axis)
    config = {"front_axis": saved.get("front_axis", axis)}
    for key, defaults in DEFAULTS.items():
        prior = saved.get(key, {})
        # Old centroid/hem distances do not describe an apex-to-seam position.
        config[key] = {field: prior.get(field, value) for field, value in defaults.items()}
        if "seam_drop_mm" not in prior:
            config[key]["offset_mm"] = 0.0
    return config


def triangle_size(item):
    """Half base and circumradius in metres, and the hole's edge ratio."""
    edge = item["edge_mm"]
    if edge <= 0:
        raise ValueError("等边三角的边长必须大于零。")
    radius = edge / sqrt(3)
    inner = 0.0
    if "stroke_mm" in item:
        # Insetting all edges reduces the inradius by exactly the stroke.
        if not 0 < item["stroke_mm"] < radius / 2:
            raise ValueError(f"空心三角粗细必须大于 0 且小于内切圆半径 {radius / 2:.2f} mm。")
        inner = 1 - 2 * item["stroke_mm"] / radius
    return edge / 2000, radius / 1000, inner


def reference_seams(cloth, world, along, direction):
    """Index the lower bank of each reference seam, independent of sewing ID."""
    pairs = defaultdict(dict)
    panels = {}
    for group in cloth.vertex_groups:
        match = SEAM.fullmatch(group.name)
        if match:
            pairs[match[1]][match[2]] = group.index
        elif group.name.startswith("PANEL_"):
            panels[group.name[6:]] = group.index
    members = defaultdict(set)
    for vertex in cloth.data.vertices:
        for assignment in vertex.groups:
            if assignment.weight > 0.001:
                members[assignment.group].add(vertex.index)
    pieces = {name: members[index] for name, index in panels.items()}
    top = [world[i][along] for i in pieces.get("TOP", ())]
    mid = (min(top) + max(top)) / 2 if top else None
    paths = defaultdict(list)
    for pair in pairs.values():
        if len(pair) != 2 or not all(pieces.get(name) for name in pair):
            continue
        end = next((name for name in pair if END.fullmatch(name)), None)
        if end and mid is not None:
            # The cap joins CENTER across the front/rear and STRIP at its
            # corners. Exclude lower joins between two stacked end pieces.
            other = next(name for name in pair if name != end)
            if other != "CENTER" and not other.startswith("STRIP"):
                continue
            position = sum(world[i][along] for i in pieces[end]) / len(pieces[end])
            key = "top" if (position - mid) * direction < 0 else "rear"
            paths[key].append((end, members[pair[end]]))
        else:
            # Only the side-to-side join, never the higher roof-to-side seam.
            for prefix, name in (("UPPER", "PANEL_LEFT"), ("LOWER", "PANEL_RIGHT")):
                if all(owner.startswith(prefix) for owner in pair):
                    lower = min(pair, key=lambda owner: min(world[i].z for i in pieces[owner]))
                    paths[name].append((lower, members[pair[lower]]))
    return pieces, paths


def join_end_seams(cloth, world, pieces):
    """Match the post-Cloth Weld across stacked caps on the sampled copy only."""
    group = cloth.vertex_groups.get(cloth.get("cloth_post_seam_weld_group", "CC_SEAM_WELD"))
    if group is None:
        return
    weld = next((m for m in cloth.modifiers if m.type == "WELD" and m.show_viewport
                 and m.vertex_group == group.name and not m.invert_vertex_group), None)
    if weld is None or weld.merge_threshold <= 0:
        return

    # Sampling the base topology leaves hairline gaps where the displayed
    # mesh has one vertex. Only join actual sewing springs within the same
    # end. Leave the roof reference, opposite end and unsewn folds alone.
    ends = {}
    for name, ids in pieces.items():
        match = END.fullmatch(name)
        if match:
            ends.update(dict.fromkeys(ids, match[1]))
    mesh = cloth.data
    local = cloth.matrix_world.to_3x3().inverted_safe() @ marks.mark_vehicle_frame(cloth).to_3x3()
    for edge in mesh.edges:
        if not edge.is_loose:
            continue
        a, b = edge.vertices
        if a not in ends or ends[a] != ends.get(b):
            continue
        if not all(any(g.group == group.index and g.weight > 0.001
                       for g in mesh.vertices[i].groups) for i in (a, b)):
            continue
        if (local @ (world[a] - world[b])).length <= weld.merge_threshold:
            world[a] = world[b] = (world[a] + world[b]) * 0.5


def seam_height(mesh, world, paths, horizontal, position, label):
    """Intersect the vertical through the apex with actual seam edges."""
    heights = []
    for edge in mesh.edges:
        a, b = edge.vertices
        if edge.is_loose or not any(a in path and b in path for _, path in paths):
            continue
        p, q = world[a], world[b]
        span = q[horizontal] - p[horizontal]
        if abs(span) < 1e-8:
            continue
        fraction = (position - p[horizontal]) / span
        if 0 <= fraction <= 1:
            heights.append(p.z + fraction * (q.z - p.z))
    if not heights:
        raise PlacementError(f"{label}顶点上方没有对应拼缝，请调整水平偏移。")
    return max(heights)


def check_coverage(mesh, values, faces, name, item):
    """Reject clipped tips, even when the panel's bounding box fits."""
    missing = {(0.0, 1.0): "顶点", (-1.0, -0.5): "底角", (1.0, -0.5): "底角"}
    if "stroke_mm" not in item:
        missing[(0.0, 0.0)] = "中心"
    for tri in mesh.loop_triangles:
        if tri.polygon_index not in faces:
            continue
        points = [values[2*i:2*i+2] for i in tri.loops]
        missing = {p: label for p, label in missing.items() if not intersect_point_tri_2d(p, *points)}
        if not missing:
            return
    depth = item["seam_drop_mm"] + item["edge_mm"] * sqrt(3) / 2
    raise PlacementError(
        f"{name}的{'、'.join(dict.fromkeys(missing.values()))}未落在布料上"
        f"（顶点距缝线 {item['seam_drop_mm']:g} mm，底边距缝线 {depth:.1f} mm）。"
        "请检查落罩状态或调整位置。"
    )


def triangle_mark(mesh, world, references, along, direction, key, item):
    pieces, paths = references
    values = [marks.MARK_OUTSIDE] * (2 * len(mesh.loops))
    half, radius, inner = triangle_size(item)
    if item["seam_drop_mm"] < 0:
        raise ValueError("顶点距缝线不能为负数。")
    side = key == "side"
    horizontal = along if side else 1 - along
    names = marks._panel_names(item) if side else (key,)
    for name in names:
        label = LABELS[key] + (f"（{name}）" if side else "")
        if not paths[name]:
            seam = "上下侧片拼缝" if side else "顶片与端片的横缝"
            raise ValueError(f"{label}找不到{seam}，请检查版型或关闭此标记。")
        # Use the full width of the receiving piece, not the length of the seam.
        piece = set().union(*(pieces[owner] for owner, _ in paths[name]))
        coords = [world[i][horizontal] for i in piece]
        sign = direction
        if not side:
            # Viewer faces the corresponding end of the vehicle.
            sign *= (1 if along == 1 else -1) * (1 if key == "top" else -1)
        x = (min(coords) + max(coords)) / 2 + sign * item["offset_mm"] / 1000
        seam_z = seam_height(mesh, world, paths[name], horizontal, x, label)
        tip = seam_z - item["seam_drop_mm"] / 1000
        if not side:
            # Short end caps can have another piece just below the base.
            # Continue on that stack only, without projecting onto the other end.
            prefix = END.fullmatch(paths[name][0][0])[1]
            piece = set().union(*(ids for owner, ids in pieces.items() if owner.startswith(prefix)))
        faces = set()
        for face in mesh.polygons:
            if not all(v in piece for v in face.vertices):
                continue
            for loop, vertex in zip(face.loop_indices, face.vertices):
                point = world[vertex]
                values[2 * loop] = (point[horizontal] - x) / half
                values[2 * loop + 1] = 1 + (point.z - tip) / radius
            if marks.mark_touches(values, face.loop_indices):
                faces.add(face.index)
        check_coverage(mesh, values, faces, label, item)
    return values, inner


def project_marks(cloth, config):
    axis, along = marks._front_axis(config)
    enabled = [key for key in DEFAULTS if config[key]["enabled"]]
    if not enabled:
        return {}
    world = marks.mark_evaluated_vertices(cloth)
    direction = 1 if axis.startswith("-") else -1
    references = reference_seams(cloth, world, along, direction)
    if "top" in enabled or "rear" in enabled:
        join_end_seams(cloth, world, references[0])
    return {
        key: triangle_mark(cloth.data, world, references, along, direction, key, config[key])
        for key in enabled
    }


def apply_triangle_marks(cloth, config=None):
    config = config or initial_config(cloth)
    # Validate the whole set before writing. An early sewing frame can have
    # large gaps between pieces even though the baked cover is continuous.
    scene = bpy.context.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    sampled = frame
    try:
        results = project_marks(cloth, config)
    except PlacementError:
        cache = next((m.point_cache for m in cloth.modifiers if m.type == "CLOTH"), None)
        if not cache or not cache.is_baked or frame == cache.frame_end:
            raise
        sampled = cache.frame_end
        try:
            scene.frame_set(sampled)
            results = project_marks(cloth, config)
        finally:
            scene.frame_set(frame, subframe=subframe)
    # A manual triangle pass replaces drawing triangles, leaving the imported
    # semicircles, seams and other tools' settings intact.
    for kind, shape in marks._mark_shapes(cloth).items():
        if kind.startswith("deco_") and shape == marks.MARK_SHAPE_TRIANGLE:
            marks.mark_remove(cloth, kind)
    if cloth.get("cc_pattern_marks"):
        records = json.loads(cloth["cc_pattern_marks"])
        cloth["cc_pattern_marks"] = json.dumps([r for r in records if r["shape"] != "triangle"])
    for key in DEFAULTS:
        kind = "triangle_" + key
        if key in results:
            values, inner = results[key]
            marks.mark_write(cloth, kind, values, config[key]["color_rgba"],
                             marks.MARK_SHAPE_TRIANGLE, inner_scale=inner)
        else:
            marks.mark_remove(cloth, kind)
    marks.mark_rebuild(cloth)
    cloth[CONFIG_PROPERTY] = json.dumps(config)
    return sampled


def targets(context):
    if context.mode != "OBJECT":
        raise RuntimeError("请切换到物体模式并选中车衣。")
    return marks.target_cloths(context, tool="三角标记")


class CC_OT_triangle_marks(bpy.types.Operator):
    """从前后端片和侧片上方的拼缝向下定位等边三角的最上顶点"""

    bl_idname = "cc.triangle_marks"
    bl_label = "三角标记"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    front_axis: bpy.props.EnumProperty(name="车头方向", items=marks.ENUM_ITEMS["front_axis"])

    def invoke(self, context, event):
        try:
            config = initial_config(targets(context)[0])
        except RuntimeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.front_axis = config["front_axis"]
        for key, fields in DEFAULTS.items():
            for field in fields:
                setattr(self, key + "_" + field, config[key][field])
        return context.window_manager.invoke_props_dialog(self, width=540)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "front_axis")
        layout.label(text="从拼缝向下量到最上顶点。水平偏移为 0 时，顶点位于裁片正中。")
        for key, title in LABELS.items():
            box = layout.box()
            box.prop(self, key + "_enabled", text=title)
            column = box.column()
            column.active = getattr(self, key + "_enabled")
            if key == "side":
                column.prop(self, "side_sides")
            row = column.row(align=True)
            row.prop(self, key + "_offset_mm")
            row.prop(self, key + "_seam_drop_mm")
            row = column.row(align=True)
            row.prop(self, key + "_edge_mm")
            if key != "side":
                row.prop(self, key + "_stroke_mm")
            column.prop(self, key + "_color_rgba")

    def execute(self, context):
        try:
            cloths = targets(context)
        except RuntimeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        config = {"front_axis": self.front_axis}
        for key, fields in DEFAULTS.items():
            item = {field: getattr(self, key + "_" + field) for field in fields}
            item["color_rgba"] = list(item["color_rgba"])
            config[key] = item
        done = 0
        for cloth in cloths:
            try:
                sampled = apply_triangle_marks(cloth, config)
                if sampled != context.scene.frame_current:
                    self.report({"INFO"}, f"{cloth.name} 已按烘焙末帧 {sampled} 定位，已恢复原帧。")
                done += 1
            except (RuntimeError, ValueError) as error:
                self.report({"WARNING"}, f"{cloth.name}：{error}")
        if not done:
            return {"CANCELLED"}
        marks.mark_remember_config(self, CONFIG_PROPERTY, config)
        marks.mark_show_solid_texture(context)
        self.report({"INFO"}, f"已更新 {done} 件车衣的三角标记")
        return {"FINISHED"}


def register_fields():
    props = bpy.props
    for key, defaults in DEFAULTS.items():
        fields = {
            "enabled": props.BoolProperty(name="启用", default=defaults["enabled"]),
            "offset_mm": props.FloatProperty(
                name="水平偏移 (mm)", default=defaults["offset_mm"],
                description="相对所在裁片的水平中点。侧片向车尾为正，前后端片正对该端向右为正"),
            "seam_drop_mm": props.FloatProperty(
                name="顶点距缝线 (mm)", min=0, default=defaults["seam_drop_mm"],
                description="从顶点正上方的拼缝垂直向下量至三角形最上顶点"),
            "edge_mm": props.FloatProperty(name="外边长 (mm)", min=1, default=defaults["edge_mm"]),
            "color_rgba": props.FloatVectorProperty(
                name="颜色", subtype="COLOR", size=4, min=0, max=1, default=defaults["color_rgba"]),
        }
        if key != "side":
            fields["stroke_mm"] = props.FloatProperty(
                name="粗细 (mm)", min=0.1, default=defaults["stroke_mm"],
                description="从外边垂直向内量取，须小于外边长的 1/(2√3)")
        else:
            fields["sides"] = props.EnumProperty(
                name="版片", items=marks.ENUM_ITEMS["sides"], default=defaults["sides"])
        for field, prop in fields.items():
            CC_OT_triangle_marks.__annotations__[key + "_" + field] = prop


def launch_triangle_dialog():
    previous = getattr(bpy.types, CC_OT_triangle_marks.__name__, None)
    if previous is not None:
        bpy.utils.unregister_class(previous)
    register_fields()
    bpy.utils.register_class(CC_OT_triangle_marks)
    if bpy.app.background:
        for cloth in targets(bpy.context):
            apply_triangle_marks(cloth)
        return
    return bpy.ops.cc.triangle_marks("INVOKE_DEFAULT")


if __name__ == "__main__":
    launch_triangle_dialog()
