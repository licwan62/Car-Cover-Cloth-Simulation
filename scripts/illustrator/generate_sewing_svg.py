"""Convert horizontal TOP/LEFT/RIGHT panel patterns to a semantic sewing SVG.

Run with an input path and optional -o output.svg; without arguments opens a
file picker. AI input requires Windows and installed Adobe Illustrator;
SVG input only needs Python's standard library. Original inputs are
never overwritten. Geometry is split, not fitted to a different car template.
"""

import argparse
from copy import deepcopy
from math import cos, isfinite, radians, sin
import os
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import webbrowser
import xml.etree.ElementTree as ET


SVG = "http://www.w3.org/2000/svg"
TOKEN = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
EPS = 1e-6
OUTLINES = {"path", "rect", "polygon"}
# Illustrator exports can retain a few hundredths of a unit of rounding drift
# at a path's closing point.  Keep geometric comparisons strict elsewhere, but
# allow that export precision when recognizing TOP end hems.
BOUNDARY_EPS = 0.05
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SVG_DIR = PROJECT_ROOT / "SVG"
PATTERN_DIR = SVG_DIR / "原始版型"
AI_DIR = PROJECT_ROOT / "AI"
OUTPUT_DIR = SVG_DIR / "缝纫版型"


def near(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) < EPS


def parse_path(data, *, allow_closed_subpaths=False, open_stroke=False):
    """Return closed contour segments (start, end, cubic-controls-or-None)."""
    if TOKEN.sub("", data).replace(",", "").strip():
        raise ValueError("Invalid SVG path data")
    tokens = TOKEN.findall(data)
    index = 0
    command = None
    cursor = (0.0, 0.0)
    start = None
    control = None
    previous = None
    segments = []
    closed = False

    def number():
        nonlocal index
        if index >= len(tokens) or tokens[index].isalpha():
            raise ValueError("Missing SVG path coordinate")
        value = float(tokens[index])
        if not isfinite(value):
            raise ValueError("Non-finite SVG path coordinate")
        index += 1
        return value

    def point(relative):
        x, y = number(), number()
        return (x + cursor[0], y + cursor[1]) if relative else (x, y)

    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
        if allow_closed_subpaths and closed and command in ("M", "m"):
            closed = False
            start = None
        if command is None or closed:
            raise ValueError("Expected one closed contour per PANEL")
        kind, relative = command.upper(), command.islower()
        if kind not in "MLHVCSQ TZ".replace(" ", ""):
            raise ValueError(f"Unsupported path command {command}; convert arcs to Bezier curves")
        if kind == "M":
            if start is not None:
                raise ValueError("Multiple contours in one PANEL are not supported")
            cursor = start = point(relative)
            command = "l" if relative else "L"
            previous = "M"
            continue
        if start is None:
            raise ValueError("PANEL path must start with M")
        controls = None
        if kind == "Z":
            end = start
            closed = True
            command = None
        elif kind == "L":
            end = point(relative)
        elif kind == "H":
            x = number()
            end = (x + cursor[0] if relative else x, cursor[1])
        elif kind == "V":
            y = number()
            end = (cursor[0], y + cursor[1] if relative else y)
        elif kind in {"C", "S"}:
            if kind == "C":
                first = point(relative)
            else:
                first = tuple(2 * a - b for a, b in zip(cursor, control)) if previous in {"C", "S"} else cursor
            second, end = point(relative), point(relative)
            controls = (first, second)
            control = second
        else:
            if kind == "Q":
                quadratic = point(relative)
            else:
                quadratic = tuple(2 * a - b for a, b in zip(cursor, control)) if previous in {"Q", "T"} else cursor
            end = point(relative)
            controls = (
                tuple(a + (b - a) * 2 / 3 for a, b in zip(cursor, quadratic)),
                tuple(a + (b - a) * 2 / 3 for a, b in zip(end, quadratic)),
            )
            control = quadratic
        if controls is not None or not near(cursor, end):
            segments.append((cursor, end, controls))
        cursor, previous = end, kind
    if open_stroke and segments:
        return segments
    if not closed and segments and max(abs(a - b) for a, b in zip(cursor, start)) <= 0.015:
        # Illustrator sometimes omits Z after returning to the start to export precision.
        if not near(cursor, start):
            segments.append((cursor, start, None))
        closed = True
    if not closed or len(segments) < 3:
        raise ValueError("Each PANEL must be a closed, non-degenerate contour")
    return segments


def contour(element, *, allow_closed_subpaths=False, _pose=(1, 0j)):
    transform = element.get("transform", "").strip()
    if transform:
        _pose = compose_pose(_pose, parse_transform(transform))
    kind = element.tag.rsplit("}", 1)[-1]
    if kind == "g":
        # Illustrator often preserves a named PANEL layer as a group that
        # contains its single outline path.  Treat that wrapper as the panel
        # geometry, while rejecting compound/multiple-outline panels because
        # the sewing partitioner needs one closed contour.
        children = [el for el in element if el.tag.rsplit("}", 1)[-1] not in {"title", "desc", "metadata"}]
        if len(children) != 1:
            raise ValueError("PANEL group must contain exactly one outline")
        return contour(children[0], allow_closed_subpaths=allow_closed_subpaths, _pose=_pose)
    if kind == "path":
        segments = parse_path(element.get("d", ""), allow_closed_subpaths=allow_closed_subpaths)
    elif kind == "polygon":
        points = element.get("points", "")
        if any(token.isalpha() for token in TOKEN.findall(points)):
            raise ValueError("Invalid polygon coordinates")
        segments = parse_path("M" + points + "Z")
    elif kind == "rect":
        if float(element.get("rx", 0)) or float(element.get("ry", 0)):
            raise ValueError("Convert rounded rectangles to paths first")
        x, y, w, h = (float(element.get(k, 0)) for k in ("x", "y", "width", "height"))
        if min(w, h) <= 0:
            raise ValueError("PANEL rectangle has invalid dimensions")
        segments = parse_path(f"M{x},{y}h{w}v{h}h{-w}Z")
    else:
        raise ValueError(f"Unsupported PANEL geometry: {kind}")
    rotation, offset = _pose
    if rotation == 1 and offset == 0:
        return segments

    def apply(point):
        value = rotation * complex(*point) + offset
        return value.real, value.imag

    return [(apply(a), apply(b), tuple(map(apply, c)) if c else None) for a, b, c in segments]


