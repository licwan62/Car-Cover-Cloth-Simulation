"""Durable local queue. Job records double as reproducible input manifests."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUNS = ROOT / "output/simulation/automation"
LOCK = threading.RLock()
VIEWS = ["left", "right", "front", "rear", "front-left", "rear-right", "overlay", "six"]


def blender():
    path = (
        os.getenv("BLENDER_EXE")
        or shutil.which("blender")
        or next(
            iter(
                sorted(
                    Path("C:/Program Files/Blender Foundation").glob(
                        "Blender */blender.exe"
                    ),
                    reverse=True,
                )
            ),
            None,
        )
    )
    if not path or not Path(path).is_file():
        raise ValueError("找不到 Blender，请设置 BLENDER_EXE")
    return str(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(job, **changes):
    with LOCK:
        job.update(changes)
        dest = RUNS / job["id"] / "task.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(dest)
        if job["state"] == "queued":
            (dest.parent / "input.json").write_text(
                json.dumps(job, ensure_ascii=False), encoding="utf8"
            )


def history():
    with LOCK:
        return sorted(
            [read(p) for p in RUNS.glob("*/task.json")],
            key=lambda j: (j["created"], j["id"]),
            reverse=True,
        )


def fingerprint(item, folder):
    path = (ROOT / item["file"]).resolve()
    if folder == "blender/collection" and item.get("asset_id"):
        folder = "blender/vehicle-library"
        if (
            path.parent.name != item["asset_id"]
            or item["id"] != item["asset_id"]
            or path.suffix != ".blend"
        ):
            raise ValueError("单车 ID 或文件不一致")
    if not path.is_relative_to((ROOT / folder).resolve()) or not path.is_file():
        raise ValueError("文件缺失或路径无效，请刷新索引")
    if folder.startswith("SVG"):
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if item.get("sha256") and item["sha256"] != sha:
            raise ValueError("版型已更新，请刷新索引")
        return sha
    if folder == "blender/vehicle-library":
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != item.get("file_sha256"):
                raise ValueError("单车文件已更新，请刷新索引")
    stamp = [path.stat().st_size, path.stat().st_mtime_ns]
    if item.get("library_stamp") and list(map(int, item["library_stamp"])) != stamp:
        raise ValueError("车辆库有变动，请刷新索引")
    return stamp


def plan(cat, model_ids, pattern_ids):
    if not model_ids or len(model_ids) * max(1, len(pattern_ids)) > 200:
        raise ValueError("每批请选择 1–200 个组合")
    models = {m["id"]: m for m in cat["models"]}
    patterns = {p["id"]: p for p in cat["patterns"]}
    tasks = []
    for mid in dict.fromkeys(model_ids):
        m = models[mid]
        if m.get("identity_conflict"):
            raise ValueError(m["name"] + " 车型与网格冲突，已暂停套车。" + m.get("review_note", ""))
        if not pattern_ids and (
            m["pattern_status"] not in ("automatic", "confirmed")
            or not m.get("pattern_id")
        ):
            raise ValueError(m["name"] + " 没有唯一可用版型，请手动指定试套版型")
        vehicle_stamp = fingerprint(m, "blender/collection")
        for pid in dict.fromkeys(
            pattern_ids or m.get("pattern_ids") or [m["pattern_id"]]
        ):
            p = patterns[pid]
            if not p.get("valid"):
                raise ValueError(p["name"] + " 未通过版型预检")
            stamp = datetime.now().astimezone()
            tasks.append(
                {
                    "id": stamp.strftime("%Y%m%d-%H%M%S-%f-") + uuid.uuid4().hex[:6],
                    "created": stamp.isoformat(timespec="seconds"),
                    "state": "queued",
                    "mode": "trial" if pattern_ids else "matched",
                    "model": {
                        k: v for k, v in m.items() if not k.endswith("_candidates")
                    },
                    "pattern": p,
                    "a0": cat.get("sources", {}).get("a0"),
                    "indexed_at": cat.get("scanned_at"),
                    "library": vehicle_stamp,
                    "svg": fingerprint(p, "SVG/缝纫版型"),
                }
            )
    if len(tasks) > 200:
        raise ValueError("单批限 200 个组合")
    return tasks


def execute(job):
    d = RUNS / job["id"]
    if (
        fingerprint(job["model"], "blender/collection") != job["library"]
        or fingerprint(job["pattern"], "SVG/缝纫版型") != job["svg"]
    ):
        raise ValueError("排队期间输入已变化，请刷新后重新提交")
    with (d / "run.log").open("wb") as log:
        for state, cmd in [
            (
                "running",
                [
                    blender(),
                    "-b",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "-P",
                    str(HERE / "simulate.py"),
                    "--",
                    str(d),
                ],
            ),
            ("rendering", [sys.executable, str(HERE / "render_fit.py")]),
        ]:
            save(job, state=state)
            rc = subprocess.run(
                cmd,
                cwd=d,
                check=False,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=3600,
                env={**os.environ, "PYTHONUTF8": "1"},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).returncode
            if rc:
                tail = (
                    (d / "run.log")
                    .read_text(encoding="utf8", errors="replace")
                    .splitlines()
                )
                msg = next(
                    (
                        s
                        for s in reversed(tail)
                        if "Error:" in s and "script failed" not in s
                    ),
                    f"进程退出码 {rc}",
                )
                raise ValueError(msg[:300])
    for file in ["result.blend", "metrics.json", *[v + ".png" for v in VIEWS]]:
        if not (d / file).stat().st_size:
            raise ValueError("输出不完整 " + file)
    job["atlas301"] = (d / "301.svg").is_file()
    save(job, state="done", metrics=read(d / "metrics.json"))


def worker():
    while True:
        with LOCK:
            job = next((j for j in reversed(history()) if j["state"] == "queued"), None)
            if job:
                save(job, state="running")
        if not job:
            threading.Event().wait(1.5)
            continue
        try:
            execute(job)
        except Exception as exc:  # noqa: BLE001 - keep the worker alive after a failed job
            save(job, state="failed", error=str(exc))
