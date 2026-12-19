"""将工作台选中的画板导出为矢量文件。"""
import os
import re
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import pymupdf

from export_ai_pdf import export

DEFAULT_PLT_WIDTH = "0.7"


def numeric_plot_width(value):
    value = str(value).strip()
    if len(value) > 32 or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value) or not any(c in "123456789" for c in value):
        raise ValueError("PLT 线宽须为大于 0 的十进制毫米数")
    integer, _, fraction = value.partition(".")
    return ((integer.lstrip("0") or "0") + "." + fraction.rstrip("0")).rstrip(".")


def apply_plot_width(path, width):
    """Set millimetre pen widths in generated HP-GL, retaining pen IDs and coordinates."""
    if width == "original":
        return
    pw = b"PW" + numeric_plot_width(width).encode("ascii")
    def rewrite(match):
        cmd, args = match.group(1, 2)
        if cmd == b"PW":
            return pw + args[args.index(b","):] + b";" if b"," in args else pw + b";"
        if cmd == b"WU":
            return b"WU0;" + pw + b";"
        if cmd == b"IN":
            return b"IN;WU0;" + pw + b";"
        return match.group() + pw + b";"
    # Both exporters produce semicolon-delimited commands. Skip literal label text.
    pattern = rb"LB[^\x03]*\x03|(?<![A-Za-z])(PW|WU|IN|SP)([\d.,+\- \t]*);"
    def replace(match):
        if not match[1] or (match[1] == b"SP" and match[2].strip() in (b"", b"0")):
            return match.group()
        return rewrite(match)
    path.write_bytes(re.sub(pattern, replace, path.read_bytes()))

COREL = r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject CorelDRAW.Application
$doc = $app.OpenDocument($env:AI_EXPORT_SOURCE)
try {
    if ($doc.Pages.Count -ne [int]$env:AI_EXPORT_PAGES) { throw 'CorelDRAW page count mismatch' }
    if ($env:AI_EXPORT_FORMAT -eq 'CDR') {
        $doc.SaveAs($env:AI_EXPORT_TARGET, $app.CreateStructSaveAsOptions())
    } else {
        $doc.Export($env:AI_EXPORT_TARGET, 1281, 1, $app.CreateStructExportOptions(), $app.CreateStructPaletteOptions())
    }
} finally { $doc.Close() }
"""


def corel_convert(pdf, target, kind):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, NumberObject

    # CorelDRAW interprets PDF coordinates as points even on Illustrator Large Canvas.
    normal = pdf.with_suffix(".normalized.pdf")
    with PdfWriter() as writer:
        for original in PdfReader(pdf).pages:
            page = writer.add_page(original, excluded_keys=["/PieceInfo"])
            scale = page.user_unit
            if scale != 1:
                page.scale_by(scale)
                page[NameObject("/UserUnit")] = NumberObject(1)
        writer.write(normal)
        count = len(writer.pages)
    process = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", COREL],
        env={**os.environ, "AI_EXPORT_SOURCE": str(normal), "AI_EXPORT_TARGET": str(target),
             "AI_EXPORT_FORMAT": kind, "AI_EXPORT_PAGES": str(count)},
        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=240,
    )
    normal.unlink(missing_ok=True)
    if process.returncode:
        raise RuntimeError("CorelDRAW 导出失败  " + process.stderr.decode("oem", errors="replace").strip())
    if not target.is_file() or not target.stat().st_size:
        raise ValueError(f"CorelDRAW 未生成 {kind} 文件")
    if kind == "PLT":
        data = target.read_bytes()
        if b"IN;" not in data or b"PD" not in data:
            raise ValueError("此画板没有可输出的 HP-GL 绘图笔迹")


def svg_convert(pdf, target):
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        root = ET.fromstring(page.get_svg_image(text_as_path=True))
        # SVG defaults to CSS pixels. Keep the PDF's physical size explicitly.
        root.set("width", f"{page.rect.width * 25.4 / 72:.6f}mm")
        root.set("height", f"{page.rect.height * 25.4 / 72:.6f}mm")
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


def export_format(source, folder, mode, names, overwrite, selected, kind, plt_width=DEFAULT_PLT_WIDTH):
    if kind == "PDF":
        return export(source, folder, mode, names, overwrite, selected)
    if kind not in {"CDR", "SVG", "PLT"}:
        raise ValueError(f"未知格式 {kind}")
    if kind in {"SVG", "PLT"}:
        mode = "split"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".ai-export-") as tmp:
        stage = Path(tmp)
        export(source, stage, mode, names, False, selected)
        outputs = []
        for pdf in sorted(stage.glob("*.pdf")):
            converted = pdf.with_suffix("." + kind.lower())
            dest = folder / converted.name
            if dest.exists() and not overwrite:
                raise FileExistsError(f"文件已存在 {dest}")
            if kind == "SVG":
                svg_convert(pdf, converted)
            else:
                corel_convert(pdf, converted, kind)
                if kind == "PLT":
                    apply_plot_width(converted, plt_width)
            outputs.append((converted, dest))
        for converted, dest in outputs:
            if overwrite:
                converted.replace(dest)
            else:
                converted.rename(dest)
