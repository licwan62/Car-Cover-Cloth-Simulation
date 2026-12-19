"""Snapshot or check source assets outside Git. Python 3.11+."""
import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "doc/qsync.sha256"


def assets():
    for folder in ("AI", "blender"):
        for file in sorted((ROOT / folder).rglob("*")):
            relative = file.relative_to(ROOT)
            if ".qsyncclient" in relative.parts or file.name.startswith("."):
                continue
            if file.name.lower() in {"desktop.ini", "thumbs.db"} or not file.is_file():
                continue
            attachment = relative.parts[:2] in {
                ("blender", "textures"), ("blender", "vehicle-library"),
                ("blender", "vehicle-sources"),
            } and file.suffix.lower() not in {".blend1", ".blend2", ".tmp", ".log"}
            if attachment or file.suffix.lower() in {".ai", ".blend"}:
                yield file.relative_to(ROOT).as_posix(), file


def digest(path):
    before = path.stat()
    with path.open("rb") as stream:
        result = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError(f"文件在校验期间有变化，请重试 {path}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", action="store_true", help="在源设备更新交接清单")
    args = parser.parse_args()
    paths = dict(assets())
    if args.snapshot:
        for directory, ext in (("AI/", ".ai"), ("blender/", ".blend")):
            if not any(p.startswith(directory) and p.lower().endswith(ext) for p in paths):
                parser.error(f"{directory} 缺少 {ext} 文件，拒绝生成空清单")
        data = "".join(f"{digest(file)}  {name}\n" for name, file in paths.items())
        MANIFEST.write_text(data, encoding="utf-8", newline="\n")
        print(f"已记录 {len(paths)} 个源文件")
        return 0

    expected = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        sha, name = line.split("  ", 1)
        expected[name] = sha
    if not expected:
        parser.error("清单为空")
    missing = expected.keys() - paths.keys()
    extra = paths.keys() - expected.keys()
    changed = [name for name, file in paths.items()
               if name in expected and digest(file) != expected[name]]
    for label, names in (("缺失", missing), ("新增", extra), ("不同", changed)):
        for name in sorted(names):
            print(label, name)
    print(f"清单 {len(expected)}，缺失 {len(missing)}，新增 {len(extra)}，内容不同 {len(changed)}")
    return int(bool(missing or extra or changed))


if __name__ == "__main__":
    raise SystemExit(main())
