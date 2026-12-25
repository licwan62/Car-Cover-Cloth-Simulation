import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pymupdf

SHANGHAI = timezone(timedelta(hours=8))
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LAB = ROOT / "blender/Universal Cover Lab.blend"
WORKER = ROOT / "scripts/blender/batch_views/worker.py"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def discover(day, name=None):
    name = (name or "").strip() or datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
    records = []
    for ai in sorted((ROOT / "AI/改2").glob("*_HAIL.ai")):
        size = ai.stem[:-5]
        if not re.fullmatch(r"[A-Z0-9-]+", size):
            continue
        svg = ai.with_name(ai.stem + "-成品.svg")
        sewing = ROOT / "SVG/缝纫版型" / (svg.stem + "_sewing.svg")
        sources = [ai, svg, sewing]
        if not any(
            x.exists()
            and (
                datetime.fromtimestamp(x.stat().st_mtime, SHANGHAI) - timedelta(hours=4)
            ).date()
            == day
            for x in sources
        ):
            continue
        with pymupdf.open(ai) as doc:
            matches = [
                (page.number + 1, m.groups())
                for page in doc
                for m in re.finditer(
                    r"(?<![A-Z0-9])" + re.escape(size) + r"成品\s*(\d+)×(\d+)×(\d+)",
                    page.get_text(),
                )
            ]
        if len(matches) != 1:
            raise ValueError(f"{ai.name} 无法唯一识别成品画板 {matches}")
        page, dims = matches[0]
        hashes = {x.name: sha(x) if x.is_file() else None for x in sources}
        version = hashlib.sha256(
            json.dumps(hashes, sort_keys=True).encode()
        ).hexdigest()
        code = f"HAIL-{size}-R2-{version[:20].upper()}"
        records.append(
            {
                "size": size,
                "ai": str(ai),
                "sewing": str(sewing),
                "page": page,
                "dims": dims,
                "hashes": hashes,
                "version": version,
                "code": code,
                "label": f"{name} 改2 {size} 防冰雹 {'×'.join(dims)} cm",
            }
        )
    return records


def blender(script, folder, log, scene=False):
    binary = max(
        Path("C:/Program Files/Blender Foundation").glob("Blender */blender.exe")
    )
    args = [binary, "-b", "--factory-startup", "--disable-autoexec", "-t", "2"]
    if scene:
        args.append(LAB)
    with log.open("wb") as out:
        subprocess.run(
            [*args, "--python-exit-code", "1", "-P", script, "--", folder],
            cwd=ROOT,
            stdout=out,
            stderr=subprocess.STDOUT,
            timeout=1800,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=True,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=(datetime.now(SHANGHAI) - timedelta(hours=4)).date(),
    )
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--name", help="批次名称，默认使用北京时间")
    args = parser.parse_args()
    name = (args.name or "").strip() or datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
    patterns = discover(args.date, name)
    if not patterns:
        sys.exit("该工作日没有改2正式稿更新")
    lab_hash = sha(LAB) if LAB.exists() else None
    key = hashlib.sha256(
        str(([p["version"] for p in patterns], lab_hash)).encode()
    ).hexdigest()
    folder = ROOT / "output/closeout" / str(args.date) / key[:16]
    folder.mkdir(parents=True, exist_ok=True)
    print(folder, flush=True)
    write(folder / "patterns.json", patterns)
    rows = []
    if lab_hash:
        blender(HERE / "scan.py", folder, folder / "scan.log", True)
        rows = json.loads((folder / "scan.json").read_bytes())
    for item in rows:
        print(item["cloth"], item.get("vehicle", item.get("error")), flush=True)
    if args.render or args.publish:
        render(folder, patterns, rows)
        if args.publish:
            if discover(args.date, name) != patterns or (lab_hash and sha(LAB) != lab_hash):
                sys.exit("渲染期间源文件变化，请按最新工程重跑")
            from transfer import deliver

            deliver(folder)


