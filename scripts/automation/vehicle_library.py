"""Permanent vehicle identities, checked standalone files and A0 lookup exports."""

import csv
import hashlib
import json
import re
import sqlite3
import tempfile
from pathlib import Path

LIBRARY = "blender/vehicle-library"
ID = re.compile(r"m-[0-9a-f]{20,32}")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def scan(root):
    base = root / LIBRARY
    index = read(base / "library.json")
    if index["schema"] != 1:
        raise ValueError("不支持的单车库版本")
    models = []
    files = []
    seen = set()
    ids = set()
    for folder in sorted(base.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        if not (folder / "asset.json").is_file() or not folder.resolve().is_relative_to(
            base.resolve()
        ):
            raise ValueError("无效单车目录 " + folder.name)
        a = read(folder / "asset.json")
        mid = a["id"]
        if not ID.fullmatch(mid) or mid in ids or mid != folder.name:
            raise ValueError("模型 ID 重复或与目录不符 " + mid)
        ids.add(mid)
        origins = a["origins"]
        if not origins or origins[0]["id"] != mid:
            raise ValueError("模型来源缺失 " + mid)
        for o in origins:
            if o["id"] in seen or not ID.fullmatch(o["id"]):
                raise ValueError("模型别名冲突 " + o["id"])
            seen.add(o["id"])
        blends = list(folder.glob("*.blend"))
        if len(blends) != 1 or blends[0].resolve().parent != folder.resolve():
            raise ValueError("需要一个本地 .blend 文件 " + mid)
        path = blends[0]
        stat = path.stat()
        if sha(path) != a["file_sha256"] or path.stat().st_mtime_ns != stat.st_mtime_ns:
            raise ValueError("单车文件已变化，请核验新版本 " + mid)
        relative = path.relative_to(root).as_posix()
        spec = a.get("spec")
        m = a["mesh"]
        if m["sha256"] != a["sha256"] or m["name"] != a["label"]:
            raise ValueError("几何签名或对象名冲突 " + mid)
        m.update(
            asset_id=mid,
            file=relative,
            file_sha256=a["file_sha256"],
            category=a["category"],
            original_name=origins[0]["name"],
            origins=origins,
            alias_ids=[o["id"] for o in origins[1:]],
            manufacturer_spec=spec,
            import_review=a["review"],
            review_note=a["note"],
            calibration=a.get("calibration"),
            identity_conflict=a.get("identity_conflict", False),
            options=a["options"],
            source=a.get("source"),
            preview=(folder / "side.webp").is_file(),
            rear_preview=(folder / "rear.png").is_file(),
            collections=origins[0].get("collections", []),
        )
        if a.get("missing_images"):
            m["warnings"].append("有外部贴图待补")
        models.append(m)
        files.append(
            {
                "file": relative,
                "bytes": stat.st_size,
                "mtime_ns": str(stat.st_mtime_ns),
                "sha256": a["file_sha256"],
            }
        )
    missing = set(index["baseline"]) - ids
    if missing:
        raise ValueError("缺少已登记单车 " + ", ".join(sorted(missing)))
    return {
        "models": sorted(models, key=lambda m: (m["category"], m["name"])),
        "issues": index["source_issues"],
        "blends": files,
        "blender": "standalone/v1",
        "library": LIBRARY,
    }


def match(model, vehicles, market):
    spec = model["manufacturer_spec"]
    keys = [spec["id"]] if spec else []
    keys.extend(model["options"])
    model["cross_market"] = [k for k in keys if not k.endswith(" " + market)]
    options = [vehicles[k] for k in dict.fromkeys(keys) if k in vehicles]
    model["suggested_id"] = None
    note = model["review_note"]
    if spec:
        current = vehicles.get(spec["id"])
        # A0 retained the original ID and dimensions during the utility reclassification.
        if (current and current["make"] == "Chevrolet" and current["model"] == "El Camino"
                and current["body"] == "Coupe Utility" and current["category"] == "跑车"
                and current["size"].startswith("4") and spec.get("body") == "Pickup"
                and {**spec, **{k: current[k] for k in ("body", "category", "size")}} == current):
            spec = current
        if spec != current:
            return options, None, "A0 市场、身份或资料已变，需复核。" + note
        model["suggested_id"] = spec["id"]
        if model["import_review"] in ("自动候选", "导入匹配"):
            if abs(model["length_mm"] - spec["length_mm"]) > 5:
                return options, None, "模型车长与规格不一致"
            if (
                abs(model["width_mm"] - spec["width_mm"]) > 400
                or abs(model["height_mm"] - spec["height_mm"]) > 150
            ):
                model["warnings"].append("车宽含镜或高度存在偏差，套车前复核外形")
            return options, spec["id"], note
    return options, None, note


def needs_review(m):
    if m["vehicle_status"] == "confirmed":
        return False
    return bool(
        not m["vehicle_id"] or m["warnings"] or (m.get("vehicle") or {}).get("cab")
    )


def csv_file(path, cols, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for row in rows:
            w.writerow(
                [
                    "'" + s
                    if isinstance(s, str) and s.startswith(("=", "+", "-", "@"))
                    else s
                    for s in row
                ]
            )


def export(data, dest, vehicles):
    """Rebuild the local read model. Never edit A0, stored choices or blend files."""
    if not data.get("library"):
        return
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        tmp = Path(tmp)
        db = sqlite3.connect(tmp / "vehicles.sqlite")
        columns = [
            "永久 ID",
            "标准名称",
            "车身组",
            "车型状态",
            "已匹配 DIMENSION-ID",
            "建议 DIMENSION-ID",
            "驾驶室",
            "货箱 ft",
            "模型长 mm",
            "宽 mm",
            "高 mm",
            "核对说明",
            "原名",
            "候选",
            "跨市场线索",
            "单车路径",
            "几何 SHA256",
        ]
        records = []
        pending = []
        old = []
        try:
            db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE vehicle(dimension_id TEXT PRIMARY KEY,market TEXT,make TEXT,model TEXT,years TEXT,version TEXT,body TEXT,cab TEXT,bed_ft TEXT,length_mm INTEGER,width_mm INTEGER,height_mm INTEGER,size TEXT);
            CREATE TABLE asset(model_asset_id TEXT PRIMARY KEY,object_name TEXT,file TEXT,geometry_sha256 TEXT,file_sha256 TEXT,source TEXT);
            CREATE TABLE origin(legacy_id TEXT PRIMARY KEY,model_asset_id TEXT REFERENCES asset,file TEXT,object_name TEXT);
            CREATE TABLE links(model_asset_id TEXT REFERENCES asset,dimension_id TEXT REFERENCES vehicle,state TEXT,reason TEXT,PRIMARY KEY(model_asset_id,dimension_id));
            CREATE INDEX by_vehicle ON links(dimension_id);
            CREATE VIEW linked AS SELECT v.*,a.*,l.state FROM links l JOIN asset a USING(model_asset_id) JOIN vehicle v USING(dimension_id) WHERE l.state IN ('automatic','confirmed');
            CREATE TABLE reference(market TEXT,version TEXT,source TEXT);
            """)
            ref = data["sources"]["a0"]
            db.execute(
                "INSERT INTO reference VALUES(?,?,?)",
                (data["market"], ref["version"], json.dumps(ref, ensure_ascii=False)),
            )
            db.executemany(
                "INSERT INTO vehicle VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    tuple(
                        v[k]
                        for k in (
                            "id",
                            "market",
                            "make",
                            "model",
                            "years",
                            "version",
                            "body",
                            "cab",
                            "bed",
                            "length_mm",
                            "width_mm",
                            "height_mm",
                            "size",
                        )
                    )
                    for v in vehicles.values()
                ],
            )
            for m in data["models"]:
                mid = m["id"]
                db.execute(
                    "INSERT INTO asset VALUES(?,?,?,?,?,?)",
                    (
                        mid,
                        m["name"],
                        m["file"],
                        m["sha256"],
                        m["file_sha256"],
                        json.dumps(m.get("source"), ensure_ascii=False),
                    ),
                )
                for src in m["origins"]:
                    alias = (src["id"], mid, src["file"], src["name"])
                    db.execute("INSERT INTO origin VALUES(?,?,?,?)", alias)
                    old.append((*alias, m["name"], m["file"]))
                vid = m["vehicle_id"]
                suggested = m.get("suggested_id") if not vid else None
                if vid or suggested:
                    db.execute(
                        "INSERT INTO links VALUES(?,?,?,?)",
                        (
                            mid,
                            vid or suggested,
                            m["vehicle_status"] if vid else "suggested",
                            m["vehicle_reason"],
                        ),
                    )
                v = m["vehicle"] or vehicles.get(suggested, {})
                row = [
                    mid,
                    m["name"],
                    m["category"],
                    {
                        "confirmed": "人工确认",
                        "automatic": "自动关联",
                        "review": "待核",
                        "stale": "需重核",
                        "unmatched": "未匹配",
                    }[m["vehicle_status"]],
                    vid,
                    suggested,
                    v.get("cab"),
                    v.get("bed"),
                    m["length_mm"],
                    m["width_mm"],
                    m["height_mm"],
                    " / ".join([m["vehicle_reason"], *m["warnings"]]),
                    m["original_name"],
                    "\n".join(c["id"] for c in m["vehicle_candidates"]),
                    "\n".join(m.get("cross_market", [])),
                    m["file"],
                    m["sha256"],
                ]
                records.append(row)
                if needs_review(m):
                    pending.append(row)
            db.commit()
        finally:
            db.close()
        csv_file(tmp / "全部车型.csv", columns, records)
        csv_file(tmp / "未关联车型.csv", columns, [r for r in records if not r[4]])
        csv_file(
            tmp / "车型与规格待核.csv",
            columns,
            sorted(pending, key=lambda r: (r[2] != "pickup", bool(r[4]), r[1])),
        )
        csv_file(
            tmp / "旧模型对应.csv",
            ["旧 ID", "永久 ID", "原始文件", "原始 Object", "标准名称", "当前文件"],
            old,
        )
        csv_file(
            tmp / "未入库对象.csv",
            ["来源与异常"],
            [[s] for s in data["issues"] if s.startswith("blender/collection/")],
        )
        for p in tmp.iterdir():
            p.replace(dest / p.name)
