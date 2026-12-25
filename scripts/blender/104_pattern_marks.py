"""Read Illustrator Deco and Dimension(s) artwork in the flat sewing pattern."""

import json
import re
import runpy
import xml.etree.ElementTree as ET
from collections import defaultdict
from math import cos, radians, sin
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.io_utils import ImportHelper

NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
RECORD = "cc_pattern_marks"
WHITE = (1.0, 1.0, 1.0, 1.0)
RED = (1.0, 0.015, 0.035, 1.0)


def transform(value):
    matrix = np.eye(3)
    while value.strip(" ,\n\t"):
        match = re.match(r"[\s,]*(\w+)\s*\(([^()]*)\)", value)
        if not match:
            raise ValueError("无法识别图层变换")
        op = match[1]
        args = [float(x) for x in re.findall(NUMBER, match[2])]
        if op == "matrix":
            a, b, c, d, x, y = args
        elif op == "translate":
            a, b, c, d, x, y = 1, 0, 0, 1, args[0], (args + [0])[1]
        elif op == "scale":
            a, b, c, d, x, y = args[0], 0, 0, args[-1], 0, 0
        elif op == "rotate":
            angle = radians(args[0])
            a, b, c, d = cos(angle), sin(angle), -sin(angle), cos(angle)
            u, v = (args + [0, 0])[1:3]
            x, y = u - a * u - c * v, v - b * u - d * v
        else:
            raise ValueError("不支持的图层变换 " + op)
        matrix = matrix @ [[a, c, x], [b, d, y], [0, 0, 1]]
        value = value[match.end() :]
    return matrix


def layer_name(el):
    if el.tag.rsplit("}", 1)[-1] == "g":
        for key in ("id", "data-name", "name", "{http://www.inkscape.org/namespaces/inkscape}label"):
            match = re.fullmatch(r"(deco|dimensions?)(?:[-_ ]+\d+)?", el.get(key, "").strip(), re.IGNORECASE)
            if match:
                return "deco" if match[1].lower() == "deco" else "dimensions"


def artwork(root, sewing):
    """Return millimetre polylines and numeric labels. Exclude all panel geometry."""
    defs = next((g for g in root if g.get("id") == "cc-mark-layers"), None)
    if defs is None and not any(layer_name(el) for el in root.iter()):
        return [], [], 1.0
    units = float(defs.get("data-mm-per-unit", 1)) if defs is not None else 1.0
    start = defs if defs is not None else root
    initial = np.diag([units, units, 1.0]) @ transform(start.get("data-to-panel", ""))
    paths, labels = [], []

    def visit(el, layer, matrix, width):
        tag = el.tag.rsplit("}", 1)[-1]
        if el.get("display") == "none" or el.get("visibility") == "hidden" or el.get("opacity") == "0":
            return
        layer = layer_name(el) or layer
        if tag not in {"svg", "defs", "g"} and not layer:
            return
        if el.get("transform"):
            matrix = matrix @ transform(el.get("transform"))
        width = el.get("stroke-width", width)
        if tag in {"svg", "defs", "g"}:
            for child in el:
                visit(child, layer, matrix, width)
            return
        linear, offset = matrix[:2, :2], matrix[:2, 2]
        if tag == "text":
            label = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(mm|cm)?\s*", "".join(el.itertext()), re.IGNORECASE)
            if label and layer == "dimensions":
                n = float(label[1]) * (1 if (label[2] or "").lower() == "mm" else 10)
                pos = [float(el.get(key, "0").split()[0]) for key in ("x", "y")]
                labels.append((linear @ pos + offset, n))
            return
        if tag in {"polygon", "polyline"}:
            points = np.array(re.findall(NUMBER, el.get("points", "")), float).reshape(-1, 2)
        elif tag == "path":
            data = el.get("d", "")
            if re.search(r"[a-df-z]", re.sub("[mlhvcz]", "", data, flags=re.IGNORECASE), re.IGNORECASE):
                print("[CC DECO] 跳过未展开的图形，请转换为贝塞尔曲线。")
                return
            points = np.asarray(sewing["_flatten_path"](data))
        elif tag == "line":
            points = np.asarray(sewing["_element_polyline"](el))
        else:
            return
        if len(points) >= 2:
            stroke = re.match(NUMBER, width or "")
            size = float(stroke[0]) * abs(np.linalg.det(linear)) ** 0.5 if stroke else 0
            paths.append((layer, points @ linear.T + offset, size))

    visit(start, None, initial, None)
    return paths, labels, units


