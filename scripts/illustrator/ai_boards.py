"""Optional, read-only inspection of visible drawing layers of PDF-compatible AI files."""
from math import dist
import xml.etree.ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
MM = 25.4/72


def contours(drawing):
    # PyMuPDF coordinates include the large-canvas PDF UserUnit already.
    items=drawing["items"]
    if len(items)==1 and items[0][0]=="re":
        box=items[0][1]
        items=[("l",box.tl,box.tr),("l",box.tr,box.br),("l",box.br,box.bl),("l",box.bl,box.tl)]
    if not items or any(item[0] not in ("l","c") for item in items):
        return
    start=last=items[0][1]
    def point(p):
        return f"{p.x*MM:.6f},{p.y*MM:.6f}"
    parts=["M"+point(start)]
    for op,a,*points in items:
        if dist(a,last)>.03:return
        parts.append(op.upper()+" ".join(map(point,points)))
        last=points[-1]
    if not drawing["closePath"] and dist(last,start)>.03:return
    return " ".join(parts)+" Z"


def boards(source):
    try:
        import pymupdf
    except ImportError as e:
        raise ValueError("需安装 PyMuPDF 才能读取 AI 兼容画板") from e
    with pymupdf.open(stream=source.read_bytes(),filetype="pdf") as document:
        for page in document:
            groups={}
            for obj in page.get_drawings():
                layer=(obj.get("layer") or "").strip().lower()
                if layer.startswith(("dimension","pics","seam","hem")):continue
                rgb=obj.get("color") or ()
                if layer not in ("panels","panel","01_panel","pattern-pieces","lines") and not (
                     len(rgb)==3 and max(abs(a-b) for a,b in zip(rgb,(.224,.71,.29)))<.05):
                    continue
                box=obj["rect"]
                if box.is_empty or not page.rect.intersects(box):continue
                path=contours(obj)
                if not path:continue
                fill=obj.get("fill")
                color="none" if not fill else "rgb("+",".join(str(round(255*v)) for v in fill)+")"
                groups.setdefault(layer,[]).append((path,color))
            for layer,paths in groups.items():
                if len(paths)<2:continue
                w,h=page.rect.width*MM,page.rect.height*MM
                root=ET.Element("{%s}svg"%SVG,width=f"{w}mm",height=f"{h}mm",viewBox=f"0 0 {w} {h}")
                root.set("data-artboard",str(page.number+1))
                root.set("data-layer",layer)
                for path,color in paths:
                    ET.SubElement(root,"{%s}path"%SVG,d=path,fill=color)
                yield root
