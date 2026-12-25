"""Authenticated by the site's nginx location. All working files are request-local."""
import base64
from collections import defaultdict, deque
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from flask import Flask, jsonify, request, send_file
import pymupdf

from scripts.illustrator.board_formats import DEFAULT_PLT_WIDTH, numeric_plot_width, apply_plot_width, svg_convert

app = Flask(__name__, static_url_path="/assets", static_folder="assets")
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024 * 1024
PAGE_SIZE = 12


@app.get("/")
def index():
    return app.send_static_file("index.html")


def document(upload):
    if not upload or Path(upload.filename or "").suffix.lower() not in {".ai", ".pdf"}:
        raise ValueError("请选择 AI 或 PDF 文件")
    try:
        doc = pymupdf.open(stream=upload.read(), filetype="pdf")
    except RuntimeError as exc:
        raise ValueError("无法读取画板，请在 Illustrator 中启用「创建 PDF 兼容文件」后保存") from exc
    if doc.needs_pass or not 0 < len(doc) <= 200 or "without pdf content" in doc[0].get_text().lower():
        doc.close()
        raise ValueError("需要未加密、包含 PDF 兼容画板的文件，最多 200 个画板")
    return doc


@app.errorhandler(ValueError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@app.errorhandler(413)
def large(_):
    return jsonify(error="本次上传超过 60 MB，请减少所选文件"), 413


@app.post("/preview")
def preview():
    start = int(request.form.get("start", 0))
    with document(request.files.get("file")) as doc:
        if start < 0 or start >= len(doc):
            raise ValueError("页码超出范围")
        items = []
        for i in range(start, min(start + PAGE_SIZE, len(doc))):
            page = doc[i]
            size = page.rect
            scale = min(420 / max(1, size.width), 220 / max(1, size.height))
            png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
            items.append(dict(index=i+1, width=round(size.width*25.4/72, 1),
                              height=round(size.height*25.4/72, 1),
                              image=base64.b64encode(png).decode("ascii")))
        return jsonify(count=len(doc), boards=items)


def filename(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 110 or re.search(r'[<>:"/\\|?*\x00-\x1f]', text):
        raise ValueError("文件名或分片后缀无效")
    clean = text.strip().rstrip(". ")
    if not clean or clean.split(".")[0].upper() in {"CON","PRN","AUX","NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}:
        raise ValueError("文件名不可用")
    return clean


def write_pdf(doc, pages, path, *, for_corel=True):
    with pymupdf.open() as out:
        for i in pages:
            out.insert_pdf(doc, from_page=i-1, to_page=i-1, links=False, annots=False)
        if not for_corel:
            out.save(path, garbage=4, deflate=True)
            return
        normalize_pdf(io.BytesIO(out.tobytes(garbage=4, deflate=True)), path)


def normalize_pdf(source, target):
    # CorelDRAW 2026 hangs on /PieceInfo null and ignores Illustrator's /UserUnit.
    from pypdf import PdfReader, PdfWriter
    with PdfWriter() as writer:
        for original in PdfReader(source).pages:
            page = writer.add_page(original, excluded_keys=["/PieceInfo"])
            factor = page.user_unit
            if factor != 1:
                page.scale_by(factor)
            page.pop("/UserUnit", None)
        writer.write(target)


def plot(pdf, output):
    # Poppler first interprets the PDF and emits PostScript; the plotter receives vectors.
    normalized = pdf.with_suffix(".plot.pdf")
    normalize_pdf(pdf, normalized)
    ps = pdf.with_suffix(".ps")
    try:
        for args in (["pdftops", "-origpagesizes", str(normalized), str(ps)],
                     ["pstoedit", "-dt", "-f", "hpgl", str(ps), str(output)]):
            subprocess.run(args, cwd=pdf.parent, check=True, timeout=90,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("PLT 转换失败，请确认画板含可绘制的矢量线条") from exc
    if not output.exists() or b"PD" not in output.read_bytes():
        raise ValueError("此画板没有可输出的绘图笔迹")


def ordered_pages(spec, order, count):
    if not isinstance(spec, dict) or not spec or len(spec) > count:
        raise ValueError("请选择有效画板")
    if any(not re.fullmatch(r"[1-9][0-9]{0,2}", key) or int(key) > count for key in spec):
        raise ValueError("画板编号错误")
    original = sorted(map(int, spec))
    if order is None:
        return original
    if (not isinstance(order, list) or len(order) != len(original)
            or any(type(i) is not int for i in order) or sorted(order) != original):
        raise ValueError("画板顺序必须与所选画板一致，不能重复或遗漏")
    return order


def duplicate_panels(page):
    """Compare large overlapping outlines after translation, including Bézier handles."""
    mm = 72 / 25.4
    seen = defaultdict(lambda: deque(maxlen=64))
    pairs = []
    for path in page.get_cdrawings():
        layer = (path.get("layer") or "").lower()
        if layer.startswith(("dimension", "deco", "pics", "hem", "seam", "标注", "尺寸")):
            continue
        box = pymupdf.Rect(path["rect"])
        if max(box.width, box.height) < 100 * mm or min(box.width, box.height) < 25 * mm:
            continue
        items = path["items"]
        if len(items) == 1 and items[0][0] == "re" and layer in ("panel", "panels", "01_panel", "裁片"):
            coords = ()
        elif 3 <= len(items) <= 512 and all(i[0] in ("l", "c") for i in items):
            if not (path.get("closePath") or "f" in path["type"] or items[0][1] == items[-1][-1]):
                continue
            coords = tuple(v for item in items for x, y in item[1:] for v in (x-box.x0, y-box.y0))
        else:
            continue
        key = tuple(item[0] for item in items)
        for other, points in seen[key]:
            # Coincident fill/stroke layers are common on material layout boards.
            if max(abs(box.x0-other.x0), abs(box.y0-other.y0)) <= .25*mm:
                continue
            if abs(box.width-other.width) > .25*mm or abs(box.height-other.height) > .25*mm:
                continue
            if (box & other).get_area() < .65 * max(box.get_area(), other.get_area()):
                continue
            if all(abs(a-b) <= .25*mm for a, b in zip(coords, points)):
                pairs.append((box, other))
                break
        seen[key].append((box, coords))
    return pairs


def panel_warning(page, name, preview=True):
    pairs = duplicate_panels(page)
    if not pairs:
        return None
    a, b = pairs[0]
    result = dict(file=name, page=page.number+1, count=len(pairs),
                  dx=round(abs(a.x0-b.x0)*2.54/72, 2), dy=round(abs(a.y0-b.y0)*2.54/72, 2))
    if not preview:
        return result
    scale = min(460 / page.rect.width, 230 / page.rect.height)
    result["boxes"] = []
    for pair in pairs[:12]:
        for rect in pair:
            box = rect * page.rotation_matrix
            result["boxes"].append([round(100*v/size, 3) for v, size in zip(
                (box.x0, box.y0, box.width, box.height), (page.rect.width, page.rect.height)*2)])
    png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
    result["preview"] = base64.b64encode(png).decode("ascii")
    return result


@app.post("/export")
def export():
    kind = request.form.get("format")
    mode = request.form.get("mode")
    width = request.form.get("plt_width", DEFAULT_PLT_WIDTH)
    if kind == "PLT" and width != "original":
        width = numeric_plot_width(width)
    if kind not in {"PDF", "SVG", "PLT"} or mode not in {"whole","split","both"}:
        raise ValueError("当前服务器不支持所选格式或模式")
    if kind != "PDF":
        mode = "split"
    specs = json.loads(request.form.get("jobs","[]"))
    files = request.files.getlist("files")
    if not files or not isinstance(specs,list) or len(files) != len(specs) or len(files)>30:
        raise ValueError("请选择 1 至 30 个文件中的画板")
    orders = json.loads(request.form["orders"]) if "orders" in request.form else [None] * len(files)
    if not isinstance(orders, list) or len(orders) != len(files):
        raise ValueError("画板顺序与文件数量不匹配")
    if request.form.get("check_panels") == "1":
        warnings = []
        for upload, spec, order in zip(files, specs, orders):
            with document(upload) as doc:
                for i in ordered_pages(spec, order, len(doc)):
                    warning = panel_warning(doc[i-1], upload.filename, preview=len(warnings)<12)
                    if warning:
                        warnings.append(warning)
            upload.seek(0)
        if warnings:
            return jsonify(warnings=warnings), 409
    generated = {}
    used = set()
    with tempfile.TemporaryDirectory(prefix="board-") as tmp:
        folder = Path(tmp)
        for upload, spec, order in zip(files, specs, orders):
            stem = filename(Path(upload.filename).stem)
            with document(upload) as doc:
                pages = ordered_pages(spec, order, len(doc))
                groups = []
                if mode != "split":
                    groups.append((stem, pages))
                if mode != "whole":
                    groups.extend((stem+"-"+filename(spec[str(i)]), [i]) for i in pages)
                for name, subset in groups:
                    name += "." + kind.lower()
                    if name.casefold() in used:
                        raise ValueError("导出文件重名，请调整分片后缀或分次导出")
                    used.add(name.casefold())
                    pdf = folder / f"{len(used)}.pdf"
                    write_pdf(doc, subset, pdf, for_corel=kind == "PDF")
                    target = pdf.with_suffix("."+kind.lower())
                    if kind=="SVG": svg_convert(pdf,target)
                    if kind=="PLT":
                        plot(pdf,target)
                        apply_plot_width(target, width)
                    generated[name] = target
        stream = io.BytesIO()
        if len(generated)==1:
            name, path = next(iter(generated.items()))
            stream.write(path.read_bytes())
        else:
            name = "画板导出.zip"
            with zipfile.ZipFile(stream,"w",zipfile.ZIP_DEFLATED) as archive:
                for member,path in generated.items():
                    archive.write(path,member)
        stream.seek(0)
        return send_file(stream, as_attachment=True, download_name=name, max_age=0)