def triangle(points):
    # Illustrator paths may contain an explicit closing line or multiple
    # identical outlines. Recover the three true corners independently of winding.
    if len(points) > 3 and np.linalg.norm(points[-1] - points[0]) < 0.2:
        points = points[:-1]
    if len(points) != 3:
        return
    edges = np.roll(points, 1, axis=0) - points
    lengths = np.linalg.norm(edges, axis=1)
    if lengths.min() < 1 or lengths.min() < 0.97 * lengths.max():
        return
    tip = (np.min(abs(edges), axis=1).argmin() + 1) % 3
    a, b, c = np.roll(points, -tip, axis=0)
    center = points.mean(axis=0)
    return {
        "shape": "triangle",
        "center": center,
        "basis": np.array([(c - b) / 2, a - center]),
        "size": float(lengths.mean()),
        "inner": 0.0,
    }


def semicircle(points, stroke):
    if len(points) < 7:
        return
    # The diameter is the longest chord. Test both the curve and the optional
    # closing baseline so dimension arrows, text outlines and leaders stay out.
    a = points[np.linalg.norm(points - points[0], axis=1).argmax()]
    b = points[np.linalg.norm(points - a, axis=1).argmax()]
    center, u = (a + b) / 2, (a - b) / 2
    radius = np.linalg.norm(u)
    if radius < 1:
        return
    v = np.array([-u[1], u[0]])
    heights = (points - center) @ v / radius**2
    if heights.mean() < 0:
        v, heights = -v, -heights
    radial = np.linalg.norm(points - center, axis=1) / radius
    if (
        heights.min() < -0.025
        or heights.max() < 0.97
        or np.count_nonzero(heights > 0.05) < 5
        or np.any((abs(radial - 1) > 0.03) & (abs(heights) > 0.025))
    ):
        return
    stroke = min(stroke or radius * 0.1, radius)
    outer = radius + stroke / 2
    return {
        "shape": "semicircle",
        "center": center,
        "basis": np.array([u, v]) * outer / radius,
        "size": float(radius * 2),
        "inner": float((radius - stroke / 2) / outer),
    }


def shapes(paths):
    triangles, arcs = [], []
    for layer, points, width in paths:
        # Split a compound Deco outline without treating nested contours as fills.
        if layer == "deco":
            for i in range(0, len(points), 4):
                t = triangle(points[i : i + 4])
                if t is not None and (len(points) <= 4 or len(points) % 4 == 0):
                    triangles.append(t)
        arc = semicircle(points, width)
        if arc and not any(np.linalg.norm(arc["center"] - a["center"]) < 0.5 for a in arcs):
            arcs.append(arc)
    result = []
    for item in sorted(triangles, key=lambda t: -t["size"]):
        outer = next((t for t in result if np.linalg.norm(t["center"] - item["center"]) < 1), None)
        if outer is None:
            result.append(item)
        elif item["size"] < outer["size"] - 0.5:
            outer["inner"] = item["size"] / outer["size"]
    return result + arcs