def package(work, item, pattern):
    status = json.loads((work / "status.json").read_bytes())
    if not status.get("verified") or status["vehicle"] != item["vehicle"]:
        raise ValueError("渲染与扫描车型不一致")
    meta = {
        "project": LAB.name,
        "scene": item["scene"],
        "cloth_object": item["cloth"],
        "vehicle_object": item["vehicle"],
        "frame": item["frame"],
        "series_hint": "HAIL",
        "size_hint": item["size"],
        "cloth_only": False,
        "pattern_id": pattern["code"],
        "materials": item["materials"],
    }
    path = work.with_suffix(".zip")
    with zipfile.ZipFile(work / "output.zip") as raw, zipfile.ZipFile(path, "w") as out:
        if len(raw.namelist()) != 7 or raw.testzip():
            raise ValueError("六视图包校验失败")
        for name in raw.namelist():
            out.writestr(
                zipfile.ZipInfo("fit/" + Path(name).name),
                raw.read(name),
                zipfile.ZIP_DEFLATED,
            )
        out.writestr(
            zipfile.ZipInfo("fit/metadata.json"),
            json.dumps(meta, ensure_ascii=False).encode(),
        )
    return {
        "file": path.name,
        "sha": sha(path),
        "size": item["size"],
        "vehicle": item["vehicle"],
        "cloth": item["cloth"],
        "eva": "CC EVA" in item["materials"],
    }


def latest_fits(rows):
    """Keep one baked object per pattern and car. Preserve scan errors for review."""
    def suffix(name):
        match = re.search(r"\.(\d{3,})$", name)
        return int(match[1]) if match else 0

    chosen = {}
    for index, row in enumerate(rows):
        if "error" in row:
            continue
        car = row["vehicle"]
        key = row["size"], re.sub(r"\.\d{3,}$", "", car).casefold()
        rank = suffix(car), suffix(row["cloth"]), index
        if key not in chosen or rank > chosen[key]:
            chosen[key] = rank
    keep = {rank[-1] for rank in chosen.values()}
    return [row for i, row in enumerate(rows) if i in keep or "error" in row]


def render(folder, patterns, rows):
    rows = latest_fits(rows)
    packages = []
    todo = []
    for p in patterns:
        svg = Path(p["ai"]).with_name(p["size"] + "_HAIL-成品.svg")
        sewing = Path(p["sewing"])
        if (
            not svg.is_file()
            or not sewing.is_file()
            or sewing.stat().st_mtime_ns < svg.stat().st_mtime_ns
        ):
            todo.append([p["size"], "成品或缝线 SVG 缺失，或缝线早于成品"])
            continue
        matched = [r for r in rows if r["size"] == p["size"]]
        if not matched:
            todo.append([p["size"], "未找到对应缝线套车"])
        for item in matched:
            if "error" in item:
                todo.append([item["cloth"], item["error"]])
                continue
            identity = [item[k] for k in ("scene", "cloth", "vehicle", "frame")]
            work = folder / (
                p["size"]
                + "-"
                + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]
            )
            work.mkdir(exist_ok=True)
            try:
                if not (work / "output.zip").exists():
                    import tempfile

                    staging = Path(tempfile.mkdtemp(dir=work))
                    write(
                        staging / "request.json",
                        {
                            "source": str(LAB),
                            "item": item,
                            "root": str(folder),
                            "options": {
                                "mode": "OVERWRITE",
                                "quality": "8",
                                "visibility": 60,
                                "zip_output": True,
                            },
                        },
                    )
                    blender(WORKER, staging, staging / "worker.log")
                    for name in ["status.json", "output.zip"]:
                        (staging / name).replace(work / name)
                packages.append(package(work, item, p))
                print("已校验", work.name, item["vehicle"], flush=True)
            except (
                ValueError,
                OSError,
                subprocess.SubprocessError,
                zipfile.BadZipFile,
                KeyError,
            ) as exc:
                todo.append([item["cloth"], str(exc)])
                print("待补", todo[-1], flush=True)
    write(
        folder / "delivery.json",
        {"patterns": patterns, "packages": packages, "pending": todo},
    )
    print("版型", len(patterns), "套车包", len(packages), "待补", todo)


if __name__ == "__main__":
    main()
