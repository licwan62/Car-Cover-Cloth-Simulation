"""Optional, read-only inspection of visible drawing layers of PDF-compatible AI files."""

from math import dist
import xml.etree.ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
MM = 25.4 / 72


def contours(drawing, *, open_stroke=False):
    # PyMuPDF coordinates include the large-canvas PDF UserUnit already.
    items = drawing["items"]
    if len(items) == 1 and items[0][0] == "re":
        box = items[0][1]
        items = [
            ("l", box.tl, box.tr),
            ("l", box.tr, box.br),
            ("l", box.br, box.bl),
            ("l", box.bl, box.tl),
        ]
    elif (
        len(items) > 1
        and items[-1][0] == "re"
        and items[-2][0] in ("l", "c")
        and items[0][0] in ("l", "c")
    ):
        # MuPDF can fold three lines closing a curved panel into a trailing
        # rectangle. Expand only the three sides joining its adjacent endpoints.
        box = items[-1][1]
        corners = [box.tl, box.tr, box.br, box.bl]
        start = items[-2][-1]
        end = items[0][1]
        for i, pt in enumerate(corners):
            if dist(start, pt) > 0.03:
                continue
            for step in (-1, 1):
                if dist(end, corners[(i + 3 * step) % 4]) > 0.03:
                    continue
                route = [
                    start,
                    corners[(i + step) % 4],
                    corners[(i + 2 * step) % 4],
                    end,
                ]
                items = items[:-1] + [("l", a, b) for a, b in zip(route, route[1:])]
                break
            break
    if not items or any(item[0] not in ("l", "c") for item in items):
        return
    start = last = items[0][1]

    def point(p):
        return f"{p.x * MM:.6f},{p.y * MM:.6f}"

    parts = ["M" + point(start)]
    for op, a, *points in items:
        if dist(a, last) > 0.03:
            return
        parts.append(op.upper() + " ".join(map(point, points)))
        last = points[-1]
    if not drawing["closePath"] and dist(last, start) > 0.03:
        if open_stroke:
            return " ".join(parts)
        return
    return " ".join(parts) + " Z"


def artwork(page, drawings):
    """Keep annotation vectors and dimension values on their own artboard."""
    layers = {}
    for drawing in drawings:
        name = (drawing.get("layer") or "").strip().lower()
        if name not in {"deco", "dimension", "dimensions"}:
            continue
        path = contours(drawing, open_stroke=True)
        if not path:
            continue
        layer = layers.setdefault(name, ET.Element(f"{{{SVG}}}g", id=name))
        child = ET.SubElement(layer, f"{{{SVG}}}path", d=path)
        if drawing.get("width"):
            child.set("stroke-width", str(drawing["width"] * MM))
    if layers:
        for span in page.get_texttrace():
            name = (span.get("layer") or "").strip().lower()
            if name not in layers or not name.startswith("dimension"):
                continue
            x, y, u, v = span["bbox"]
            text = ET.SubElement(layers[name], f"{{{SVG}}}text",
                                 x=str((x+u)*MM/2), y=str((y+v)*MM/2))
            text.text = "".join(chr(c[0]) for c in span["chars"])
    return list(layers.values())


def boards(source):
    try:
        import pymupdf
    except ImportError as e:
        raise ValueError("需安装 PyMuPDF 才能读取 AI 兼容画板") from e
    with pymupdf.open(stream=source.read_bytes(), filetype="pdf") as document:
        for page in document:
            groups = {}
            drawings = page.get_drawings()
            for obj in drawings:
                layer = (obj.get("layer") or "").strip().lower()
                if layer.startswith(("dimension", "deco", "pics", "seam", "hem")):
                    continue
                rgb = obj.get("color") or ()
                if layer not in (
                    "panels",
                    "panel",
                    "01_panel",
                    "pattern-pieces",
                    "lines",
                ) and not (
                    len(rgb) == 3
                    and max(abs(a - b) for a, b in zip(rgb, (0.224, 0.71, 0.29))) < 0.05
                ):
                    continue
                box = obj["rect"]
                if box.is_empty or not page.rect.intersects(box):
                    continue
                path = contours(obj)
                if not path:
                    continue
                fill = obj.get("fill")
                color = (
                    "none"
                    if not fill
                    else "rgb(" + ",".join(str(round(255 * v)) for v in fill) + ")"
                )
                groups.setdefault(layer, []).append((path, color))
            for layer, paths in groups.items():
                if len(paths) < 2:
                    continue
                w, h = page.rect.width * MM, page.rect.height * MM
                root = ET.Element(
                    "{%s}svg" % SVG,
                    width=f"{w}mm",
                    height=f"{h}mm",
                    viewBox=f"0 0 {w} {h}",
                )
                root.set("data-artboard", str(page.number + 1))
                root.set("data-layer", layer)
                for path, color in paths:
                    ET.SubElement(root, "{%s}path" % SVG, d=path, fill=color)
                root.extend(artwork(page, drawings))
                yield root
