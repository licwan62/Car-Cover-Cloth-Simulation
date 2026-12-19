"""ECS interface for the same sewing geometry used by optimize_svg.py."""
import io
import json
import math
from pathlib import Path, PurePosixPath
import re
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml import ElementTree as safe_xml
from flask import Flask, jsonify, request, send_file

from scripts.illustrator.generate_sewing_svg import SVG, convert_tree

app = Flask(__name__, static_folder="assets", static_url_path="/assets")
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024 * 1024
ET.register_namespace("", SVG)


@app.get("/")
def index():
    return app.send_static_file("sewing.html")


@app.errorhandler(ValueError)
def invalid(error):
    return jsonify(error=str(error)), 400


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="本次上传超过 60 MB，请分次导出"), 413


def name_for(raw):
    parts = (raw or "").replace("\\", "/").split("/")
    if any(not s or s in {".", ".."} or s.endswith((" ", ".")) or
           re.search(r'[<>:"|?*\x00-\x1f]', s) for s in parts):
        raise ValueError("文件路径无效")
    path = PurePosixPath(*parts)
    if path.suffix.lower() != ".svg":
        raise ValueError("网页接受 SVG 版型，原生 AI 请使用桌面脚本")
    return path.with_name(path.stem + "_sewing.svg").as_posix()


def result_file(data, name, mime):
    return send_file(io.BytesIO(data), as_attachment=True, download_name=name, mimetype=mime)


@app.post("/export")
def export():
    files = request.files.getlist("files")
    if not 1 <= len(files) <= 100:
        raise ValueError("每次请选择 1 至 100 个 SVG 文件")
    front = request.form.get("front", "right")
    scale = float(request.form.get("scale", "10"))
    if front not in {"left", "right"} or not math.isfinite(scale) or scale <= 0:
        raise ValueError("请选择车头方向并输入大于零的画布倍率")
    names = [name_for(f.filename) for f in files]
    if len(set(n.casefold() for n in names)) != len(names):
        raise ValueError("输出文件重名，请分次选择或保留输入目录结构")
    report = []
    buffer = io.BytesIO()
    successes = 0
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for upload, name in zip(files, names):
            try:
                source = safe_xml.parse(upload.stream, forbid_dtd=True).getroot()
                if source.tag not in {f"{{{SVG}}}svg", "svg"}:
                    raise ValueError("输入文件缺少 SVG 根节点")
                output = convert_tree(source, front, scale, compact=True)
                ET.indent(output, space="  ")
                data = ET.tostring(output, encoding="utf-8", xml_declaration=True)
            except (ET.ParseError, ValueError, RecursionError, OverflowError) as exc:
                if len(files) == 1:
                    raise ValueError(f"{upload.filename}：{exc}") from exc
                report.append(dict(source=upload.filename, status="failed", error=str(exc)))
                continue
            if len(files) == 1:
                return result_file(data, PurePosixPath(name).name, "image/svg+xml")
            archive.writestr(name, data)
            successes += 1
            report.append(dict(source=upload.filename, output=name, status="created"))
        archive.writestr("batch_report.json", json.dumps(report, indent=2, ensure_ascii=False))
    response = result_file(buffer.getvalue(), "缝纫版型.zip", "application/zip")
    response.headers["X-Exported-Count"] = str(successes)
    return response


@app.get("/desktop.zip")
def desktop():
    root = Path(__file__).resolve().parent
    if not (root / "optimize_svg.py").is_file():
        root = root.parent
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name in ("optimize_svg.py", "scripts/illustrator/generate_sewing_svg.py",
                     "scripts/illustrator/read_panel.jsx"):
            archive.write(root / name, name)
    return result_file(buffer.getvalue(), "optimize_svg.zip", "application/zip")