def dimensions(paths, labels):
    """Match numeric labels to pairs of extension lines on the same axis."""
    lines = [p for layer, p, _ in paths if layer == "dimensions" and len(p) == 2]
    for pos, mm in labels:
        candidates = []
        for axis in (0, 1):
            perp = 1 - axis
            near = [
                p
                for p in lines
                if abs(p[0, axis] - p[1, axis]) < 2
                and abs(p[:, perp].mean() - pos[perp]) < 250
                and abs(abs(p[:, axis].mean() - pos[axis]) - mm / 2) < 6
            ]
            for lo in near:
                for hi in near:
                    left, right = lo[:, axis].mean(), hi[:, axis].mean()
                    if abs(right - left - mm) < 1.5:
                        cost = abs((left + right) / 2 - pos[axis]) + abs(
                            lo[:, perp].mean() - hi[:, perp].mean()
                        )
                        candidates.append((cost, axis, left, right))
        if candidates:
            _, axis, left, right = min(candidates)
            yield axis, left, right, mm, pos[1 - axis]


def bounds(points):
    return np.array([points.min(axis=0), points.max(axis=0)])


def contains(poly, point):
    x, y = point
    a, b = poly, np.roll(poly, 1, axis=0)
    crosses = (a[:, 1] > y) != (b[:, 1] > y)
    a, b = a[crosses], b[crosses]
    return np.count_nonzero(x < a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])) % 2


def sample(item):
    # Probe inside the arc rather than on its diameter, which can be a seam.
    if item["shape"] == "semicircle":
        return item["center"] + 0.5 * item["basis"][1]
    return item["center"]


def measure(item, box, dims):
    """Snap sub-mm export drift only. A dimension through a triangle may
    refer to its centroid or another feature, not necessarily its apex."""
    u, v = item["basis"]
    offsets = np.array([v, u - 0.5 * v, -u - 0.5 * v]) if item["shape"] == "triangle" else np.zeros((1, 2))
    c = item["center"]
    item["dimensions_mm"] = []
    for axis, left, right, mm, at in dims:
        if abs(c[1 - axis] - at) > 320:
            continue
        ends = c[axis] + offsets[:, axis]
        if abs(ends.min() - left) < 1 and abs(ends.max() - right) < 1:
            item["dimensions_mm"].append(mm)
            continue
        for edge, ref, value in ((0, left, right), (1, right, left)):
            if abs(ref - box[edge, axis]) > 1.5:
                continue
            if ends.min() - 1.5 <= value <= ends.max() + 1.5:
                item["dimensions_mm"].append(mm)
                closest = ends[np.argmin(abs(ends - value))]
                exact = box[edge, axis] + (mm if edge == 0 else -mm)
                if abs(exact - closest) < 1:
                    c[axis] += exact - closest
                break


def opposite(name, panels):
    for src, dst in (("UPPER", "LOWER"), ("LOWER", "UPPER"), ("LEFT", "RIGHT"), ("RIGHT", "LEFT")):
        if name.startswith("PANEL_" + src) and ("END" not in name):
            twin = name.replace(src, dst, 1)
            if twin in panels:
                return twin


def plan(root, panel_paths, sewing):
    paths, labels, units = artwork(root, sewing)
    items = shapes(paths)
    if not items:
        return [], {}, units
    panels = {name: np.array(points) * units for name, points in panel_paths.items()}
    boxes = {name: bounds(points) for name, points in panels.items()}
    dims = list(dimensions(paths, labels))
    originals = []
    for item in items:
        owners = [name for name, poly in panels.items() if contains(poly, sample(item))]
        if len(owners) != 1:
            print("[CC DECO] 跳过无法确定所属裁片的图形", item["center"])
            continue
        owner = owners[0]
        item.update(panel=owner, mirrored=False)
        measure(item, boxes[owner], dims)
        originals.append(item)
    result = originals.copy()
    reflected, matches = {}, []
    for i, item in enumerate(originals):
        twin = opposite(item["panel"], panels)
        if twin is None:
            continue
        # Reflect about each piece's own centre line, preserving physical size
        # and the longitudinal offset even if the artboard has a packing gap.
        old, new = boxes[item["panel"]], boxes[twin]
        center = new.mean(axis=0) + (item["center"] - old.mean(axis=0)) * [1, -1]
        # A partially populated opposite piece may already have one or more
        # custom positions. Match them once, nearest first, before filling gaps.
        for j, other in enumerate(originals[:i]):
            if other["panel"] == twin and other["shape"] == item["shape"]:
                matches.append((np.linalg.norm(other["center"] - center), i, j))
        reflected[i] = dict(item, panel=twin, mirrored=True, center=center, basis=item["basis"] * [1, -1])
    paired = set()
    for _, i, j in sorted(matches):
        if i not in paired and j not in paired:
            paired.update((i, j))
    for i, copy in reflected.items():
        if i not in paired and contains(panels[copy["panel"]], sample(copy)):
            result.append(copy)
    return result, boxes, units


