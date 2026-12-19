"""Manual updates for the lightweight portable Blender add-on only."""

import hashlib
import io
import json
import queue
import shutil
import tempfile
import threading
import urllib.request
from pathlib import Path
from zipfile import ZipFile

import bpy

BASE = "https://raw.githubusercontent.com/licwan62/Car-Cover-Cloth-Simulation/refs/heads/codex/blender-addon/"
ROOT = Path(__file__).resolve().parent
LIMIT = 8 * 1024 * 1024
running = False
pending = False


def fetch(name, limit):
    with urllib.request.urlopen(BASE + name, timeout=15) as response:
        if not response.geturl().startswith(BASE):
            raise ValueError("下载地址异常")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("更新文件超出大小限制")
        return data


def download(current, results):
    try:
        meta = json.loads(fetch("latest.json", 4096))
        version = tuple(meta["version"])
        if len(version) != 3 or any(type(n) is not int or n < 0 for n in version):
            raise ValueError("版本号无效")
        if version <= current:
            results.put(None)
            return
        data = fetch("CarCover-Tools.zip", LIMIT)
        if hashlib.sha256(data).hexdigest() != meta["sha256"]:
            raise ValueError("下载校验未通过，请稍后重试")
        results.put((version, data))
    except Exception as exc:  # noqa: BLE001 - show download or installation errors in Blender
        results.put(str(exc))


def install(data, root):
    if (root / "blender").exists():
        raise ValueError("随包车辆库受保护，已停止更新")
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".cc-stage-") as tmp:
        stage = Path(tmp) / "new"
        backup = Path(tmp) / "old"
        stage.mkdir()
        backup.mkdir()
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("解压大小超限")
            for info in archive.infolist():
                parts = info.filename.split("/")
                if (
                    parts[0] != root.name
                    or len(parts) < 2
                    or any(
                        not s
                        or s in {".", ".."}
                        or "\\" in s
                        or ":" in s
                        or s.endswith((" ", "."))
                        for s in parts
                    )
                    or parts[1]
                    not in {"__init__.py", "updater.py", "config", "scripts"}
                    or not info.filename.endswith((".py", ".json"))
                ):
                    raise ValueError("更新包路径异常")
                target = stage.joinpath(*parts[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                content = archive.read(info)
                if target.suffix == ".py":
                    compile(content, str(target), "exec")
                else:
                    json.loads(content)
                target.write_bytes(content)
        for name in (
            "__init__.py",
            "updater.py",
            "scripts/startup/car_cover_tools.py",
            "scripts/modules/cc_vehicle_panel.py",
            "config/simulation.json",
        ):
            if not (stage / name).is_file():
                raise ValueError("更新包不完整")
        # Keep user-created files and library directories untouched.
        changed = []
        try:
            for path in sorted(stage.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(stage)
                dest = root / rel
                if dest.resolve() != dest:
                    raise ValueError("不支持重定向文件")
                dest.parent.mkdir(parents=True, exist_ok=True)
                saved = backup / rel
                if dest.exists():
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, saved)
                path.replace(dest)
                changed.append(rel)
        except Exception:
            for rel in reversed(changed):
                if (backup / rel).exists():
                    (backup / rel).replace(root / rel)
                else:
                    (root / rel).unlink()
            raise


class CC_OT_update_suite(bpy.types.Operator):
    bl_idname = "cc.update_suite"
    bl_label = "检查并更新车衣工具"
    bl_description = "从 GitHub 获取轻量版更新，安装后请重启 Blender"

    @classmethod
    def poll(cls, context):
        return not running and not pending

    def execute(self, context):
        global running
        if not bpy.app.online_access:
            self.report({"ERROR"}, "请先在偏好设置的系统选项中允许在线访问")
            return {"CANCELLED"}
        from . import bl_info

        self.results = queue.Queue()
        self.timer = context.window_manager.event_timer_add(0.3, window=context.window)
        context.window_manager.modal_handler_add(self)
        running = True
        threading.Thread(
            target=download, args=(bl_info["version"], self.results), daemon=True
        ).start()
        self.report({"INFO"}, "正在检查 GitHub 更新…")
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        global running
        context.window_manager.event_timer_remove(self.timer)
        running = False

    def modal(self, context, event):
        global pending
        if event.type == "ESC":
            self.cancel(context)
            return {"CANCELLED"}
        if event.type != "TIMER" or self.results.empty():
            return {"PASS_THROUGH"}
        self.cancel(context)
        result = self.results.get()
        if result is None:
            self.report({"INFO"}, "已是最新版本")
        elif isinstance(result, str):
            self.report({"ERROR"}, "检查失败 · " + result)
            return {"CANCELLED"}
        else:
            version, data = result
            try:
                install(data, ROOT)
            except Exception as exc:  # noqa: BLE001 - show download or installation errors in Blender
                self.report({"ERROR"}, f"更新失败 · {exc}")
                return {"CANCELLED"}
            pending = True
            self.report(
                {"INFO"},
                "已安装 " + ".".join(map(str, version)) + "，请保存工作并重启 Blender",
            )
        return {"FINISHED"}


def draw(self, context):
    from . import bl_info

    version = ".".join(map(str, bl_info["version"]))
    self.layout.separator()
    text = (
        "请重启 Blender 完成更新"
        if pending
        else "正在检查更新…"
        if running
        else f"检查并更新 · v{version}"
    )
    self.layout.operator("cc.update_suite", text=text, icon="FILE_REFRESH")
