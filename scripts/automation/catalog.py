"""Vehicle and sewing pattern inventory.

python scripts/automation/catalog.py refresh [--market US] [--blender PATH]
python scripts/automation/catalog.py confirm MODEL_ID --vehicle-id "DIMENSION-ID" --pattern-id ID
Use '-' for either ID to clear just that confirmation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

if __package__:
    from . import batch, registry, vehicle_library
    from .catalog_patterns import match_pattern, scan_patterns
    from .catalog_vehicles import build_names, match_vehicle, read_reference
else:
    import batch
    import registry
    import vehicle_library
    from catalog_patterns import match_pattern, scan_patterns
    from catalog_vehicles import build_names, match_vehicle, read_reference

ROOT = Path(__file__).resolve().parents[2]
CARS = ROOT.parent / "all_cars_data"
INDEX = ROOT / "output/automation/catalog.json"
LINKS = ROOT / "config/automation/catalog_links.json"
LOCK = threading.RLock()
UNSET = object()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _links():
    return _read(LINKS) if LINKS.exists() else {}


def _scan(blender):
    if (ROOT / vehicle_library.LIBRARY).exists():
        return vehicle_library.scan(ROOT)
    with tempfile.TemporaryDirectory(prefix="cc-scan-") as tmp:
        result = Path(tmp) / "scan.json"
        cmd = [
            blender or batch.blender(),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            str(Path(__file__).with_name("catalog_blender.py").resolve()),
            "--",
            str(ROOT),
            str(result),
        ]
        scan = subprocess.run(
            cmd,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=1200,
            env={**os.environ, "PYTHONUTF8": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if scan.returncode or not result.exists():
            raise RuntimeError(
                "模型扫描失败\n" + scan.stdout.decode("utf-8", "replace")[-1200:]
            )
        return _read(result)


def _resolve(model, patterns, links):
    """A missing or changed confirmed file must never fall back to a new automatic choice."""
    vehicle = links.get("vehicle")
    cars = {v["id"]: v for v in model["vehicle_candidates"]}
    vid = model["automatic_vehicle_id"]
    status = "automatic" if vid else "review" if cars else "unmatched"
    reason = model["automatic_vehicle_reason"]
    if vehicle:
        if (
            model["sha256"] == vehicle["model_sha256"]
            and cars.get(vehicle["row"]["id"]) == vehicle["row"]
        ):
            vid, status, reason = vehicle["row"]["id"], "confirmed", "已人工确认车型"
        else:
            vid, status, reason = None, "stale", "模型或已确认车型记录变化，需重新确认"
    car = cars.get(vid)
    model.update(
        vehicle_status=status,
        vehicle_reason=reason,
        vehicle_id=vid,
        vehicle=car,
        size=car["size"] if car else "",
    )

    options, pid, reason = match_pattern(model, patterns, car)
    status = "automatic" if pid else "review" if options else "unmatched"
    pattern = links.get("pattern")
    if pattern:
        chosen = next((p for p in patterns if p["id"] == pattern["id"]), None)
        if (
            chosen
            and chosen["valid"]
            and chosen["sha256"] == pattern["sha256"]
            and model["sha256"] == pattern["model_sha256"]
            and vid == pattern["vehicle_id"]
        ):
            pid, status, reason = chosen["id"], "confirmed", "已人工确认版型"
            if pid not in options:
                options.insert(0, pid)
        else:
            pid, status, reason = None, "stale", "关联车型、模型或版型变化，需重新确认"
    model.update(
        pattern_candidates=options,
        pattern_status=status,
        pattern_id=pid,
        pattern_reason=reason,
    )


def _build(scan, vehicles, aliases, source, links):
    if not scan["models"]:
        raise ValueError("未扫描到标准整车，保留原索引")
    sizes = {v["size"] for v in vehicles.values()} - {"", "无可用尺码", "数据不全"}
    patterns = scan_patterns(ROOT, aliases, sizes)
    if not patterns:
        raise ValueError("未扫描到 SVG，保留原索引")
    registry.mark_versions(patterns)
    issues = list(scan["issues"])
    issues.extend(f"{p['file']} — {p['error']}" for p in patterns if not p["valid"])
    stamps = {s["file"]: [s["bytes"], int(s["mtime_ns"])] for s in scan["blends"]}
    names = build_names(vehicles)
    identical = defaultdict(list)
    models = []
    for raw in scan["models"]:
        key = raw["file"] + "\0" + raw["name"]
        mid = (
            raw.get("asset_id") or "m-" + hashlib.sha256(key.encode()).hexdigest()[:20]
        )
        model = dict(
            raw,
            id=mid,
            library_stamp=stamps[raw["file"]],
            collection_sizes=sorted(sizes.intersection(raw["collections"])),
        )
        if raw.get("asset_id"):
            candidates, automatic, reason = vehicle_library.match(
                model, vehicles, source["market"]
            )
        else:
            candidates, automatic, reason = match_vehicle(model, names)
            automatic, reason = registry.improve(model, candidates, automatic, reason)
        manual = links.get(mid, {})
        # An explicit ID may be outside the proposed car line, e.g. a misspelling.
        if manual.get("vehicle"):
            vehicle = vehicles.get(manual["vehicle"]["row"]["id"])
            if vehicle and vehicle not in candidates:
                candidates = [vehicle, *candidates]
        model.update(
            vehicle_candidates=candidates,
            automatic_vehicle_id=automatic,
            automatic_vehicle_reason=reason,
        )
        _resolve(model, patterns, manual)
        identical[model["sha256"]].append(mid)
        models.append(model)
    for model in models:
        model["duplicates"] = [
            mid for mid in identical[model["sha256"]] if mid != model["id"]
        ]
    for missing in sorted(set(links) - {m["id"] for m in models}):
        issues.append(f"原确认记录 {missing} 的模型已缺失，保留确认记录")
    return {
        "schema": 1,
        "library": scan.get("library"),
        "scanned_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "market": source["market"],
        "models": models,
        "patterns": patterns,
        "issues": issues,
        "sources": {"a0": source, "blender": scan["blender"], "blends": scan["blends"]},
    }


def refresh(blender=None, market="US"):
    """Scan on demand. Failed runs leave the previous index and confirmations intact."""
    with LOCK:
        vehicles, aliases, source = read_reference(CARS, market)
        catalog = _build(_scan(blender), vehicles, aliases, source, _links())
        if source.get("tables"):
            catalog["drawings"], catalog["sources"]["f0"] = registry.drawings(
                CARS, ROOT
            )
        old = _read(INDEX) if INDEX.exists() else {}
        if old.get("library") and not catalog.get("library"):
            raise ValueError("缺少单车库，保留上次稳定索引")
        for key, sha in [
            ("models", "sha256"),
            ("drawings", "edition"),
            ("patterns", "sha256"),
        ]:
            previous = {p["id"]: p[sha] for p in old.get(key, [])}
            for p in catalog.get(key, []):
                p["change"] = (
                    "新增"
                    if p["id"] not in previous
                    else "更新"
                    if previous[p["id"]] != p[sha]
                    else ""
                )
                if key == "patterns":
                    p["mtime"] = (
                        datetime.fromtimestamp((ROOT / p["file"]).stat().st_mtime)
                        .astimezone()
                        .isoformat(timespec="seconds")
                    )
            current = {p["id"] for p in catalog.get(key, [])}
            if key == "models":
                current.update(
                    a for p in catalog["models"] for a in p.get("alias_ids", [])
                )
                if old.get("library") and set(previous) - current:
                    raise ValueError(
                        "单车模型缺失，请先核对文件。" + str(set(previous) - current)
                    )
            for missing in set(previous) - current:
                catalog["issues"].append(f"{key} 文件或记录已移除 {missing}")
        registry.attach(catalog, _links())
        vehicle_library.export(catalog, INDEX.parent / "车型库", vehicles)
        _replace(INDEX, catalog)
        if catalog.get("library") and (
            (ROOT / "output/parking-single/plan.json").is_file()
            or (ROOT / "blender/garbage-lite.blend").is_file()
        ):
            if __package__:
                from . import parking_sync
            else:
                import parking_sync
            parking_sync.refresh(ROOT, blender)
        return catalog


def load_catalog():
    """Load the last complete local index. Does not start Blender."""
    data, links = _read(INDEX), _links()
    for model in data["models"]:
        if (
            model["id"] in links
            or model["vehicle_status"] in {"confirmed", "stale"}
            or (model["pattern_status"] in {"confirmed", "stale"})
        ):
            _resolve(model, data["patterns"], links.get(model["id"], {}))
    return registry.attach(data, links)


def confirm(
    model_id,
    *,
    vehicle_id=UNSET,
    pattern_id=UNSET,
    pattern_ids=UNSET,
    drawing_ids=UNSET,
):
    """Persist either independent selection. None restores matching for that field."""
    with LOCK:
        data, links = load_catalog(), _links()
        model = next(
            (
                m
                for m in data["models"]
                if m["id"] == model_id or model_id in m.get("alias_ids", [])
            ),
            None,
        )
        if model is None:
            raise ValueError("模型 ID 不存在")
        model_id = model["id"]
        stat = (ROOT / model["file"]).stat()
        if (
            model.get("file_sha256")
            and vehicle_library.sha(ROOT / model["file"]) != model["file_sha256"]
        ):
            raise ValueError("模型文件已变动，请刷新索引")
        if model["library_stamp"] != [stat.st_size, stat.st_mtime_ns]:
            raise ValueError("模型文件已变动，请刷新索引")
        manual = links.setdefault(model_id, {})
        if vehicle_id is None:
            manual.pop("vehicle", None)
        elif vehicle_id is not UNSET:
            vehicles, _, source = read_reference(CARS, data["market"])
            if source["tables"] != data["sources"]["a0"]["tables"]:
                raise ValueError("车型库已变化，请刷新索引")
            if vehicle_id not in vehicles:
                raise ValueError("当前市场没有该 DIMENSION-ID")
            row = vehicles[vehicle_id]
            if row not in model["vehicle_candidates"]:
                model["vehicle_candidates"].insert(0, row)
            manual["vehicle"] = {"row": row, "model_sha256": model["sha256"]}
        _resolve(model, data["patterns"], manual)
        if pattern_id is not UNSET:
            manual.pop("patterns", None)
        if pattern_id is None:
            manual.pop("pattern", None)
        elif pattern_id is not UNSET:
            pattern = next((p for p in data["patterns"] if p["id"] == pattern_id), None)
            if not pattern or not pattern["valid"]:
                raise ValueError("版型缺失或未通过预检")
            if (
                hashlib.sha256((ROOT / pattern["file"]).read_bytes()).hexdigest()
                != pattern["sha256"]
            ):
                raise ValueError("版型已变化，请刷新索引")
            manual["pattern"] = {
                "id": pattern_id,
                "sha256": pattern["sha256"],
                "model_sha256": model["sha256"],
                "vehicle_id": model["vehicle_id"],
            }
        _resolve(model, data["patterns"], manual)
        for key, ids, items, field in [
            ("patterns", pattern_ids, data["patterns"], "sha256"),
            ("drawings", drawing_ids, data.get("drawings", []), "edition"),
        ]:
            if ids is UNSET:
                continue
            if key == "patterns":
                manual.pop("pattern", None)
            if ids is None:
                manual.pop(key, None)
                continue
            if not isinstance(ids, list) or not ids:
                raise ValueError("请勾选记录或恢复自动匹配")
            picked = {v["id"]: v for v in items if v["id"] in ids}
            if set(ids) != set(picked):
                raise ValueError("存在失效记录，请刷新")
            for item in picked.values():
                if key == "patterns" and (
                    item.get("duplicate_of")
                    or item["archive"]
                    or not item["valid"]
                    or registry.digest(ROOT / item["file"]) != item["sha256"]
                ):
                    raise ValueError("不允许登记历史、重复、无效或已变化的版型")
            manual[key] = {
                "model": model["sha256"],
                "vehicle": model["vehicle_id"],
                "files": {i: v[field] for i, v in picked.items()},
            }
        _resolve(model, data["patterns"], manual)
        registry.attach(data, links)
        if not manual:
            links.pop(model_id)
        if data.get("library"):
            vehicles, _, ref = read_reference(CARS, data["market"])
            if ref["tables"] != data["sources"]["a0"]["tables"]:
                raise ValueError("车型库变化，请刷新索引")
            vehicle_library.export(data, INDEX.parent / "车型库", vehicles)
        _replace(LINKS, links)
        _replace(INDEX, data)
        return data


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    actions = parser.add_subparsers(dest="action", required=True)
    scan = actions.add_parser("refresh")
    scan.add_argument("--blender")
    scan.add_argument("--market", choices=["US", "EU", "RU"], default="US")
    choose = actions.add_parser("confirm")
    choose.add_argument("model_id")
    choose.add_argument("--vehicle-id", default=UNSET)
    choose.add_argument("--pattern-id", default=UNSET)
    args = parser.parse_args()
    if args.action == "refresh":
        data = refresh(blender=args.blender, market=args.market)
    else:
        if args.vehicle_id is UNSET and args.pattern_id is UNSET:
            parser.error("请指定 --vehicle-id 或 --pattern-id")
        data = confirm(
            args.model_id,
            vehicle_id=None if args.vehicle_id == "-" else args.vehicle_id,
            pattern_id=None if args.pattern_id == "-" else args.pattern_id,
        )
    print(
        f"{data['market']} · {len(data['models'])} models · {len(data['patterns'])} patterns · {INDEX}"
    )
    for key in ("vehicle_status", "pattern_status"):
        print(key, dict(Counter(m[key] for m in data["models"])))
    for issue in data["issues"]:
        print(issue)


if __name__ == "__main__":
    main()