def flat_coordinates(mesh, units):
    data = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    key = mesh.shape_keys and mesh.shape_keys.key_blocks.get("Flat pattern (1:1)")
    if key:
        key.data.foreach_get("co", data.ravel())
        return data[:, [1, 0]].astype(float) * -1000
    attr = mesh.attributes.get("cc_pattern_xy")
    if attr:
        attr.data.foreach_get("vector", data.ravel())
        return data[:, :2].astype(float) * units
    raise ValueError("这件车衣没有保存平面版型坐标，请用新版一键生成车衣。")


def prepare(cloth, layout):
    items, boxes, units = layout
    mesh = cloth.data
    flat = flat_coordinates(mesh, units)
    # Existing covers may use an earlier artboard arrangement. Register
    # individual panels by their bounds, never by the whole document centre.
    groups = {}
    for name in {t["panel"] for t in items}:
        group = cloth.vertex_groups.get(name)
        if not group:
            raise ValueError(f"{cloth.name} 缺少裁片 {name}，请核对版型。")
        groups[group.index] = name
    members = defaultdict(list)
    for vertex in mesh.vertices:
        for group in vertex.groups:
            if group.group in groups:
                members[groups[group.group]].append(vertex.index)
    loop_vertices = np.empty(len(mesh.loops), dtype=np.int32)
    starts = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_vertices)
    mesh.polygons.foreach_get("loop_start", starts)
    lengths = np.diff(np.append(starts, len(mesh.loops)))
    layers, records = {}, []
    for name in sorted(set(groups.values())):
        indices = members[name]
        if not indices:
            raise ValueError(f"裁片 {name} 为空")
        actual = bounds(flat[indices])
        if np.max(abs(np.diff(actual, axis=0) - np.diff(boxes[name], axis=0))) > 10:
            raise ValueError(f"{cloth.name} 的 {name} 尺寸与图纸不符，请选择同版型的缝纫 SVG。")
        delta = actual.mean(axis=0) - boxes[name].mean(axis=0)
        mask = np.zeros(len(mesh.vertices), bool)
        mask[indices] = True
        faces = np.logical_and.reduceat(mask[loop_vertices], starts)
        if not faces.any():
            raise ValueError(f"裁片 {name} 没有可贴图的面。")
        loops = np.flatnonzero(np.repeat(faces, lengths))
        xy = flat[loop_vertices[loops]] - delta
        offsets = np.cumsum(lengths[faces]) - lengths[faces]
        for item in items:
            if item["panel"] != name:
                continue
            uv = (xy - item["center"]) @ np.linalg.inv(item["basis"])
            low, high = np.minimum.reduceat(uv, offsets, axis=0), np.maximum.reduceat(uv, offsets, axis=0)
            bottom = 0 if item["shape"] == "semicircle" else -0.5
            hit = np.all((low <= 1) & (high >= [-1, bottom]), axis=1)
            if not hit.any():
                raise ValueError(f"图纸标记超出 {name}")
            take = np.repeat(hit, lengths[faces])
            where = loops[take]
            key = (item["shape"], round(item["inner"], 4))
            # Reuse a UV channel for disjoint marks. Never interpolate between
            # unrelated centres if two marks share a coarse cloth triangle.
            index = 0
            while (*key, index) in layers and np.any(layers[(*key, index)][where, 0] != 1000):
                index += 1
            slot = (*key, index)
            if slot not in layers:
                layers[slot] = np.full((len(mesh.loops), 2), 1000, dtype=np.float32)
            layers[slot][where] = uv[take]
            records.append(
                {
                    "panel": name,
                    "mirrored": item["mirrored"],
                    "shape": item["shape"],
                    "size_mm": round(item["size"], 2),
                    "inner": key[1],
                    "center_mm": item["center"].round(3).tolist(),
                    "dimensions_mm": item["dimensions_mm"],
                }
            )
    return layers, records


