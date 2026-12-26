"""Read-only comparison of Qsync folders on two PCs or against a NAS sha256sum listing."""
import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from check_qsync import ROOT, digest


def inventory():
    ai = ROOT / "AI"
    legacy = ROOT / "illustrator"
    if not ai.is_dir():
        ai = legacy
    elif legacy.is_dir() and not ai.samefile(legacy) and any(legacy.rglob("*.ai")):
        raise ValueError("AI 和 illustrator 各有独立文件，请先核对配对")
    for name, base in [("illustrator", ai), ("blender", ROOT / "blender")]:
        if not base.is_dir():
            raise FileNotFoundError(base)
        for folder, dirs, files in os.walk(base, onerror=fail):
            dirs[:] = sorted(d for d in dirs if d not in {".qsyncclient", ".@__thumb"})
            for f in sorted(files):
                path = Path(folder) / f
                if f.lower() in {"desktop.ini", "thumbs.db", ".ds_store"}:
                    continue
                yield name + "/" + path.relative_to(base).as_posix(), path


def fail(error):
    raise error


def nas_listing(target):
    command = (
        'cd "/share/Projects/Car Cover Cloth Simulation" && '
        'find illustrator blender -type f ! -path "*/.qsyncclient/*" '
        '! -path "*/@Recently-Snapshot/*" ! -path "*/.@__thumb/*" '
        '-print0 | xargs -0 sha256sum'
    )
    with target.open("xb") as out:
        subprocess.run(["ssh", "-o", "BatchMode=yes", "qnap-nas", command],
                       stdout=out, check=True)


def read(path):
    data = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        sha, name = line.split("  ", 1)
        if len(sha) != 64 or name in data:
            raise ValueError(line)
        int(sha, 16)
        if name.split("/")[-1].lower() not in {"desktop.ini", "thumbs.db", ".ds_store"}:
            data[name] = sha
    for folder, ext in [("illustrator/", ".ai"), ("blender/", ".blend")]:
        if not any(n.startswith(folder) and n.lower().endswith(ext) for n in data):
            raise ValueError(f"清单缺少 {folder} 下的 {ext}")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("local", type=Path, help="本机新清单路径")
    parser.add_argument("peer", type=Path, nargs="?", help="对端清单路径")
    parser.add_argument("--reuse", action="store_true", help="只比较两份已有清单")
    parser.add_argument("--nas", action="store_true", help="通过已配置的 qnap-nas SSH 别名只读核对")
    args = parser.parse_args()
    if args.nas:
        if args.peer or args.reuse:
            parser.error("--nas 需要新清单，不接受对端文件或 --reuse")
        args.peer = args.local.with_name(args.local.name + ".nas")
    if args.reuse and not args.peer:
        parser.error("--reuse 需要两份清单")
    if not args.reuse:
        args.local.parent.mkdir(parents=True, exist_ok=True)
        if args.local.exists() or (args.nas and args.peer.exists()):
            parser.error("清单已存在，请换一个文件名")
        with tempfile.TemporaryDirectory(dir=args.local.parent) as tmp:
            work = Path(tmp) / "local"
            with work.open("x", encoding="utf-8", newline="\n") as out:
                for name, path in inventory():
                    print(digest(path), name, sep="  ", file=out)
            read(work)
            work.rename(args.local)
            if args.nas:
                remote = Path(tmp) / "nas"
                nas_listing(remote)
                read(remote)
                remote.rename(args.peer)
    local = read(args.local)
    print("本机", len(local))
    if not args.peer:
        return 0
    peer = read(args.peer)
    diff = {n for n in local.keys() & peer.keys() if local[n] != peer[n]}
    for label, names in [("仅本机", local.keys()-peer.keys()), ("仅对端", peer.keys()-local.keys()), ("内容不同", diff)]:
        for name in sorted(names):
            print(label, name)
    print(f"相同 {len(local.keys() & peer.keys())-len(diff)}，仅本机 {len(local.keys()-peer.keys())}，仅对端 {len(peer.keys()-local.keys())}，内容不同 {len(diff)}")
    return int(local != peer)


if __name__ == "__main__":
    raise SystemExit(main())
