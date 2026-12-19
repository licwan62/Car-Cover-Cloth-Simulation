"""Authenticated by the site's nginx location. All working files are request-local."""
import base64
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


def write_pdf(doc, pages, path):
    with pymupdf.open() as out:
        for i in pages:
            out.insert_pdf(doc, from_page=i-1, to_page=i-1, links=False, annots=False)
        for p in out:
            out.xref_set_key(p.xref, "PieceInfo", "null")
        out.save(path, garbage=4, deflate=True)


def plot(pdf, output):
    # Poppler first interprets the PDF and emits PostScript; the plotter receives vectors.
    from pypdf import PdfReader, PdfWriter
    normalized = pdf.with_suffix(".plot.pdf")
    with PdfWriter() as writer:
        page = writer.add_page(PdfReader(pdf).pages[0], excluded_keys=["/PieceInfo"])
        factor = page.user_unit
        if factor != 1:
            page.scale_by(factor)
            page.pop("/UserUnit", None)
        writer.write(normalized)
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
                    write_pdf(doc,subset,pdf)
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
