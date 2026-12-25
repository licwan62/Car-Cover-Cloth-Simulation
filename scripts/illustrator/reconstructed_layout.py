"""Recognize the horizontal reconstructed car-cover layout from closed contours."""

import re
from math import dist, isfinite


def millimetre_pieces(output, pieces):
    """Bake the SVG viewport mapping into all panel endpoints and controls."""
    view = [float(v) for v in output.get("viewBox", "").replace(",", " ").split()]
    sizes = [output.get(key, "").strip() for key in ("width", "height")]
    if len(view) != 4:
        raise ValueError("Pattern-pieces requires a four-number viewBox")
    units = {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72,
             "pc": 25.4 / 6, "px": 25.4 / 96, "": 25.4 / 96, "q": 0.25}
    for i, key in enumerate(("width", "height")):
        length = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)([a-zA-Z]*)", sizes[i])
        if not length or length[2].lower() not in units:
            raise ValueError(f"无法确定画布的实际尺寸：{key}={sizes[i]!r}，请使用 mm 等绝对单位。")
        if length[2] != "mm":
            sizes[i] = f"{float(length[1]) * units[length[2].lower()]:.15g}mm"
            output.set(key, sizes[i])
    x, y, w, h = view
    width, height = (float(s[:-2]) for s in sizes)
    if not all(map(isfinite, (*view, width, height))) or min(width, height, w, h) <= 0:
        raise ValueError("Invalid reconstructed viewport dimensions")
    if (x, y, w, h) == (0, 0, width, height):
        return pieces
    sx, sy = width / w, height / h
    dx = dy = 0
    aspect = output.get("preserveAspectRatio", "xMidYMid meet").split()
    if aspect != ["none"]:
        if not aspect or not re.fullmatch(r"x(Min|Mid|Max)Y(Min|Mid|Max)", aspect[0]) or aspect[1:] not in ([], ["meet"], ["slice"]):
            raise ValueError("Unsupported preserveAspectRatio on reconstructed layout")
        sx = sy = max(sx, sy) if aspect[1:] == ["slice"] else min(sx, sy)
        alignment = {"Min": 0, "Mid": 0.5, "Max": 1}
        dx = (width - w * sx) * alignment[aspect[0][1:4]]
        dy = (height - h * sy) * alignment[aspect[0][5:]]

    def point(p):
        return ((p[0] - x) * sx + dx, (p[1] - y) * sy + dy)

    output.set("viewBox", f"0 0 {sizes[0][:-2]} {sizes[1][:-2]}")
    return {role: [(point(a), point(b), tuple(map(point, c)) if c else None)
                   for a, b, c in segments] for role, segments in pieces.items()}


def is_grey(fill):
    fill = fill.strip().lower()
    if fill in {
        "grey",
        "gray",
        "silver",
        "lightgray",
        "lightgrey",
        "darkgray",
        "darkgrey",
        "gainsboro",
    }:
        return True
    if re.fullmatch(r"#[\da-f]{3}|#[\da-f]{6}", fill):
        digits = fill[1:]
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        rgb = [int(digits[i : i + 2], 16) for i in (0, 2, 4)]
    elif re.fullmatch(r"rgb\([\d\s.,%]+\)", fill):
        values = re.split(r"[,\s]+", fill[4:-1].strip())
        if len(values) != 3:
            return False
        rgb = [float(v[:-1]) * 2.55 if v.endswith("%") else float(v) for v in values]
    else:
        return False
    return max(rgb) - min(rgb) <= 8 and 10 < sum(rgb) / 3 < 249


def split_overlay(body, patch):
    """Replace a shared outer arc by the grey insert's straight base."""
    # Illustrator can leave a short Z segment at either end of the base.
    tolerance = 0.03
    arc = patch[:-1]
    while arc and arc[-1][2] is None and dist(*arc[-1][:2]) <= tolerance:
        arc.pop()
    while arc and arc[0][2] is None and dist(*arc[0][:2]) <= tolerance:
        arc.pop(0)
    if not arc:
        return body, patch
    for i in range(1, len(body) - len(arc) - 1):
        shared = body[i:i + len(arc)]
        left, right = shared[0][0], shared[-1][1]
        # Allow a small placement offset, but require the same translation
        # at every anchor and cubic control (within export rounding error).
        dx, dy = left[0] - arc[0][0][0], left[1] - arc[0][0][1]
        if dist(left, arc[0][0]) > 0.01 * dist(left, right):
            continue
        if not all(
            bool(c) == bool(f) and all(dist(p, (q[0] + dx, q[1] + dy)) <= tolerance
                for p, q in zip((a, b, *(c or ())), (d, e, *(f or ()))))
            for (a, b, c), (d, e, f) in zip(shared, arc)
        ):
            continue
        # Remove rounding drift only for a horizontal base. Keep the actual
        # slope of a diagonal cut on both pieces.
        if abs(patch[-1][0][1] - patch[-1][1][1]) <= tolerance:
            right = (right[0], left[1])
        tail = body[i + len(arc):]
        shared[-1] = (shared[-1][0], right, shared[-1][2])
        tail[0] = (right, tail[0][1], tail[0][2])
        return (body[:i] + [(left, right, None)] + tail,
                shared + [(right, left, None)])
    return body, patch


