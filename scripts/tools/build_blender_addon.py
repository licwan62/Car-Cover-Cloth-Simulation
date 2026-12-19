"""Build installable Blender add-ons from this checkout without editing the library."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/blender-addon"
PACKAGE = "car_cover_suite/"
LIB = ROOT / "blender/vehicle-library"


def build(full):
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / ("CarCover-Full.zip" if full else "CarCover-Tools.zip")
    temp = dest.with_suffix(".zip.tmp")
    try:
        with ZipFile(temp, "w", compression=ZIP_STORED) as archive:
            archive.write(
                ROOT / "scripts/tools/portable_blender_addon.py",
                PACKAGE + "__init__.py",
            )
            archive.write(
                ROOT / "scripts/tools/blender_updater.py",
                PACKAGE + "updater.py",
                compress_type=ZIP_DEFLATED,
            )
            for folder in ("scripts", "scripts/startup", "scripts/modules"):
                archive.writestr(PACKAGE + folder + "/__init__.py", "")
            files = [
                ROOT / "scripts/startup/car_cover_tools.py",
                ROOT / "scripts/modules/cc_vehicle_panel.py",
                ROOT / "scripts/modules/project_config.py",
                ROOT / "scripts/modules/seam_naming.py",
                ROOT / "config/cloth/oxford_210d.json",
                ROOT / "config/simulation.json",
                ROOT / "config/fit_thresholds.json",
                *sorted((ROOT / "scripts/blender").rglob("*.py")),
            ]
            for path in files:
                archive.write(
                    path,
                    PACKAGE + path.relative_to(ROOT).as_posix(),
                    compress_type=ZIP_DEFLATED,
                )
            if full:
                add_library(archive)
        temp.replace(dest)
        print(dest, dest.stat().st_size, flush=True)
    finally:
        temp.unlink(missing_ok=True)


def add_library(archive):
    def store(path):
        if path.resolve() != path or not path.is_file():
            raise ValueError(path)
        archive.write(
            path, PACKAGE + path.relative_to(ROOT).as_posix(), compress_type=ZIP_STORED
        )

    store(LIB / "library.json")
    folders = sorted(LIB.glob("m-*"))
    if not folders:
        raise ValueError("未找到单车库")
    for folder in folders:
        manifest = folder / "asset.json"
        asset = json.loads(manifest.read_bytes())
        path = folder / asset["mesh"]["file"]
        if (
            asset["id"] != folder.name
            or path.parent != folder
            or path.suffix != ".blend"
            or path.resolve() != path
        ):
            raise ValueError(folder)
        with path.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != asset["file_sha256"]:
                raise ValueError(f"单车校验失败 {path}")
            src.seek(0)
            with archive.open(
                PACKAGE + path.relative_to(ROOT).as_posix(), "w", force_zip64=True
            ) as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        store(manifest)
        for name in ("side.webp", "rear.png"):
            if (folder / name).exists():
                store(folder / name)
    print(len(folders), "vehicles")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools-only", action="store_true")
    args = parser.parse_args()
    build(False)
    if not args.tools_only:
        build(True)
