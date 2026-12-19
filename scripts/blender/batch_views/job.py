"""One headless Blender at a time. No bpy access or threads in the supervisor."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

WORKER = Path(__file__).with_name("worker.py").resolve()
VIEWS = ("LEFT", "FRONT", "RIGHT", "REAR", "LEFT_FRONT_HIGH", "RIGHT_REAR_LOW")


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # On Windows the supervisor or an external reader can briefly hold the
    # destination open without delete sharing.
    for attempt in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 19:
                raise
            time.sleep(0.025)


def folder_name(item):
    parts = [item["cloth"], item["vehicle"] or "仅布料"]
    if item.get("shared"):
        parts.append(item["scene"])
    raw = "_".join(parts)
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip().rstrip(" .")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", safe.split(".")[0], re.IGNORECASE):
        safe = "_" + safe
    # Leave room for the hash, frame suffix and ZIP extension.
    if len(safe.encode("utf-8")) > 200 or len(safe) > 110:
        chunks = [re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", p) for p in parts]
        limit = 190 // len(parts)
        safe = "_".join(p[:110 // len(parts)].encode("utf-8")[:limit].decode("utf-8", "ignore")
                        for p in chunks)
    if safe != raw:
        safe += "_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
    frame = f'第{item["frame"]}帧'
    if item.get("subframe"):
        frame += f'+{item["subframe"]}'
    return f"{safe}_{frame}"


def output_path(root, item, options):
    suffix = ".zip" if options.get("zip_output", True) else ""
    return root / (folder_name(item) + suffix)


def existing_output(target, *, zip_output):
    if target.is_symlink() or getattr(target, "is_junction", lambda: False)():
        raise ValueError("目标为链接，请更换输出位置")
    if not target.exists():
        return False
    if not (target.is_file() if zip_output else target.is_dir()):
        raise ValueError("同名输出已存在，类型与所选格式不符")
    return True


def publish(stage, target, previous, mode):
    """The old bundle remains available if either rendering or installation fails."""
    if existing_output(target, zip_output=stage.is_file()):
        if mode == "SKIP":
            return "skipped"
        previous.parent.mkdir(exist_ok=True)
        target.rename(previous)
        try:
            stage.rename(target)
        except OSError:
            previous.rename(target)
            raise
    else:
        stage.rename(target)
    return "success"


def lock_output(path):
    """An OS lock is released even if the supervising Blender crashes."""
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError("此输出目录已有批次在运行或无法锁定，请另选目录") from exc
    return handle


class Batch:
    def __init__(self, root, items, options, binary, resolve):
        if not items or options["mode"] not in {"REPLACE", "SKIP"}:
            raise ValueError("请勾选布料并指定处理方式")
        self.root, self.items, self.options = root, items, options
        self.zip_output = options.get("zip_output", True)
        self.binary, self.resolve = binary, resolve
        self.index = 0
        self.seen = set()
        self.process = self.work = None
        self.cancelled = self.finished = False
        self.error = ""
        self.status = "等待处理"
        self.view = 0
        self.started = time.monotonic()
        for item in items:
            item["state"] = "pending"
        logs = root / ".cc_batch"
        logs.mkdir(parents=True, exist_ok=True)
        self.lock = lock_output(logs / "batch.lock")
        try:
            self.report = logs / datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
            self.report.mkdir()
            self.save()
        except Exception:
            self.lock.close()
            raise

    @property
    def counts(self):
        return Counter(item["state"] for item in self.items)

    @property
    def factor(self):
        return (self.index + max(0, self.view - 1) / 6) / len(self.items)

    def save(self):
        write_json(self.report / "progress.json", {
            "status": self.status, "error": self.error, "finished": self.finished,
            "processed": self.index, "total": len(self.items), "counts": self.counts,
            "elapsed_seconds": round(time.monotonic() - self.started, 1),
            "options": self.options, "items": self.items,
        })

    def launch(self, item):
        item["state"] = "running"
        self.started_item = time.monotonic()
        self.status = "准备跨帧快照" if item.get("seek") else "提取当前帧"
        self.save()
        with self.resolve(item) as freeze:
            # Geometry-based matches can change when the animation moves.
            if not item.get("seek") or item["match"] == "车衣绑定":
                target = self.destination(item)
                if self.options["mode"] == "SKIP" and existing_output(target, zip_output=self.zip_output):
                    return self.complete("skipped")
            self.work = Path(tempfile.mkdtemp(prefix=".six-", dir=self.report))
            inputs = freeze(self.report / "frames.blend" if item.get("seek") else self.work / "meshes.blend")
        write_json(self.work / "request.json", dict(inputs, item=item, options=self.options, root=str(self.root)))
        item["log"] = f"{self.index + 1:04d}.log"
        env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
                   PYTHONIOENCODING="utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        with (self.report / item["log"]).open("wb") as log:
            self.process = subprocess.Popen(
                [self.binary, "--background", "--factory-startup", "--disable-autoexec",
                 "-t", "2", "--python-exit-code", "1", "--python", str(WORKER), "--", str(self.work)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                env=env, creationflags=flags)
        self.launched = time.monotonic()
        self.status = "启动后台 Blender"
        self.save()

    def destination(self, item):
        folder = folder_name(item)
        if folder != item.get("folder"):
            if folder.casefold() in self.seen:
                raise ValueError("本批次存在同名目录，已保护先前结果")
            self.seen.add(folder.casefold())
            item["folder"] = folder
        target = output_path(self.root, item, self.options)
        item["output"] = target.name
        return target

    def poll(self, item):
        code = self.process.poll()
        if code is None and time.monotonic() - self.launched > self.options["timeout"] * 60:
            self.stop_worker()
            raise RuntimeError(f"单件后台超时（{self.options['timeout']} 分钟）")
        status = self.work / "status.json"
        info = json.loads(status.read_text(encoding="utf-8")) if status.is_file() else {}
        if code is None:
            if info and info["status"] != self.status:
                self.status, self.view = info["status"], info["view"]
                self.save()
            return
        self.process = None
        if code or not (info.get("verified") or info.get("skipped")):
            raise RuntimeError(info.get("error") or f"后台异常退出（{code}），详见 {item['log']}")
        if "match" in info:
            item.update(match=info["match"], vehicle=info["vehicle"])
        target = self.destination(item)
        if info.get("skipped"):
            return self.complete("skipped")
        stage = self.work / ("output.zip" if self.zip_output else "output")
        if not (stage.is_file() if self.zip_output else stage.is_dir()):
            raise RuntimeError("后台未生成已校验的输出")
        backup = self.report / "previous" / f"{self.index + 1:04d}_{target.name}"
        result = publish(stage, target, backup, self.options["mode"])
        if backup.exists():
            item["backup"] = str(backup)
        self.complete(result)

    def stop_worker(self):
        if self.process:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=5)
            self.process = None

    def complete(self, state, error=""):
        item = self.items[self.index]
        item.update(state=state, seconds=round(time.monotonic() - self.started_item, 1))
        if error:
            item["error"] = error
        if self.work:
            try:
                shutil.rmtree(self.work)
            except OSError as exc:
                item["cleanup_warning"] = str(exc)
            self.work = None
        self.view = 0
        self.index += 1
        self.status = "准备下一件"

    def finish(self, error=""):
        self.finished = True
        self.error = error
        self.status = "批次中断" if error else ("已取消" if self.cancelled else "处理结束")
        try:
            self.stop_worker()
            if self.work:
                shutil.rmtree(self.work, ignore_errors=True)
            for filename in ("saving.blend", "frames.blend", "saving.blend1"):
                (self.report / filename).unlink(missing_ok=True)
            for item in self.items[self.index:]:
                item["state"] = "cancelled" if self.cancelled else "interrupted"
            self.save()
        except (OSError, subprocess.SubprocessError) as exc:
            self.error = f"{error} {exc}".strip()
        finally:
            self.lock.close()

    def tick(self):
        """Called by a Blender app timer. Never wait for normal renders in the UI."""
        if self.finished:
            return
        if self.cancelled:
            return self.finish()
        try:
            item = self.items[self.index]
            try:
                if self.process is None:
                    self.launch(item)
                else:
                    self.poll(item)
            except Exception as exc:  # noqa: BLE001 - isolate each Blender/RNA failure
                self.stop_worker()
                self.complete("failed", str(exc) or type(exc).__name__)
            if self.index == len(self.items):
                self.finish()
            elif self.process is None:
                self.save()
        except Exception as exc:  # noqa: BLE001 - release the OS lock even on a timer error
            self.finish(str(exc))