def compose_pose(outer, inner):
    # A rigid SVG transform maps a complex point z to rotation * z + offset.
    r, t = outer
    u, v = inner
    return r * u, r * v + t


def parse_transform(transform):
    pose = (1, 0j)
    remaining = transform.strip()
    error = ValueError(f"Apply SVG transforms before conversion: {transform}")
    while remaining:
        match = re.match(r"(translate|rotate|matrix)\s*\(([^()]*)\)", remaining)
        if not match:
            raise error
        try:
            values = [float(v) for v in re.split(r"\s*,\s*|\s+", match[2].strip())]
        except ValueError:
            raise error from None
        if not all(map(isfinite, values)):
            raise error
        if match[1] == "translate" and len(values) in (1, 2):
            step = (1, complex(*values))
        elif match[1] == "rotate" and len(values) in (1, 3):
            angle = values[0] % 360
            # Keep axis-aligned edges exact for Illustrator quarter turns.
            rotation = (1j ** int(angle // 90) if angle % 90 == 0
                        else complex(cos(radians(angle)), sin(radians(angle))))
            center = complex(*values[1:])
            step = (rotation, center - rotation * center)
        elif match[1] == "matrix" and len(values) == 6:
            a, b, c, d, x, y = values
            rotation = complex(a, b)
            if c != -b or d != a or abs(abs(rotation) - 1) > EPS:
                raise error
            step = (rotation, complex(x, y))
        else:
            raise error
        pose = compose_pose(pose, step)
        remaining = remaining[match.end():].lstrip()
        if remaining.startswith(","):
            remaining = remaining[1:].lstrip()
            if not remaining:
                raise error
    return pose


def drawing_contour_reader(root):
    parents = {child: parent for parent in root.iter() for child in parent}

    def read_contour(element, **options):
        pose = (1, 0j)
        parent = parents.get(element)
        while parent is not None:
            if parent.get("transform"):
                pose = compose_pose(parse_transform(parent.get("transform")), pose)
            parent = parents.get(parent)
        return contour(element, _pose=pose, **options)

    return read_contour


def assign_panel_ids_by_y(root, read_contour=None):
    """Assign LEFT/TOP/RIGHT to exactly three panel outlines by vertical order.

    This supports flat SVG exports where Illustrator has lost some or all of
    the semantic layer names but retained the usual horizontal layout: upper
    side panel, centre roof panel, lower side panel.  SVG Y increases
    downward.  An already named PANEL_* element counts as one outline (its
    children are not candidates).  If any existing name disagrees with its
    vertical position (e.g. Illustrator's duplicate "PANEL_RIGHT-2"), the
    names are untrustworthy: all PANEL_* names are dropped and the three
    outlines are recognized as if the input had no semantics.
    """
    if read_contour is None:
        read_contour = drawing_contour_reader(root)
    try:
        return _assign_panel_ids_by_y(root, read_contour, use_existing=True)
    except ValueError as error:
        if not any(element.get("id", "").startswith("PANEL_")
                   for element in root.iter()):
            raise
        print(f"  Ignoring existing PANEL names ({error}); "
              "assigning by vertical position", flush=True)
    for element in root.iter():
        if element.get("id", "").startswith("PANEL_"):
            del element.attrib["id"]
    return _assign_panel_ids_by_y(root, read_contour, use_existing=False)


def _assign_panel_ids_by_y(root, read_contour, use_existing):
    candidates = []

    # Semantic sewing SVGs can contain auxiliary artwork (labels, guides,
    # dimensions) alongside a dedicated PANEL layer.  Restrict geometric
    # discovery to that layer when it is present; outlined text commonly uses
    # compound paths and must not be mistaken for panel geometry.
    panel_layers = [
        element for element in root.iter()
        if element.tag.rsplit("}", 1)[-1] == "g" and element.get("id") == "PANEL"
    ]
    if len(panel_layers) > 1:
        raise ValueError("Expected at most one PANEL layer")
    search_root = panel_layers[0] if panel_layers else root

    def visit(element):
        kind = element.tag.rsplit("}", 1)[-1]
        named = use_existing and element.get("id", "").startswith("PANEL_")
        if named or kind in OUTLINES:
            segments = read_contour(element)
            points = [point for start, end, controls in segments
                      for point in (start, end, *(controls or ()))]
            low = min(point[1] for point in points)
            high = max(point[1] for point in points)
            box = min(p[0] for p in points), low, max(p[0] for p in points), high
            candidates.append(((low + high) / 2.0, element, box))
            return
        for child in element:
            visit(child)

    visit(search_root)
    # Some Illustrator files split the three production outlines across two
    # sibling layers. Only use lineS when its direct shapes fill the exact gap.
    if panel_layers and 0 < len(candidates) < 3:
        siblings = next((parent for parent in root.iter() if search_root in parent), ())
        line_layers = [el for el in siblings
                       if el.tag == f"{{{SVG}}}g" and el.get("id") == "lineS"]
        if len(line_layers) == 1:
            shapes = list(line_layers[0])
            if len(shapes) == 3 - len(candidates) and all(
                    el.tag.rsplit("}", 1)[-1] in OUTLINES for el in shapes):
                for shape in shapes:
                    visit(shape)
    if len(candidates) != 3:
        raise ValueError(
            f"三片式版型需要 3 个独立裁片轮廓，实际找到 {len(candidates)} 个。"
        )
    candidates.sort(key=lambda item: item[0])
    for center, element, (x, y, u, v) in candidates:
        for other_y, other, (l, t, r, b) in candidates:
            if other is not element and (abs(center - other_y) < EPS or
                                         (l <= x <= u <= r and t <= y <= v <= b)):
                raise ValueError("无法按纵向位置区分三块裁片：轮廓嵌套或中心等高。请检查是否缺片或包含片内标记。")
    names = ("PANEL_LEFT", "PANEL_TOP", "PANEL_RIGHT")
    for name, (_center_y, element, _) in zip(names, candidates):
        existing = element.get("id", "")
        if existing.startswith("PANEL_") and existing != name:
            raise ValueError(
                f"{existing} is positioned where {name} is expected"
            )
    for name, (_center_y, element, _) in zip(names, candidates):
        element.set("id", name)
    return {name: item[0] for name, item in zip(names, candidates)}


def path_data(segments, closed=False):
    def point(p):
        return f"{p[0]:.10g},{p[1]:.10g}"
    result = ["M" + point(segments[0][0])]
    for _start, end, controls in segments:
        result.append("L" + point(end) if controls is None else
                      "C" + " ".join(point(p) for p in (*controls, end)))
    return " ".join(result) + (" Z" if closed else "")


def left_to_right(segments):
    if segments[0][0][0] <= segments[-1][1][0]:
        return segments
    return [(end, start, tuple(reversed(controls)) if controls else None)
            for start, end, controls in reversed(segments)]


def split_panel(segments, top=False):
    """Recognize the straight hem edges in the supplied horizontal layout."""
    def straight_along(segment, axis):
        start, end, controls = segment
        points = (start, *(controls or ()), end)
        if any(abs(p[1 - axis] - start[1 - axis]) >= EPS for p in points):
            return False
        # Illustrator sometimes writes a straight edge as a smooth cubic.
        # Accept ordered handles only, so a folded-back curve cannot be a hem.
        direction = 1 if end[axis] >= start[axis] else -1
        return all((b[axis] - a[axis]) * direction >= -EPS
                   for a, b in zip(points, points[1:]))

    xs = [p[0] for a, b, c in segments for p in (a, b, *(c or ()))]
    low, high = min(xs), max(xs)
    width = high - low
    if width <= EPS:
        raise ValueError("PANEL has no longitudinal extent")
    if not top:
        candidates = [i for i, segment in enumerate(segments)
                      if abs(segment[0][0] - segment[1][0]) >= width * 0.9
                      and straight_along(segment, axis=0)]
        if len(candidates) == 1:
            i = candidates[0]
            return left_to_right(segments[i + 1:] + segments[:i]), [segments[i]]
        # Adjacent, consistently oriented straight segments form one hem even
        # when the path start lies in its middle.
        runs = []
        run = []
        pivot = next((i for i, edge in enumerate(segments) if not straight_along(edge, 0)), None)
        if pivot is None:
            raise ValueError("Side PANEL has no curved or transverse boundary")
        for offset in range(1, len(segments) + 1):
            i = (pivot + offset) % len(segments)
            a, b, _ = segments[i]
            horizontal = straight_along(segments[i], 0)
            if run and (not horizontal or (b[0] - a[0]) * (a[0] - segments[run[0]][0][0]) < 0):
                if abs(segments[run[-1]][1][0] - segments[run[0]][0][0]) >= width * 0.9:
                    runs.append(run)
                run = []
            if horizontal:
                run.append(i)
        if len(runs) != 1:
            raise ValueError("Side PANEL needs one unambiguous long horizontal HEM edge")
        hem = runs[0]
        seam = [segments[(hem[-1] + i + 1) % len(segments)] for i in range(len(segments) - len(hem))]
        return left_to_right(seam), [segments[i] for i in hem]
    end_indices = [i for i, segment in enumerate(segments)
                   if straight_along(segment, axis=1)
                   and (abs(segment[0][0] - low) < BOUNDARY_EPS
                        or abs(segment[0][0] - high) < BOUNDARY_EPS)]

    # Illustrator may split one straight TOP end into several consecutive
    # vertical path commands. Treat each cyclic run at one X extreme as a
    # single HEM chain instead of requiring exactly one SVG segment per end.
    end_set = set(end_indices)
    end_runs = []
    if end_set and len(end_set) < len(segments):
        start = next(i for i in range(len(segments)) if i not in end_set)
        current = []
        for offset in range(1, len(segments) + 1):
            index = (start + offset) % len(segments)
            if index in end_set:
                current.append(index)
            elif current:
                end_runs.append(current)
                current = []
        if current:
            end_runs.append(current)

    if (len(end_runs) != 2
            or abs(segments[end_runs[0][0]][0][0]
                   - segments[end_runs[1][0]][0][0]) < EPS):
        raise ValueError("TOP needs two vertical end HEM edges at opposite X extremes")

    first, second = end_runs

    def segments_between(run_a, run_b):
        indices = []
        index = (run_a[-1] + 1) % len(segments)
        while index != run_b[0]:
            indices.append(index)
            index = (index + 1) % len(segments)
        return [segments[index] for index in indices]

    chains = [segments_between(first, second), segments_between(second, first)]
    if not all(chains):
        raise ValueError("TOP seam contours are empty")
    # In Illustrator coordinates, the upper TOP edge pairs with PANEL_LEFT.
    chains.sort(key=lambda chain: sum(a[1] + b[1] for a, b, _ in chain) / (2 * len(chain)))
    hems = sorted(
        ([segments[index] for index in run] for run in end_runs),
        key=lambda chain: chain[0][0][0],
    )
    return [left_to_right(chain) for chain in chains], hems


def physical_size(root, scale=10.0):
    """Return SVG width/height, deriving 1:1 millimetres when absent.

    Illustrator SVG exports (responsive option) keep only the viewBox in
    points and drop the Large Canvas scaleFactor.  Mirror read_panel.jsx:
    millimetres = points * scaleFactor * 25.4 / 72.
    """
    if root.get("width") and root.get("height"):
        return {"width": root.get("width"), "height": root.get("height")}
    view_box = root.get("viewBox")
    if not view_box:
        return {}
    _x, _y, width, height = (float(value) for value in view_box.replace(",", " ").split())
    return {key: f"{value * scale * 25.4 / 72:.2f}".rstrip("0").rstrip(".") + "mm"
            for key, value in (("width", width), ("height", height))}


def svg_writer(root, scale, compact):
    attributes = {k: v for k, v in root.attrib.items() if k in {"viewBox", "version"}}
    output = ET.Element(f"{{{SVG}}}svg", {**physical_size(root, scale), **attributes})
    groups = {name: ET.SubElement(output, f"{{{SVG}}}g", id=name)
              for name in ("PANEL", "SEAM", "HEM")}
    line_style = {"fill": "none", "stroke-width": "3",
                  "stroke-linecap": "square", "stroke-linejoin": "round"}
    colors = {"PANEL": "#39b54a", "SEAM": "#c1272d", "HEM": "blue"}
    if compact:
        output.attrib.update(line_style)
        for name, group in groups.items():
            group.set("stroke", colors[name])

    def add(layer, name, segments, closed=False):
        attrs = {"id": name, "d": path_data(segments, closed)}
        if not compact:
            attrs.update(line_style, stroke=colors[layer])
        return ET.SubElement(groups[layer], f"{{{SVG}}}path", attrs)

    return output, add


def artwork_layer(el):
    if el.tag.rsplit("}", 1)[-1] == "g":
        for key in ("id", "data-name", "name", "{http://www.inkscape.org/namespaces/inkscape}label"):
            match = re.fullmatch(r"(deco|dimensions?)(?:[-_ ]+\d+)?", el.get(key, "").strip(), re.I)
            if match:
                return "Deco" if match[1].lower() == "deco" else "Dimensions"


def without_dimensions(root):
    """Exclude annotation groups before either recognition path indexes shapes."""

    if not any(artwork_layer(el) for el in root.iter() if el is not root):
        return root
    clean = deepcopy(root)
    for parent in clean.iter():
        for child in list(parent):
            if artwork_layer(child):
                parent.remove(child)
    return clean


def carry_artwork(source, output, scale):
    """Keep only marker vectors and measurements, outside the sewing geometry."""
    layers = {key: ET.Element(f"{{{SVG}}}g", id=key) for key in ("Deco", "Dimensions")}
    styles = {}
    for el in source.iter():
        if el.tag.rsplit("}", 1)[-1] == "style":
            styles.update(re.findall(r"\.([\w-]+)\s*\{([^{}]+)\}", el.text or ""))

    def visit(el, layer=None, transforms="", width=None):
        tag = el.tag.rsplit("}", 1)[-1]
        if tag not in {"svg", "g", "path", "polygon", "polyline", "line", "text"}:
            return
        css = ";".join([*(styles.get(k, "") for k in el.get("class", "").split()), el.get("style", "")])
        props = dict(re.findall(r"([\w-]+)\s*:\s*([^;]+)", css))
        if any(props.get(k, el.get(k, "")).strip() == v
               for k, v in (("display", "none"), ("visibility", "hidden"), ("opacity", "0"))):
            return
        layer = artwork_layer(el) or layer
        transforms = (transforms + " " + el.get("transform", "")).strip()
        width = props.get("stroke-width", el.get("stroke-width", width))
        if tag in {"svg", "g"}:
            for child in el:
                visit(child, layer, transforms, width)
        elif layer:
            attrs = {k: v for k, v in el.items() if k in {"d", "points", "x", "y", "x1", "y1", "x2", "y2"}}
            if tag == "path":
                try:
                    segments = parse_path(attrs.get("d", ""), allow_closed_subpaths=True, open_stroke=True)
                except ValueError:
                    if layer == "Deco":
                        print("跳过无法读取的 Deco 路径，请在 Illustrator 中展开为贝塞尔曲线。")
                    return
                if not segments:
                    return
                # Ignore converted type outlines and arrowheads. Keep straight
                # extension lines and the two Beziers of each half-circle.
                if layer == "Dimensions" and len(segments) != 1 and not (
                        len(segments) <= 6 and any(c for _, _, c in segments)):
                    return
                parts = []
                for segment in segments:
                    if not parts or not near(parts[-1][-1][1], segment[0]):
                        parts.append([])
                    parts[-1].append(segment)
                attrs["d"] = " ".join(map(path_data, parts))
            if tag == "polygon" and layer == "Dimensions":
                return
            if tag == "text" and not re.fullmatch(r"\s*[\d.]+\s*(?:cm|mm)?\s*", "".join(el.itertext()), re.I):
                return
            child = ET.SubElement(layers[layer], f"{{{SVG}}}{tag}", attrs)
            if tag == "text":
                child.text = "".join(el.itertext()).strip()
            if transforms:
                child.set("transform", transforms)
            if width:
                child.set("stroke-width", width.strip())

    visit(source)
    if not len(layers["Deco"]) and not any(re.match(r"\s*m.*[csqa]", p.get("d", ""), re.I | re.S)
                                            for p in layers["Dimensions"]):
        return
    # Match the panel export's viewport conversion, including Large Canvas.
    if __package__:
        from .reconstructed_layout import millimetre_pieces
    elif __name__ == "__main__":
        from reconstructed_layout import millimetre_pieces
    else:
        from scripts.illustrator.reconstructed_layout import millimetre_pieces
    units = ET.Element("svg", {**source.attrib, **physical_size(source, scale)})
    origin, unit = (0, 0), (1, 1)
    if units.get("viewBox"):
        origin, unit, _ = millimetre_pieces(units, {"a": [(origin, unit, None)]})["a"][0]
    sx, sy = (b-a for a, b in zip(origin, unit))
    defs = ET.SubElement(output, f"{{{SVG}}}defs", id="cc-mark-layers")
    if output.get("data-stitch-layout") == "reconstructed-mm":
        defs.set("data-to-panel", f"matrix({sx} 0 0 {sy} {origin[0]} {origin[1]})")
    else:
        defs.set("data-mm-per-unit", str(sx))
    defs.extend(layer for layer in layers.values() if len(layer))


def pattern_graph(root, front="right", scale=10.0, compact=False):
    if __package__:
        from .pattern_graph import Pattern
    elif __name__ == "__main__":
        from pattern_graph import Pattern
    else:
        from scripts.illustrator.pattern_graph import Pattern
    return Pattern(root, drawing_contour_reader, lambda: svg_writer(root, scale, compact), front)


def convert_tree(root, front="right", scale=10.0, *, compact=False, feedback=None,
                 ai_model=None, confirm_ai=None, confirm_trial=None, editor=None, manual=False):
    if front not in {"left", "right"}:
        raise ValueError("front must be left or right")
    clean = without_dimensions(root)
    output = _convert_panels(clean, front, scale, compact, feedback, ai_model, confirm_ai,
                             confirm_trial, editor, manual)
    if clean is not root:
        carry_artwork(root, output, scale)
    return output


def _convert_panels(root, front, scale, compact, feedback, ai_model, confirm_ai,
                    confirm_trial, editor, manual):
    graph = None
    try:
        graph = pattern_graph(root, front, scale, compact)
    except (ValueError, IndexError, ZeroDivisionError) as error:
        if manual:
            raise ValueError(f"无法读取裁片：{error}") from error
    def pair(reason):
        if editor is None:
            raise ValueError("需要配对编辑器")
        return graph.compile(editor(graph, reason), feedback)

    def unresolved_seams(error):
        if ai_model and (confirm_ai is None or confirm_ai(str(error))):
            if __package__:
                from .ai_sewing import convert_svg
            elif __name__ == "__main__":
                from ai_sewing import convert_svg
            else:
                from scripts.illustrator.ai_sewing import convert_svg
            try:
                return convert_svg(root, front, ai_model, feedback, drawing_contour_reader,
                                   lambda: svg_writer(root, scale, compact))
            except ValueError as failure:
                if graph and editor:
                    return pair(f"{error}\nGPT 分析未通过：{failure}")
                raise
        if graph and editor:
            return pair(str(error))
        raise error

    if manual:
        return pair("")
    if graph and graph.path.is_file():
        try:
            return graph.solve(feedback)
        except ValueError as error:
            return unresolved_seams(error)

    # Existing garment solvers retain their geometric constraints and IDs.
    # Unknown layouts go through the count-independent graph, never through
    # a guessed subset of three panels. A declined edit never invokes remote AI.
    local = {} if feedback is not None else None
    try:
        output = _convert_local(deepcopy(root) if ai_model else root, front, scale, compact, local, confirm_trial)
    except ValueError as error:
        if graph:
            try:
                return graph.solve(feedback)
            except ValueError as unresolved:
                if editor:
                    return unresolved_seams(ValueError(f"{unresolved}。{error}"))
                if not ai_model and len(graph.mm) != 3:
                    raise ValueError(f"{error}\n{unresolved}。可用 --pair 手动配对。") from error
        return unresolved_seams(error)
    if feedback is not None:
        feedback.update(local)
    return output


def _convert_local(root, front, scale, compact, feedback, confirm_trial=None):
    # Definitions and dimension artwork are not physical panels. Keep CSS
    # definitions available to material recognition when pruning their geometry.
    has_production_layer = any(el.get("id") in {"PANEL", "lineS", "Pattern-pieces"} for el in root.iter())

    def auxiliary(el):
        kind = el.tag.rsplit("}", 1)[-1]
        return (kind in {"defs", "symbol", "clipPath", "mask", "marker", "pattern"}
                or (has_production_layer and kind == "g" and el.get("id") == "pics")
                or el.get("display") == "none"
                or re.search(r"(?:^|;)\s*display\s*:\s*none\s*(?:;|$)", el.get("style", "")))

    if any(auxiliary(el) for el in root.iter() if el is not root):
        root = deepcopy(root)
        for parent in list(root.iter()):
            for child in list(parent):
                if auxiliary(child):
                    styles = list(child.findall(".//{*}style"))
                    index = list(parent).index(child)
                    parent.remove(child)
                    parent[index:index] = styles

    # Flat Illustrator SVG exports may lose some or all semantic names.
    # Restore missing names from the established vertical layout before
    # collecting panels.  Exactly named inputs are left untouched; extra or
    # renamed duplicates (e.g. "PANEL_RIGHT-2") go through recognition too.
    read_contour = drawing_contour_reader(root)

    panel_ids = [
        element.get("id") for element in root.iter()
        if element.get("id", "").startswith("PANEL_")
    ]
    reconstructed = None
    named_layout = any(el.get("id") == "Pattern-pieces" for el in root.iter())
    panel_layer = next((el for el in root.iter() if el.get("id") == "PANEL"), root)
    if named_layout or (sorted(panel_ids) != ["PANEL_LEFT", "PANEL_RIGHT", "PANEL_TOP"] and sum(
            el.tag.rsplit("}", 1)[-1] in OUTLINES for el in panel_layer.iter()) >= 7):
        if __package__:
            from .reconstructed_layout import identify, millimetre_pieces
        elif __name__ == "__main__":
            from reconstructed_layout import identify, millimetre_pieces
        else:
            from scripts.illustrator.reconstructed_layout import identify, millimetre_pieces
        reconstructed = identify(root, read_contour)
        if named_layout and reconstructed is None:
            raise ValueError("Cannot identify reconstructed pieces from their contours and layout")
    if reconstructed is None and sorted(panel_ids) != ["PANEL_LEFT", "PANEL_RIGHT", "PANEL_TOP"]:
        assign_panel_ids_by_y(root, read_contour)

    panels = {}

    def visit(element):
        name = element.get("id", "")
        if name.startswith("PANEL_"):
            if name not in {"PANEL_TOP", "PANEL_LEFT", "PANEL_RIGHT"}:
                raise ValueError(f"Unexpected panel {name}")
            if name in panels:
                raise ValueError(f"Duplicate {name}")
            panels[name] = read_contour(element)
        for child in element:
            visit(child)

    if reconstructed is None:
        visit(root)
        if set(panels) != {"PANEL_TOP", "PANEL_LEFT", "PANEL_RIGHT"}:
            raise ValueError("Input requires PANEL_TOP, PANEL_LEFT and PANEL_RIGHT")
    output, add = svg_writer(root, scale, compact)

    if reconstructed is not None:
        if __package__:
            from .reconstructed_seams import configure
        elif __name__ == "__main__":
            from reconstructed_seams import configure
        else:
            from scripts.illustrator.reconstructed_seams import configure
        pieces, stiff = reconstructed
        if root.get("preserveAspectRatio"):
            output.set("preserveAspectRatio", root.get("preserveAspectRatio"))
        pieces = millimetre_pieces(output, pieces)
        output.set("data-stitch-layout", "reconstructed-mm")
        configure(pieces, add, front, stiff, feedback, confirm_trial)
        return output

    # Preserve the flat-pattern reading order in the exported PANEL layer:
    # upper side, centre roof, lower side.  This makes semantic inspection in
    # Illustrator/Blender agree with SVG's increasing-downward Y axis.
    def vertical_center(segments):
        points = [point for start, end, controls in segments
                  for point in (start, end, *(controls or ()))]
        return (min(point[1] for point in points) +
                max(point[1] for point in points)) / 2.0

    for name, segments in sorted(panels.items(), key=lambda item: vertical_center(item[1])):
        add("PANEL", name, segments, True)
    for side, seam_id in (("LEFT", "S001"), ("RIGHT", "S002")):
        seam, hem = split_panel(panels[f"PANEL_{side}"])
        add("SEAM", f"{seam_id}_{side}", seam)
        add("HEM", f"HEM_{side}", hem)
    seams, hems = split_panel(panels["PANEL_TOP"], top=True)
    for seam_id, seam in zip(("S001", "S002"), seams):
        add("SEAM", f"{seam_id}_TOP", seam)
    for name, hem in zip(("REAR", "FRONT") if front == "right" else ("FRONT", "REAR"), hems):
        add("HEM", f"HEM_TOP_{name}", hem)
    return output


def read_ai(source):
    """Read native Illustrator layers, including hidden paths absent from PDF.

    Windows Illustrator is driven through PowerShell COM; no pywin32 required.
    Open a temporary copy so existing documents and the source stay untouched.
    """
    if __import__("sys").platform != "win32":
        raise ValueError("AI input requires Windows with Adobe Illustrator installed")
    with tempfile.TemporaryDirectory(prefix="sewing_ai_") as directory:
        directory = Path(directory)
        copy = directory / source.name
        shutil.copy2(source, copy)
        result = directory / "panels.svg"
        script = Path(__file__).with_name("read_panel.jsx").read_text(encoding="utf-8")
        script = script.replace("__SOURCE__", json.dumps(copy.as_posix(), ensure_ascii=True))
        script = script.replace("__OUTPUT__", json.dumps(result.as_posix(), ensure_ascii=True))
        jsx = directory / "read.jsx"
        # ExtendScript on Windows otherwise reads non-ASCII board names using
        # the system code page on some Illustrator installations.
        jsx.write_text(script, encoding="utf-8-sig")
        # Pass paths as literal PowerShell strings, never interpolate shell code.
        literal = str(jsx).replace("'", "''")
        command = ("$ErrorActionPreference='Stop'; "
                   "$ai=New-Object -ComObject Illustrator.Application; "
                   f"$message=$ai.DoJavaScriptFile('{literal}'); "
                   "if($message -ne 'OK'){throw $message}")
        process = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
        )
        if process.returncode or not result.exists():
            detail = (process.stderr or process.stdout).decode(errors="replace").strip()
            raise ValueError(f"Illustrator PANEL extraction failed: {detail}")
        return ET.parse(result).getroot()