def write(cloth, prepared, marks, *, rebuild=True):
    layers, records = prepared
    existing = list(cloth.get("cc_mark_colors", {}).keys())
    triangles = any(k[0] == "triangle" for k in layers)
    for kind in existing:
        if kind.startswith("deco_") or (triangles and kind.startswith("triangle_")):
            marks["mark_remove"](cloth, kind)
    for number, ((shape, inner, _), values) in enumerate(layers.items()):
        color = RED if shape == "semicircle" else WHITE
        marks["mark_write"](cloth, f"deco_{number:02d}", values.ravel(), color, shape, inner_scale=inner)
    if rebuild:
        marks["mark_rebuild"](cloth)
    cloth[RECORD] = json.dumps(records)
    count = len(records)
    print(f"[CC DECO] {cloth.name} · {count} 个图纸标记，含 {sum(r['mirrored'] for r in records)} 个镜像")
    return count


def apply_file(cloths, filepath):
    def load(filename):
        path = Path(__file__).with_name(filename)
        if path.is_file():
            return runpy.run_path(str(path))
        from project_config import load_blender_script

        return vars(load_blender_script(filename))

    sewing = load("002_sew_from_svg.py")
    marks = load("101_reflective_strips.py")
    root = ET.parse(filepath).getroot()
    panels = sewing["_semantic_svg"](filepath, root=root)[0]
    layout = plan(root, panels, sewing)
    if not layout[0]:
        raise ValueError("未找到可定位的图纸标记，请从带 Deco 或 Dimensions 的成品画板重新导出缝纫 SVG。")
    jobs = [(cloth, prepare(cloth, layout)) for cloth in cloths]
    total = sum(write(cloth, job, marks) for cloth, job in jobs)
    marks["mark_show_solid_texture"](bpy.context)
    return total


class CC_OT_pattern_marks(bpy.types.Operator, ImportHelper):
    """读取同版型的缝纫 SVG，将图层标记贴到已选车衣，不改变落罩帧"""

    bl_idname = "cc.pattern_marks"
    bl_label = "读取图纸标记"
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012 - Blender RNA expects a set
    filename_ext = ".svg"
    filter_glob: bpy.props.StringProperty(default="*.svg", options={"HIDDEN"})

    def execute(self, context):
        cloths = [o for o in context.selected_objects if o.type == "MESH" and o.get("semantic_sewing_svg")]
        if not cloths or context.mode != "OBJECT":
            self.report({"ERROR"}, "请在物体模式选中车衣。")
            return {"CANCELLED"}
        try:
            total = apply_file(cloths, self.filepath)
        except (OSError, RuntimeError, ValueError, ET.ParseError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{len(cloths)} 件车衣 · 已贴 {total} 个图纸标记")
        return {"FINISHED"}


if __name__ == "__main__":
    previous = getattr(bpy.types, CC_OT_pattern_marks.__name__, None)
    if previous:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_pattern_marks)
    bpy.ops.cc.pattern_marks("INVOKE_DEFAULT")