def straight_segment(segment):
    """Treat a cubic as a line only if both controls follow the chord in order."""
    a, b, controls = segment
    if controls is None or a == b:
        return segment
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dist(a, b)
    previous = 0.0
    for x, y in controls:
        x, y = x - a[0], y - a[1]
        along = (x * dx + y * dy) / length
        if abs(x * dy - y * dx) > 1e-8 * length or not previous <= along <= length + 1e-8:
            return segment
        previous = along
    return a, b, None


def identify(root, contour):
    def declarations(text):
        return dict(
            (key.strip(), value.strip())
            for item in text.split(";")
            if ":" in item
            for key, value in [item.split(":", 1)]
        )

    classes = {}
    for el in root.findall(".//{*}style"):
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", el.text or ""):
            for selector in selectors.split(","):
                if re.fullmatch(r"\.[\w-]+", selector.strip()):
                    classes.setdefault(selector.strip()[1:], {}).update(
                        declarations(body)
                    )

    shapes = []
    layers = [el for el in root.iter() if el.get("id") == "Pattern-pieces"]
    if len(layers) > 1:
        raise ValueError("Multiple Pattern-pieces layers")

    def visit(el, fill="", fill_opacity="1", in_layer=False):
        kind = el.tag.rsplit("}", 1)[-1]
        if kind not in {"svg", "switch", "g", "path", "rect", "polygon"}:
            return
        style = dict(el.attrib)
        for name in el.get("class", "").split():
            style.update(classes.get(name, {}))
        style.update(declarations(el.get("style", "")))
        if style.get("display") == "none" or style.get("visibility") == "hidden":
            return
        fill = style.get("fill", fill) if style.get("fill") != "inherit" else fill
        fill_opacity = style.get("fill-opacity", fill_opacity)
        in_layer = in_layer or not layers or el is layers[0]
        if kind in {"path", "rect", "polygon"}:
            if not in_layer:
                return
            if kind == "path" and not el.get("d", "").strip().lower().endswith("z"):
                try:
                    seg = contour(el)
                except ValueError as error:
                    if str(error) == "Each PANEL must be a closed, non-degenerate contour":
                        return
                    raise
                compound = False
            else:
                compound = len(re.findall("[mM]", el.get("d", ""))) > 1
                seg = contour(el, allow_closed_subpaths=compound)
            # Illustrator sometimes exports a straight joining edge as C or S.
            seg = [straight_segment(segment) for segment in seg]
            # Illustrator can leave a tiny collinear closing edge on a quad.
            if len(seg) == 5 and all(c is None for _, _, c in seg):
                a, b, _ = seg[-2]
                _, end, _ = seg[-1]
                # Allow a few hundredths of a viewBox unit for Illustrator rounding.
                tolerance = 0.03
                if (dist(b, end) <= tolerance
                        and any(abs(x - y) <= tolerance for x, y in zip(a, end))):
                    seg[-2:] = [(a, end, None)]
            # Include every subpath and control point when sizing outlined labels.
            points = ([p for a, b, c in seg for p in (a, b, *(c or ()))]
                      if compound else [a for a, b, c in seg])
            xs, ys = zip(*points)
            box = min(xs), min(ys), max(xs), max(ys)
            visible_fill = float(fill_opacity.rstrip("%")) > 0
            shapes.append((seg, box, visible_fill and is_grey(fill), compound))
        else:
            for child in el:
                visit(child, fill, fill_opacity, in_layer)

    visit(root)
    if len(shapes) < 7:
        return None
    centers = [
        s
        for s in shapes
        if not s[3] and len(s[0]) == 4
        and all(
            c is None and (abs(a[0] - b[0]) < 0.01 or abs(a[1] - b[1]) < 0.01)
            for a, b, c in s[0]
        )
        and s[1][2] - s[1][0] > 2 * (s[1][3] - s[1][1])
    ]
    if not centers:
        return None
    center = max(centers, key=lambda s: s[1][2] - s[1][0])
    l, t, r, b = center[1]
    # Relative SVG commands can accumulate a few ulps at the 0.01 boundary.
    edge_tol = 0.01 + 1e-9
    rows = {"upper": [], "lower": [], "left": [], "right": []}
    for s in shapes:
        x, y, u, v = s[1]
        # The smallest end section still spans the center width transversely.
        # The other small closed paths in the drawing are registration marks.
        if s is center or (u - x < (r - l) * 0.12 and v - y < (b - t) * 0.65):
            continue
        if s[3]:
            raise ValueError(f"裁片包含多条闭合轮廓，请在 Illustrator 中检查坐标 ({x:.2f}, {y:.2f}) 附近的复合路径")
        if u <= l + edge_tol:
            row = "left"
        elif x >= r - edge_tol:
            row = "right"
        elif v <= t + edge_tol:
            row = "upper"
        elif y >= b - edge_tol:
            row = "lower"
        else:
            raise ValueError("Ambiguous overlapping panel in reconstructed layout")
        rows[row].append(s)
    # One-piece flanks and four tapered strips, without separate end caps.
    seven = (not rows["left"] and not rows["right"]
             and len(rows["upper"]) == len(rows["lower"]) == 3)
    if not seven and (
        not rows["left"]
        or not rows["right"]
        or len(rows["upper"]) != len(rows["lower"])
        or len(rows["upper"]) not in (3, 4)
    ):
        return None
    roles = {"center": center}
    for side in ("upper", "lower"):
        ordered = sorted(rows[side], key=lambda s: abs((s[1][1] + s[1][3] - t - b) / 2))
        strips = sorted(ordered[:-1] if seven else ordered[:-2], key=lambda s: s[1][0])
        if seven:
            # Both strips attach to the long center edge, one at each end.
            a, z = (s[1] for s in strips)
            border, index = (t, 3) if side == "upper" else (b, 1)
            eps = (r-l) * 0.001
            if (abs(a[0]-l) > eps or abs(z[2]-r) > eps or a[2] >= z[0]
                    or any(abs(box[index]-border) > eps for box in (a,z))
                    or ordered[-1][1][2]-ordered[-1][1][0] <= max(a[2]-a[0], z[2]-z[0])):
                return None
        roles["strip-" + side] = strips[-1]
        if len(strips) == 2:
            roles["strip-" + side + "-2"] = strips[0]
        roles[side + "-white"] = ordered[-1]
        if not seven:
            roles[side + "-grey"] = ordered[-2]
    for side in ("left", "right"):
        ends = sorted(rows[side], key=lambda s: s[1][0])
        for j, shape in enumerate(ends, 1):
            roles[side + "-end" + (f"-{j}" if len(ends) > 1 else "")] = shape
    pieces, stiff = {}, set()
    for role, (seg, box, grey, _) in roles.items():
        # A rounded relative vertical command can leave a tiny Z backtrack
        # on a curved end panel. Join it before rotating the contour.
        # A crescent has two cubics and a chord, so a rounding stub
        # makes it look like a quad. Preserve genuine four-sided panels.
        if "-end" in role and (len(seg) > 4 or (
                len(seg) == 4 and seg[0][2] and seg[1][2])):
            a, b, controls = seg[-2]
            _, end, closing_controls = seg[-1]
            if (controls and seg[0][2] and closing_controls is None
                    and dist(b, end) <= 0.03):
                # A curved side split at its midpoint can close with a tiny Z.
                seg[-2:] = [(a, end, controls)]
            elif (controls is None and closing_controls is None
                    and dist(b, end) <= 0.03
                    and abs(a[0] - b[0]) < 1e-8 and abs(b[0] - end[0]) < 1e-8
                    and dist(a, end) > 0.03):
                seg[-2:] = [(a, end, None)]
        # Canonicalize path start and winding before assigning oriented sewing edges.
        if role == "center" or "-end" in role:
            x, y, u, v = box
            start = min(
                range(len(seg)),
                key=lambda j: (seg[j][0][0] - x) ** 2 + (seg[j][0][1] - y) ** 2,
            )
            forward = abs(seg[start][1][0] - seg[start][0][0]) > 0.01
        else:
            horiz = [
                j
                for j, (a, b, c) in enumerate(seg)
                if c is None and (abs(a[1] - b[1]) < 0.01 or
                    (role.endswith("-grey") and abs(a[1] - b[1]) <= 0.01 * abs(a[0] - b[0])))
            ]
            if not horiz:
                raise ValueError(f"Missing horizontal joining edge on {role}")
            j = max(horiz, key=lambda j: abs(seg[j][0][0] - seg[j][1][0]))
            forward = seg[j][0][0] > seg[j][1][0]
            start = (j + 1) % len(seg) if forward else j
        seg = seg[start:] + seg[:start]
        if not forward:
            seg = [(b, a, c[::-1] if c else None) for a, b, c in reversed(seg)]
        pieces[role] = seg
        if grey:
            stiff.add(role)
    for side in ("upper", "lower"):
        white, grey = side + "-white", side + "-grey"
        if grey in stiff and white not in stiff:
            pieces[white], pieces[grey] = split_overlay(pieces[white], pieces[grey])
    return pieces, stiff
