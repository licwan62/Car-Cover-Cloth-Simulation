"""Run only under the F1 service account or in the isolated local integration test."""

import base64
import json
import os
import re
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from import_delivery import command, digest, s


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def export(directory, p):
    source = directory / Path(p["ai"].replace("\\", "/")).name
    require(digest(source) == p["hashes"][source.name], "AI 校验失败")
    pdf = source.with_suffix(".pdf")
    subprocess.run(
        [
            "curl",
            "-fsS",
            "--max-time",
            "90",
            "-F",
            "format=PDF",
            "-F",
            "mode=whole",
            "-F",
            "jobs=" + json.dumps([{str(p["page"]): "finished"}]),
            "-F",
            "files=@" + str(source),
            "http://127.0.0.1:8785/export",
            "-o",
            str(pdf),
        ],
        check=True,
    )
    return pdf.read_bytes()


def drawing(p, raw):
    # Serialize number allocation across Workbench imports on the ECS host.
    if os.name == "posix":
        import fcntl
        fd = os.open(Path(s.__file__).parent, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return register(p, raw)
        finally:
            os.close(fd)
    return register(p, raw)


def register(p, raw):
    code = p["code"]
    prefix = f"HAIL-{p['size']}-R2-"
    require(code == prefix + p["version"][:20].upper(), "编号与来源不符")
    suffix = f" 改2 {p['size']} 防冰雹 {'×'.join(p['dims'])} cm"
    require(p["label"].endswith(suffix), "版型名称不符")
    with closing(s.connect()) as db:
        index = s.drawing_index(db)
        old = index.get(code)
    if not old:
        numbers = [int(m[1]) for k, v in index.items() if k.startswith(prefix)
                   and (m := re.search(r" V([0-9]+)$", v["label"]))]
        number = max(numbers, default=0) + 1
        label = f"{p['label']} V{number:03d}"
        require(len(label) <= 100, "名称超过 100 字符")
        data = {
            "action": "save",
            "code": code,
            "label": label,
            "rev": -1,
            "edition": "",
            "project": "hail",
            "length": p["dims"][0],
            "height": p["dims"][2],
            "pdf": base64.b64encode(raw).decode(),
            "reason": f"改2 V{number:03d} " + p["version"],
        }
        command("/drawings", "POST", s.change_drawing, "r2-" + code, json=data)
    with closing(s.connect()) as db:
        row = s.drawing_index(db)[code]
        require(
            not row["deleted"]
            and row.get("project") == "hail"
            and re.sub(r" V[0-9]+$", "", row.get("label", "")).endswith(suffix),
            "版型编号冲突或已删除",
        )
        original = db.execute(
            "SELECT original FROM drawing_files WHERE hash=?", (row["edition"],)
        ).fetchone()
        require(original and s.sha(s.drawing_bytes(original[0], "pdf")) == row["edition"], "图纸回读失败")
        if not old:
            require(row["edition"] == s.sha(raw), "图纸版本不符")
        version = re.search(r" V([0-9]+)$", row["label"])
        return {"pattern_id": code, "edition": row["edition"], "label": row["label"],
                "version_no": "V" + version[1] if version else None}


def ingest(directory, package, link):
    path = directory / package["file"]
    key = digest(path)
    require(key == package["sha"], "套车 ZIP 校验失败")
    job = command(
        "/imports",
        "POST",
        s.new_job,
        "r2-import-" + key,
        json={
            "files": [{"name": path.name, "size": path.stat().st_size, "sha": key}],
            "reason": link["label"],
        },
    )
    jid = job["id"]

    def read():
        with closing(s.connect()) as db:
            return s.get(db, "job", jid)

    job = read()
    if job["state"] == "上传中":
        with path.open("rb") as stream:
            stream.seek(job["offset"])
            while block := stream.read(2 * s.M):
                offset = stream.tell() - len(block)
                command(
                    f"/imports/{jid}?offset={offset}",
                    "PUT",
                    lambda: s.chunk(jid),
                    key,
                    data=block,
                )
    for _ in range(620):
        job = read()
        if job["state"] not in ("排队中", "识别中"):
            break
        time.sleep(0.5)
    require(
        job["state"] in ("待确认", "完成") and len(job["items"]) == 1,
        job.get("error", job["state"]),
    )
    item = job["items"][0]
    require(
        item.get("complete") and "SVG" in item["assets"],
        item.get("error", "六视图缺失"),
    )
    require(
        item["meta"]["vehicle_object"] == package["vehicle"]
        and item["meta"]["cloth_object"] == package["cloth"]
        and not item["meta"].get("cloth_only"),
        "车型不一致",
    )
    if not item.get("fit_id"):
        data = {
            "job": jid,
            "item": item["id"],
            "series": "HAIL",
            "size": package["size"],
            "system": "改2",
            "market": "US",
            "mode": "skip",
            "reason": key,
            "change": link["label"],
            "pattern_id": link["pattern_id"],
            "edition": link["edition"],
            "note": link["label"] + (" · EVA" if package["eva"] else " · 基础布料"),
        }
        command("", "POST", s.create_fit, "r2-fit-" + item["id"], json=data)
    with closing(s.connect()) as db:
        fit = s.get(db, "fit", read()["items"][0]["fit_id"])
        require(
            not fit["deleted"]
            and fit["pattern_id"] == link["pattern_id"]
            and fit["edition"] == link["edition"]
            and s.version(fit)["assets"] == item["assets"],
            "案例关联或文件不一致",
        )
        return dict(
            file=path.name, fit_id=fit["id"], vehicle=package["vehicle"], **link
        )


def run(directory, exporter=export):
    plan = json.loads((directory / "delivery.json").read_bytes())
    links, fits, errors = {}, [], []
    for p in plan["patterns"]:
        try:
            links[p["size"]] = drawing(p, exporter(directory, p))
        except Exception as exc:  # noqa: BLE001 - isolate per-item Blender or service errors
            errors.append([p["size"], str(exc)])
    for package in plan["packages"]:
        try:
            fits.append(ingest(directory, package, links[package["size"]]))
        except Exception as exc:  # noqa: BLE001 - isolate per-item Blender or service errors
            errors.append([package["file"], str(exc)])
    return {"drawings": links, "fits": fits, "errors": errors}


if __name__ == "__main__":
    import pwd

    require(pwd.getpwuid(os.geteuid()).pw_name == "cover-fits", "使用 F1 服务账户")
    print("RECEIPT=" + json.dumps(run(Path(sys.argv[1]))))
