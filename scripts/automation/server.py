"""Loopback workbench for a single local Simulator installation."""

import json
import mimetypes
import shutil
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import batch
import catalog
import sketchfab_import
from folders import open_folder, open_model_folder

WEB = batch.ROOT / "web/automation"
HOST = "127.0.0.1:8765"
URL = "http://" + HOST
MUTEX = threading.Lock()
STATUS = {"busy": False, "error": ""}


def refresh(request=None):
    try:
        with MUTEX:
            if request:
                if catalog.load_catalog()["market"] != "US":
                    raise ValueError("当前只支持 US 模型导入")
                STATUS["imported"] = sketchfab_import.add(
                    request["url"],
                    request["vehicle_id"],
                    request["year"],
                    request.get("reverse", False),
                )
            catalog.refresh(blender=batch.blender())
    except Exception as e:  # noqa: BLE001 - report errors at the local API boundary
        STATUS["error"] = str(e)
    finally:
        STATUS["busy"] = False


def start_scan(request=None):
    if not STATUS["busy"]:
        STATUS.update(busy=True, error="", imported="")
        threading.Thread(target=refresh, args=(request,), daemon=True).start()


def action(route, data):
    if route == "/model-folder":
        return open_model_folder(data.get("model"), catalog.load_catalog()["models"])
    if route == "/folder":
        return open_folder(data.get("key"))
    with batch.LOCK:
        if route == "/scan":
            start_scan()
            return {}
        if route == "/cancel":
            job = next(j for j in batch.history() if j["id"] == data["id"])
            if job["state"] != "queued":
                raise ValueError("任务已经启动")
            batch.save(job, state="cancelled")
            return {}
        if STATUS["busy"]:
            raise ValueError("索引刷新中")
        if route == "/import":
            sketchfab_import.uid_from_url(data["url"])
            start_scan(data)
            return {}
        if route == "/confirm":
            with MUTEX:
                catalog.confirm(
                    data["model"],
                    **{
                        k: data[k]
                        for k in (
                            "pattern_id",
                            "vehicle_id",
                            "pattern_ids",
                            "drawing_ids",
                        )
                        if k in data
                    },
                )
            return {}
        if route == "/run":
            batch.blender()
            snapshot = catalog.load_catalog()
            if not data["patterns"]:
                _, _, current = catalog.read_reference(catalog.CARS, snapshot["market"])
                if current["tables"] != snapshot["sources"]["a0"]["tables"]:
                    raise ValueError("A0 数据已经更新，请先刷新索引")
            jobs = batch.plan(snapshot, data["models"], data["patterns"])
            for j in jobs:
                batch.save(j, reverse=bool(data.get("reverse")))
            return {"count": len(jobs)}
    raise ValueError("无此操作")


def all_jobs():
    records = batch.history()
    for path in batch.RUNS.glob("*/job.json"):
        legacy = batch.read(path)
        if legacy["state"] == "done":
            records.append(legacy)
    for item in records:
        item["atlas301"] = (batch.RUNS / item["id"] / "301.svg").is_file()
    return sorted(
        records, key=lambda j: j["id"] if j["id"][0].isdigit() else "", reverse=True
    )


