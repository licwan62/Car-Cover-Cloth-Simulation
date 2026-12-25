"""Sketchfab URL -> isolated Blender import -> validated model library."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import batch, catalog_vehicles
else:
    import batch
    import catalog_vehicles

ROOT = batch.ROOT
HERE = Path(__file__).resolve().parent


def uid_from_url(url):
    u = urlsplit(url.strip())
    if u.scheme != "https" or u.netloc.lower() not in {
        "sketchfab.com",
        "www.sketchfab.com",
    }:
        raise ValueError("请输入 Sketchfab 模型网址")
    m = re.fullmatch(r"/(?:3d-models|models)/(?:[^/]+-)?([a-fA-F0-9]{32})/?", u.path)
    if not m:
        raise ValueError("模型网址缺少 UID")
    return m[1].lower()


def run(script, *args):
    p = subprocess.run(
        [
            batch.blender(),
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "-P",
            str(HERE / script),
            "--",
            *map(str, args),
        ],
        cwd=ROOT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONUTF8": "1"},
        timeout=1200,
        check=False,
    )
    if p.returncode:
        lines = p.stdout.decode("utf8", "replace").splitlines()
        why = next(
            (
                s
                for s in reversed(lines)
                if s.startswith(("ValueError:", "RuntimeError:")) and "http" not in s
            ),
            "请检查插件登录和模型格式",
        )
        raise ValueError(why[:200])


def make_job(source, car, year, version, reverse=False):
    yr = str(year).strip()
    if not re.fullmatch(r"(19|20)\d\d", yr) or not catalog_vehicles._years_match(
        (yr, ""), car
    ):
        raise ValueError("年款与 A0 车型不符")
    if not all(car[k] for k in ("length_mm", "width_mm", "height_mm")):
        raise ValueError("目标车型缺长宽高")
    mid = (
        "m-" + hashlib.sha256(("sketchfab/" + source["uid"]).encode()).hexdigest()[:20]
    )
    name = " ".join(
        s
        for s in [
            yr,
            car["make"],
            car["model"],
            car["version"],
            car["cab"],
            car["bed"] + "ft" if car["bed"] else car["body"],
        ]
        if s
    )
    label = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name)
    if len(label.encode()) > 63:
        raise ValueError("车型名过长，需人工缩写")
    origin = {
        "id": mid,
        "name": source["title"],
        "file": "blender/vehicle-sources/" + source["uid"] + "/" + source["file"],
        "collections": [],
    }
    return {
        "id": mid,
        "spec": car,
        "a0_version": version,
        "label": label,
        "category": car["body"].lower(),
        "review": "新导入待核",
        "origins": [origin],
        "source": source,
        "options": [],
        "reverse": bool(reverse),
        "note": "由网址与指定 A0 尺寸缩放，核对侧视图、车头方向、年款和配置后保存车型。",
    }


def add(url, did, year, reverse=False, library=None):
    uid = uid_from_url(url)
    lib = library or ROOT / "blender/vehicle-library"
    if not (lib / "library.json").is_file():
        raise ValueError("单车库未就绪")
    cars, _, src = catalog_vehicles.read_reference(ROOT.parent / "all_cars_data", "US")
    if did not in cars:
        raise ValueError("请指定 US 全量表中的 DIMENSION-ID")
    spec = cars[did]
    stub = make_job({"uid": uid, "title": "", "file": ""}, spec, year, src["version"])
    dest = lib / stub["id"]
    if dest.exists():
        raise ValueError("此 Sketchfab UID 已在库中 " + stub["id"])
    path = ROOT / "blender/vehicle-sources" / uid
    if not (path / "source.json").exists():
        run("sketchfab_download.py", uid, path)
    source = json.loads((path / "source.json").read_bytes())
    if source["uid"] != uid or source["file"] != "original.glb":
        raise ValueError("请选可下载自包含 GLB 的模型，其他格式保留原件待处理")
    job = make_job(source, spec, year, src["version"], reverse)
    staging = ROOT / "output/automation"
    staging.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix="import-") as tmp:
        p = Path(tmp)
        config = p / "input.json"
        config.write_text(json.dumps(job, ensure_ascii=False), encoding="utf8")
        result = p / job["id"]
        result.mkdir()
        run("import_vehicle.py", config, result)
        meta = json.loads((result / "asset.json").read_bytes())
        for other in lib.glob("*/asset.json"):
            info = json.loads(other.read_bytes())
            if (
                info.get("source", {}).get("uid") == uid
                or info["sha256"] == meta["sha256"]
            ):
                raise ValueError("与已有模型重复 " + info["id"])
        if dest.exists():
            raise FileExistsError(dest)
        result.rename(dest)
    return job["id"]


if __name__ == "__main__":
    if __package__:
        from . import catalog
    else:
        import catalog
    print(add(*sys.argv[1:4]))
    catalog.refresh(blender=batch.blender())
