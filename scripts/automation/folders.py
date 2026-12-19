"""Open only known Simulator directories in the interactive Windows session."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = {
    "models": "blender/vehicle-library",
    "patterns": "SVG/缝纫版型",
    "pdf": "PDF",
    "ai": "AI",
}


def open_folder(key, root=ROOT):
    if not isinstance(key, str) or key not in FOLDERS:
        raise ValueError("未知的资料目录")
    path = (root / FOLDERS[key]).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_dir():
        raise ValueError("本地资料目录不可用")
    os.startfile(str(path), "open")
    return {"opened": FOLDERS[key]}