class Handler(BaseHTTPRequestHandler):
    def reply(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        if (
            self.headers.get("Host") != HOST
            or self.headers.get("Origin") != URL
            or self.headers.get_content_type() != "application/json"
        ):
            return self.send_error(403)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size < 100000:
                raise ValueError("请求长度错误")
            self.reply(action(self.path, json.loads(self.rfile.read(size))))
        except Exception as e:  # noqa: BLE001 - report errors at the local API boundary
            self.reply({"error": str(e) or "记录已更新，请刷新页面"}, 400)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        path = urlsplit(self.path).path
        if path == "/jobs":
            return self.reply(dict(jobs=all_jobs(), folders=True, **STATUS))
        if path == "/catalog":
            try:
                return self.reply(catalog.load_catalog())
            except FileNotFoundError:
                return self.reply({"models": [], "patterns": [], "issues": []})
            except Exception as e:  # noqa: BLE001 - report errors at the local API boundary
                return self.reply({"error": str(e)}, 400)
        if path == "/specs":
            vehicles, _, _ = catalog.read_reference(catalog.CARS, "US")
            return self.reply(list(vehicles))
        if path.startswith("/vehicle/"):
            parts = path.split("/")
            if (
                len(parts) != 4
                or not catalog.vehicle_library.ID.fullmatch(parts[2])
                or parts[3] not in {"side.webp", "rear.png", "model.blend"}
            ):
                return self.send_error(404)
            mid = parts[2]
            folder = batch.ROOT / catalog.vehicle_library.LIBRARY / mid
            file = folder / parts[3]
            if parts[3] == "model.blend":
                model = next(
                    (
                        m
                        for m in catalog.load_catalog()["models"]
                        if m.get("asset_id") == mid
                    ),
                    None,
                )
                if not model:
                    return self.send_error(404)
                file = batch.ROOT / model["file"]
                if (
                    file.resolve().parent != folder.resolve()
                    or catalog.vehicle_library.sha(file) != model["file_sha256"]
                ):
                    return self.send_error(409)
            if (
                folder.is_symlink()
                or file.is_symlink()
                or not file.resolve().is_relative_to(
                    (batch.ROOT / catalog.vehicle_library.LIBRARY).resolve()
                )
            ):
                return self.send_error(403)
        elif path.startswith("/asset/"):
            key = path.split("/")[-1]
            data = catalog.load_catalog()
            item = next(
                (p for p in data.get("drawings", []) if p["id"] == key and p["area"]),
                None,
            )
            if item:
                base = catalog.registry.pdf_base(catalog.CARS, batch.ROOT, item["area"])
                file = (base / item["relative"]).resolve()
                if (
                    not file.is_relative_to(base.resolve())
                    or not file.is_file()
                    or catalog.registry.digest(file) != item["pdf_sha256"]
                ):
                    return self.send_error(409)
            else:
                item = next((p for p in data["patterns"] if p["id"] == key), None)
                if not item:
                    return self.send_error(404)
                file = (batch.ROOT / item["file"]).resolve()
                if (
                    not file.is_relative_to((batch.ROOT / "SVG/缝纫版型").resolve())
                    or not file.is_file()
                    or catalog.registry.digest(file) != item["sha256"]
                ):
                    return self.send_error(409)
        elif path in ("/", "/app.js", "/style.css"):
            file = WEB / (path[1:] or "index.html")
        else:
            parts = path.split("/")
            if (
                len(parts) != 4
                or parts[1] != "files"
                or parts[3]
                not in [
                    "result.blend",
                    "run.log",
                    "job.json",
                    "task.json",
                    "301.svg",
                    "301.log",
                    "metrics.json",
                    *[v + ".png" for v in batch.VIEWS],
                ]
            ):
                return self.send_error(404)
            if not any(j["id"] == parts[2] for j in all_jobs()):
                return self.send_error(404)
            file = batch.RUNS / parts[2] / parts[3]
        if not file.is_file():
            return self.send_error(404)
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "text/plain;charset=utf-8"
            if file.suffix == ".log"
            else mimetypes.guess_type(file.name)[0] or "application/octet-stream",
        )
        self.send_header("Content-Length", str(file.stat().st_size))
        self.send_header("Cache-Control", "no-cache")
        if file.suffix == ".blend":
            from urllib.parse import quote

            self.send_header(
                "Content-Disposition",
                "attachment; filename*=UTF-8''" + quote(file.name),
            )
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        if file.suffix == ".svg":
            self.send_header(
                "Content-Security-Policy",
                "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'",
            )
        self.end_headers()
        with file.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)


if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    except OSError:
        from urllib.request import urlopen

        if "jobs" not in json.load(urlopen(URL + "/jobs", timeout=2)):
            raise
        webbrowser.open(URL)
        sys.exit(0)
    for job in batch.history():
        if job["state"] in ("running", "rendering"):
            batch.save(job, state="failed", error="上次服务中断，请重新提交")
    if not (batch.ROOT / "output/automation/catalog.json").exists():
        start_scan()
    threading.Thread(target=batch.worker, daemon=True).start()
    print(URL, flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(URL)
    server.serve_forever()