def default_output(source, output_dir=None):
    source = Path(source).resolve()
    parent = Path()
    for directory in (PATTERN_DIR, AI_DIR, OUTPUT_DIR, SVG_DIR):
        if source.is_relative_to(directory):
            parent = source.parent.relative_to(directory)
            break
    return (output_dir or OUTPUT_DIR) / parent / (source.stem + "_sewing.svg")


def source_tree(source, board=None, interactive=False):
    if source.suffix.lower() != ".ai":
        if board is not None:
            raise ValueError("--board 仅用于 AI 原文件")
        return ET.parse(source).getroot()
    if board is None:
        try:
            return read_ai(source)
        except (ValueError, OSError) as exc:
            original = str(exc).splitlines()[0]
    else:
        original = ""
    if __package__:
        from .ai_boards import boards
    elif __name__ == "__main__":
        from ai_boards import boards
    else:
        from scripts.illustrator.ai_boards import boards
    try:
        candidates = [g for g in boards(source) if board in (None,0,int(g.get("data-artboard")))]
    except Exception as error:
        raise ValueError(f"{original}。无法读取 AI 兼容画板：{error}") from error
    if not candidates:
        raise ValueError(f"{original}。没有找到可用的拼片画板")
    if board and len(candidates)==1:
        return candidates[0]
    if board is None:
        # A PDF-compatible page may omit hidden geometry. Only a single
        # unambiguous candidate on a production layer is eligible for fallback.
        named = [g for g in candidates if g.get("data-layer") in {"panel","01_panel","panels","pattern-pieces"}]
        if len(named)==1 and len(without_dimensions(named[0]))>=3:
            return named[0]
        if not named:
            good=[]
            for g in candidates:
                try:
                    convert_tree(deepcopy(g),compact=True)
                except ValueError:
                    continue
                good.append(g)
            if len(good)==1 and good[0].get("data-layer")=="lines":
                return good[0]
    if not interactive:
        raise ValueError("画板不唯一，请用 --board 0 选择画板")
    if __package__:
        from .pair_editor import choose_board
    elif __name__ == "__main__":
        from pair_editor import choose_board
    else:
        from scripts.illustrator.pair_editor import choose_board
    return choose_board(candidates, source, drawing_contour_reader)


