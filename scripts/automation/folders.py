"""Open only known Simulator directories in the interactive Windows session."""

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = {
    "models": "blender/vehicle-library",
    "patterns": "SVG/缝纫版型",
    "pdf": "PDF",
    "ai": "AI",
}


def open_model_folder(mid, models, root=ROOT):
    """Resolve a registered asset on the server. Never accept a client path."""
    if not isinstance(mid, str) or not re.fullmatch(r"m-[0-9a-f]{20,32}", mid):
        raise ValueError("无效的模型 ID")
    model = next((m for m in models if m.get("asset_id") == mid), None)
    if not model:
        raise ValueError("未找到单车模型，请刷新索引")
    directory = root.resolve() / FOLDERS["models"] / mid
    file = root / model["file"]
    if (
        directory.resolve() != directory
        or file.resolve().parent != directory
        or file.suffix.lower() != ".blend"
        or not file.is_file()
    ):
        raise ValueError("单车文件已移动或不可用，请刷新索引")
    os.startfile(str(directory), "open")
    return {"opened": directory.relative_to(root.resolve()).as_posix()}


def open_folder(key, root=ROOT):
    if not isinstance(key, str) or key not in FOLDERS:
        raise ValueError("未知的资料目录")
    path = (root / FOLDERS[key]).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_dir():
        raise ValueError("本地资料目录不可用")
    os.startfile(str(path), "open")
    return {"opened": FOLDERS[key]}
