"""用 Windows Adobe Illustrator 导出全部画板或按画板拆分 PDF。选取画板时使用 PyMuPDF 和 pypdf。"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parent
EXPORT = r"""
(function () {
    var doc, previous = app.documents.length ? app.activeDocument : null;
    var level = app.userInteractionLevel;
    function save(name, range) {
        var options = new PDFSaveOptions();
        options.preserveEditability = false;
        options.viewAfterSaving = false;
        options.artboardRange = range;
        doc.saveAs(new File(folder + "/" + name + ".pdf"), options);
        doc.close(SaveOptions.DONOTSAVECHANGES);
        doc = null;
    }
    try {
        app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;
        doc = app.open(new File(source));
        var boards = [], count = doc.artboards.length;
        for (var i = 0; i < count; i++)
            boards.push(encodeURIComponent(doc.artboards[i].name));
        if (expected && expected != count) throw Error("Name count must match " + count + " artboards");
        if (selection && selection[selection.length-1] > count) throw Error("Invalid artboard selection");
        if (mode != "split") save("all", selection ? selection.join(",") : "1-" + count);
        if (mode != "whole")
            for (var j = 1; j <= count; j++) {
                if (selection && ("," + selection.join(",") + ",").indexOf("," + j + ",") < 0) continue;
                if (!doc) doc = app.open(new File(source));
                save("board-" + j, String(j));
            }
        return "OK|" + boards.join("|");
    } finally {
        if (doc) doc.close(SaveOptions.DONOTSAVECHANGES);
        app.userInteractionLevel = level;
        if (previous) previous.activate();
    }
})();
"""


def _save_selected_pdf(pdf, target):
    """避免 CorelDRAW 2026 读取空 PieceInfo 卡死，按实际尺寸导入大画布。"""
    from io import BytesIO
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, NumberObject

    reader = PdfReader(BytesIO(pdf.tobytes(garbage=4, deflate=True)))
    with PdfWriter() as writer:
        for original in reader.pages:
            page = writer.add_page(original, excluded_keys=["/PieceInfo"])
            factor = page.user_unit
            if factor != 1:
                page.scale_by(factor)
                page[NameObject("/UserUnit")] = NumberObject(1)
        writer.write(target)


def export(source, folder, mode, names, overwrite, selection=None):
    from urllib.parse import unquote

    source = source.resolve(strict=True)
    if selection is not None:
        selection = sorted(set(selection))
        if not selection or any(type(i) is not int or i < 1 for i in selection):
            raise ValueError("请选择有效画板")
    if source.suffix.lower() != ".ai":
        raise ValueError("请选择 .ai 文件")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ai_pdf_", ignore_cleanup_errors=True) as staging:
        stage = Path(staging).resolve()
        if selection is not None:
            import pymupdf
            try:
                pdf = pymupdf.open(source)
            except (ValueError, RuntimeError):
                pdf = None
            if pdf is not None:
                with pdf:
                    compatible = (pdf.is_pdf and pdf.page_count and
                                  "without PDF Content" not in pdf[0].get_text())
                    if compatible:
                        if selection[-1] > len(pdf) or (names and len(names) != len(pdf)):
                            raise ValueError("画板已变化，请重新打开 AI")
                        labels = names or [f"画板 {i+1}" for i in range(len(pdf))]
                        if mode != "whole":
                            for index in selection:
                                with pymupdf.open(stream=pdf.tobytes(), filetype="pdf") as single:
                                    single.select([index-1])
                                    _save_selected_pdf(single, stage / f"board-{index}.pdf")
                        if mode != "split":
                            pdf.select([i-1 for i in selection])
                            _save_selected_pdf(pdf, stage / "all.pdf")
                        return publish(stage, source, folder, mode, labels, overwrite, selection)
        # 同目录副本保留 AI 相对链接的解析位置。
        with tempfile.NamedTemporaryFile(dir=source.parent, suffix=".ai", delete=False) as tmp:
            copy = Path(tmp.name)
        try:
            shutil.copyfile(source, copy)
            values = dict(source=copy.as_posix(), folder=stage.as_posix(), mode=mode,
                          expected=len(names or []), selection=selection)
            jsx = stage / "export.jsx"
            jsx.write_text("".join(f"var {k} = {json.dumps(v)};\n" for k, v in values.items())
                           + EXPORT, encoding="ascii")
            command = ("$ErrorActionPreference='Stop'; "
                       "$ai=New-Object -ComObject Illustrator.Application; "
                       "$ai.DoJavaScriptFile('" + str(jsx).replace("'", "''") + "')")
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
                                     "-Command", command], capture_output=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            message = result.stdout.decode("ascii", errors="replace").strip()
            if result.returncode or not message.startswith("OK|"):
                raise RuntimeError(result.stderr.decode("oem", errors="replace") or message)
        finally:
            copy.unlink(missing_ok=True)
        labels = names or [unquote(s) for s in message[3:].split("|")]
        publish(stage, source, folder, mode, labels, overwrite, selection)


def publish(stage, source, folder, mode, labels, overwrite, selection):
    files = {}
    if mode != "split":
        files[stage / "all.pdf"] = folder / (source.stem + ".pdf")
    if mode != "whole":
        for index, label in enumerate(labels, 1):
            if selection is not None and index not in selection:
                continue
            safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label).strip(" .") or f"画板 {index}"
            files[stage / f"board-{index}.pdf"] = folder / f"{source.stem}-{safe}.pdf"
    if len(set(files.values())) != len(files):
        raise ValueError("画板名称重复，请通过 --names 指定不同的分片名")
    for staged, target in files.items():
        if not staged.is_file() or not staged.stat().st_size:
            raise ValueError(f"画板导出失败 {staged.name}")
        if target.exists() and not overwrite:
            raise FileExistsError(f"文件已存在 {target}。如需更新请使用 --overwrite")
    for staged, target in files.items():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as buffer:
            ready = Path(buffer.name)
        try:
            shutil.copyfile(staged, ready)
            if overwrite:
                ready.replace(target)
            else:
                ready.rename(target)
        finally:
            ready.unlink(missing_ok=True)
        print(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?", help="AI 文件；省略时打开可视化工作台")
    parser.add_argument("--mode", choices=["whole", "split", "both"], default="both",
                        help="整体、分画板或同时导出（默认）")
    parser.add_argument("--names", nargs="+", help="按画板顺序指定分片名，默认使用 AI 画板名")
    parser.add_argument("-o", "--output-dir", type=Path, help="目标文件夹")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    if args.input is None:
        from scripts.illustrator.pdf_workbench import launch
        launch()
        return
    source = args.input.resolve()
    folder = args.output_dir
    if folder is None:
        ai = ROOT / "AI"
        folder = ROOT / "PDF" / source.parent.relative_to(ai) if source.is_relative_to(ai) else source.parent
    try:
        export(source, folder, args.mode, args.names, args.overwrite)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"导出失败：{exc}\n")


if __name__ == "__main__":
    main()