def convert_file(source, destination=None, front="right", scale=10.0, overwrite=True, *, compact=False, feedback=None, ai_model=None, confirm_ai=None, confirm_trial=None, editor=None, manual=False, board=None):
    source = Path(source)
    destination = Path(destination) if destination else default_output(source)
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from the original input")
    if destination.suffix.lower() != ".svg":
        raise ValueError("Output must be an .svg file")
    if destination.exists() and not overwrite:
        raise FileExistsError(f"Output already exists: {destination}")
    if manual and source.suffix.lower()==".ai" and board is None:
        board=0
    root = source_tree(source, board, editor is not None)
    output = convert_tree(root, front, scale, compact=compact, feedback=feedback,
                          ai_model=ai_model, confirm_ai=confirm_ai, confirm_trial=confirm_trial,
                          editor=editor, manual=manual)
    if root.get("data-artboard"):
        if feedback:
            feedback["board"] = root.get("data-artboard")
        output.set("data-source-artboard",root.get("data-artboard"))
        print(f"使用本地兼容画板第 {root.get('data-artboard')} 页，图层 {root.get('data-layer')}")
    ET.register_namespace("", SVG)
    ET.indent(output, space="  ")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Write beside the destination, then swap it in: a failed write never
    # leaves a truncated semantic file behind.
    temporary = tempfile.NamedTemporaryFile(
        dir=destination.parent, suffix=".tmp", delete=False
    )
    try:
        with temporary as stream:
            ET.ElementTree(output).write(stream, encoding="utf-8", xml_declaration=True)
        if overwrite:
            os.replace(temporary.name, destination)
        elif os.name == "nt":
            os.rename(temporary.name, destination)  # Windows refuses an existing target.
        else:
            os.link(temporary.name, destination)
    finally:
        Path(temporary.name).unlink(missing_ok=True)
    return destination


def batch_files(directory, include_svg):
    excluded = {OUTPUT_DIR, SVG_DIR / "视图", SVG_DIR / "备份"}
    if directory in excluded or excluded.intersection(directory.parents):
        return
    for parent, folders, filenames in os.walk(directory):
        parent = Path(parent)
        folders[:] = sorted(name for name in folders
                            if not name.startswith(".") and parent / name not in excluded)
        for name in sorted(filenames):
            path = parent / name
            if path.suffix.lower() == ".ai":
                yield path
            elif include_svg and path.suffix.lower() == ".svg":
                try:
                    layers = {g.get("id") for event, g in ET.iterparse(path, events=("start",))
                              if g.tag.rsplit("}", 1)[-1] == "g"}
                except ET.ParseError:
                    layers = set()  # convert_file will report the malformed file.
                if not {"PANEL", "SEAM", "HEM"} <= layers:
                    yield path


def export_dialog(title, summary, folder, report, failed):
    """Only an explicit confirmation with the checkbox selected opens the report."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    window = tk.Toplevel() if tk._default_root else tk.Tk()
    window.withdraw()
    window.title("缝纫 SVG 导出")
    window.resizable(False, False)
    body = ttk.Frame(window, padding=(24, 20))
    body.pack(fill="both", expand=True)
    color = "#ad3829" if failed else "#086c5e"
    ttk.Label(body, text=title, foreground=color, font=("Microsoft YaHei", 14, "bold")).pack(anchor="w")
    ttk.Label(body, text=summary, wraplength=430, justify="left").pack(anchor="w", pady=(8, 18))
    selected = tk.BooleanVar(window, False)
    confirmed = False

    def confirm(*_):
        nonlocal confirmed
        confirmed = bool(report and selected.get())
        window.destroy()

    def open_folder():
        try:
            if os.name == "nt":
                os.startfile(folder)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
        except OSError as error:
            messagebox.showerror("无法打开输出目录", str(error), parent=window)

    actions = ttk.Frame(body)
    actions.pack(fill="x")
    if report:
        ttk.Checkbutton(actions, text="打开报告", variable=selected).pack(side="left", padx=(0, 32))
    ok = ttk.Button(actions, text="确定", command=confirm)
    ok.pack(side="right")
    if folder.is_dir():
        ttk.Button(actions, text="打开输出目录", command=open_folder).pack(side="right", padx=8)
    window.bind("<Return>", confirm)
    window.bind("<Escape>", lambda _: window.destroy())
    window.update_idletasks()
    x = max(0, (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2)
    y = max(0, (window.winfo_screenheight() - window.winfo_reqheight()) // 2)
    window.geometry(f"+{x}+{y}")
    window.deiconify()
    ok.focus_set()
    window.wait_window()
    return confirmed


def main(*, include_svg=False, compact=False, choose_output=False):
    parser = argparse.ArgumentParser(description=__doc__)
    extensions = "AI/SVG" if include_svg else "AI"
    parser.add_argument("input", nargs="*", help=f"AI/SVG files or directories (recursive {extensions} batch)")
    location = parser.add_mutually_exclusive_group()
    location.add_argument("-o", "--output")
    if choose_output:
        location.add_argument("--output-dir", type=Path, help="Export under this directory without a dialog")
    parser.add_argument("--front", choices=("left", "right"), default="right",
                        help="Car front in the flat SVG (default: right, as in Tesla reference)")
    parser.add_argument("--scale", type=float, default=10.0,
                        help="Illustrator scaleFactor for SVG input without width/height "
                             "(default: 10, Large Canvas; 1 for a normal document)")
    parser.add_argument("--no-overwrite", action="store_true",
                        help="Fail instead of replacing an existing *_sewing.svg (default: replace)")
    parser.add_argument("--board", type=int, help="AI compatible page, starting at 1 (0 opens the picker)")
    parser.add_argument("--pair", action="store_true", help="Open the local panel pairing editor, including for known layouts")
    parser.add_argument("--trial-cap", action="store_true", help="Allow a local paired-crescent trial with a resized rectangular end panel")
    parser.add_argument("--ai", action="store_true", help="Only if local conversion fails, send SVG source (including text and layer names) to OpenAI")
    args = parser.parse_args()
    interactive = not args.input or (choose_output and not args.output and args.output_dir is None)

    def input_error(reason):
        if interactive:
            from tkinter import messagebox
            messagebox.showerror("导出失败", reason)
        parser.error(reason)

    if not args.input:
        from tkinter import Tk, filedialog
        window = Tk()
        window.withdraw()
        selected = filedialog.askopenfilename(title="选择 AI 工程或 PANEL SVG", filetypes=[("Illustrator / SVG", "*.ai *.svg")])
        args.input = [selected] if selected else []
        window.destroy()
        if not args.input:
            return
    sources = []
    for value in args.input:
        path = Path(value).resolve()
        if path.is_dir():
            sources.extend(batch_files(path, include_svg))
        elif path.suffix.lower() in {".svg", ".ai"}:
            sources.append(path)
        else:
            input_error(f"请选择 AI、SVG 文件或目录：{path}")
    sources = list(dict.fromkeys(p.resolve() for p in sources))
    if not sources:
        input_error(f"没有找到可转换的 {extensions} 文件")
    if args.output and len(sources) != 1:
        parser.error("--output requires exactly one input file")
    output_dir = getattr(args, "output_dir", None) or OUTPUT_DIR
    if choose_output and not args.output and args.output_dir is None:
        from tkinter import filedialog
        if len(sources) == 1 and not any(Path(value).is_dir() for value in args.input):
            selected = filedialog.asksaveasfilename(
                title="导出缝纫 SVG", initialdir=str(OUTPUT_DIR),
                initialfile=default_output(sources[0]).name,
                defaultextension=".svg", filetypes=[("SVG 文件", "*.svg")])
            if not selected:
                return
            args.output = selected
        else:
            selected = filedialog.askdirectory(title="选择缝纫 SVG 批量导出目录", initialdir=str(OUTPUT_DIR))
            if not selected:
                return
            output_dir = Path(selected)
    def ask_trial(changes):
        from tkinter import messagebox
        return messagebox.askyesno("本地试缝", f"{source.name}\n{changes}\n\n"
            "按以上尺寸导出试缝 SVG？原图保持不变，不发送文件。", default="no")

    def edit_local(graph, reason):
        if __package__:
            from .pair_editor import edit
        elif __name__ == "__main__":
            from pair_editor import edit
        else:
            from scripts.illustrator.pair_editor import edit
        return edit(graph, source.name, reason)

    # A directory conversion must not stop at modal dialogs for every file.
    offer_ai = (interactive and len(sources) == 1 and not args.pair
                and not any(Path(value).is_dir() for value in args.input))
    ai_model = (os.getenv("OPENAI_SEWING_MODEL") or "gpt-5.4") if args.ai or offer_ai else None

    def ask_ai(reason):
        from tkinter import messagebox
        return messagebox.askyesno("允许 GPT 分析缝位？",
            f"{source.name}\n本地未能确定缝位：{reason[:400]}\n\n"
            f"允许将本文件的 SVG（含文字、图层名）和轮廓测量数据发送至 OpenAI "
            f"（{ai_model}）分析缝位吗？最多请求两次，可能产生 API 费用。\n"
            "选择“否”不发送数据，有可用裁片时进入手动配对。", default="no")

    editor = edit_local if args.pair or args.board == 0 or (interactive and len(sources)==1 and not args.ai) else None
    destinations = {}
    for source in sources:
        target = Path(args.output).resolve() if args.output else default_output(source, output_dir).resolve()
        if target in destinations:
            input_error(f"{destinations[target]} 和 {source} 的导出位置相同：{target}。请分别导出并使用不同文件名。")
        destinations[target] = source
    if set(destinations).intersection(sources):
        input_error("导出位置与输入文件相同，请选择其他文件名。")
    if __package__:
        from .sewing_feedback import adjustment_summary, batch_overview, summarize
    elif __name__ == "__main__":
        from sewing_feedback import adjustment_summary, batch_overview, summarize
    else:
        from scripts.illustrator.sewing_feedback import adjustment_summary, batch_overview, summarize

    results = []
    for target, source in destinations.items():
        replaced = target.exists()
        feedback = {}
        try:
            output = convert_file(source, target, args.front, args.scale,
                                  overwrite=not args.no_overwrite, compact=compact, feedback=feedback,
                                  confirm_trial=(lambda changes: True) if args.trial_cap else (ask_trial if interactive else None),
                                  ai_model=ai_model, confirm_ai=ask_ai if offer_ai else None,
                                  editor=editor, manual=args.pair, board=args.board)
        except (ValueError, OSError, ET.ParseError) as error:
            results.append(dict(source=str(source), status="failed", error=str(error)))
            print(f"FAILED {source.name}: {error}", flush=True)
        else:
            results.append(dict(source=str(source), status="replaced" if replaced else "created",
                                output=str(output)))
            groups = ET.parse(output).getroot()
            panels, seams, hems = (len(g) for g in groups[:3])
            if feedback:
                summarize(feedback, groups[1], output, groups=groups, overwrite=not args.no_overwrite)
                results[-1]["feedback"] = feedback
                prefix = f"{source.name}  " if len(sources) > 1 else ""
                print(prefix + adjustment_summary(feedback), flush=True)
                for warning in feedback["warnings"]:
                    print(prefix + warning, flush=True)
            else:
                print(f"已导出 {output.name}", flush=True)
    if len(sources) > 1:
        output_dir.mkdir(parents=True, exist_ok=True)
        report = output_dir / "batch_report.json"
        report.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Report: {report}")
        if any("feedback" in r for r in results):
            try:
                report = batch_overview(results, output_dir)
                print(f"Report: {report}")
            except OSError as error:
                print(f"批量 HTML 未保存，{error}")
    failed = sum(r["status"] == "failed" for r in results)
    if len(results) > 1:
        print(f"成功 {len(results)-failed} 个，失败 {failed} 个")
    if interactive:
        from tkinter import messagebox
        # Open only the HTML produced by this run. Never open stale reports.
        visual = (results[0].get("feedback", {}).get("report") if len(results) == 1
                  else report if report.suffix == ".html" else None)
        if len(results) == 1:
            result = results[0]
            folder = next(iter(destinations)).parent
            if failed:
                title = "导出失败"
                summary = f"{Path(result['source']).name}\n\n原因：{result['error']}"
            else:
                title = "导出成功"
                summary = (f"{Path(result['output']).name}\n"
                           f"{panels} 块裁片，{seams//2} 对缝线，{hems} 条下摆线")
                if feedback and feedback["warnings"]:
                    if visual:
                        summary += f"\n有 {len(feedback['warnings'])} 条提醒，可在报告中查看。"
                    else:
                        summary += "\n缝合报告未保存。"
        else:
            folder = report.parent.resolve()
            title = "批量导出有失败项" if failed else "批量导出成功"
            summary = f"成功 {len(results)-failed} 个，失败 {failed} 个。\n报告：{report.name}"
            if failed:
                first = next(r for r in results if r["status"] == "failed")
                summary += f"\n\n{Path(first['source']).name}\n原因：{first['error']}"
            metrics = [r["feedback"] for r in results if "feedback" in r]
            if metrics:
                adjusted = sum(bool(m["ai_plan"]["edits"]) if "ai_plan" in m else m["inset"] != 0
                               for m in metrics)
                summary += (f"\n自适应调整 {adjusted} 个，"
                            f"待核对 {sum(bool(m['warnings']) for m in metrics)} 个。")
        if export_dialog(title, summary, folder, visual, failed) and visual:
            try:
                if not webbrowser.open(Path(visual).resolve().as_uri(), new=2):
                    raise OSError("请在输出目录中手动打开报告")
            except (OSError, webbrowser.Error) as error:
                messagebox.showerror("无法打开报告", f"{visual}\n\n{error}")
    if failed:
        parser.exit(1)


if __name__ == "__main__":
    main()
