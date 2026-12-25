"""Index sewing SVGs and keep each revision independently addressable."""

import hashlib
import re
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

if __package__:
    from ..modules.seam_naming import (
        pair_seam_paths,
        parse_seam_name,
        validate_direction_markers,
    )
    from .catalog_vehicles import compact
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modules"))
    from catalog_vehicles import compact
    from seam_naming import pair_seam_paths, parse_seam_name, validate_direction_markers


def _inspect_svg(raw):
    svg = ET.fromstring(raw)
    if svg.tag.split("}")[-1] != "svg":
        raise ValueError("根元素不是 SVG")
    ids = [e.attrib["id"] for e in svg.iter() if "id" in e.attrib]
    if len(ids) != len(set(ids)):
        raise ValueError("重复的 SVG ID")
    paths = {
        e.get("id", ""): e.get("d", "").strip()
        for e in svg.iter()
        if e.tag.split("}")[-1] == "path"
    }
    panels = {k[6:] for k in paths if k.startswith("PANEL_")}
    if not panels or any(not paths["PANEL_" + p].upper().endswith("Z") for p in panels):
        raise ValueError("缺少闭合裁片")
    hems = {"HEM_LEFT", "HEM_RIGHT", "HEM_TOP_FRONT", "HEM_TOP_REAR"}
    if not all(paths.get(k) for k in hems):
        raise ValueError("缺少左右或前后下摆路径")
    pairs = pair_seam_paths(paths)
    attached = set()
    for pair in pairs:
        for key in pair:
            if not paths[key]:
                raise ValueError("空缝线 " + key)
            attached.add(parse_seam_name(key).panel)
    if not pairs or attached != panels:
        raise ValueError("缝线与裁片不一致")
    markers = any((s := parse_seam_name(k)) and s.endpoint for k in ids)
    if markers and (errors := validate_direction_markers(ids)):
        raise ValueError(errors[0])
    return {
        "panels": sorted(panels),
        "panel_count": len(panels),
        "seam_count": len(pairs),
        "layout": "reconstructed"
        if svg.get("data-stitch-layout") == "reconstructed-mm"
        else "standard",
        "direction_markers": markers,
    }


def scan_patterns(root, aliases, sizes):
    directory = root / "SVG/缝纫版型"
    # PK-M denotes two different sizes in current and historical nomenclature.
    # Keep both readings. Only unambiguous codes may drive automatic assignment.
    meanings = defaultdict(set)
    for size in sizes:
        if size:
            meanings[size].add(size)
    for row in aliases:
        new = row["新通用尺码"]
        for label in [row["尺码"], new, row["尺码代码"]]:
            if label:
                meanings[label].add(new)

    patterns = []
    groups = defaultdict(list)
    for path in sorted(directory.rglob("*.svg")):
        relative = path.relative_to(root).as_posix()
        parts = path.relative_to(directory).parts
        name = path.stem
        label, _, suffix = name.partition("_sewing")
        token, _, version = label.partition("_")
        token = re.sub(r"^PK(?=[SMLX])", "PK-", token.upper())
        archive = bool(set(parts[:-1]) & {"旧", "备份", "历史", "archive"}) or bool(
            re.search(r"\.(?:before|previous|bak)|_validation\b", name, re.IGNORECASE)
        )
        draft = bool(
            re.search(
                r"\btest\b|[试测]|_test|_NG_|复制", "/".join(parts), re.IGNORECASE
            )
        )
        conflict = "conflicted copy" in name.casefold() or "冲突" in name
        raw = path.read_bytes()
        codes = sorted(meanings.get(token, []))
        p = {
            "id": "p-" + hashlib.sha256(relative.encode()).hexdigest()[:20],
            "name": name,
            "file": relative,
            "category": parts[0] if len(parts) > 1 else "根目录",
            "version": version + suffix,
            "token": token,
            "size": codes[0] if len(codes) == 1 else "",
            "size_candidates": codes,
            "kind": "hail" if "HAIL" in name.upper() else "standard",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "archive": archive,
            "draft": draft,
            "conflict": conflict,
            "valid": True,
            "warnings": [],
        }
        try:
            p.update(_inspect_svg(raw))
        except (ET.ParseError, ValueError) as e:
            p.update(valid=False, error=str(e))
        if len(codes) > 1:
            p["warnings"].append("新旧尺码有歧义")
        if draft:
            p["warnings"].append("试验版")
        if archive:
            p["warnings"].append("历史版")
        if not archive and not draft:
            for code in codes or [token]:
                groups[p["kind"], code].append(p)
        patterns.append(p)
    for versions in groups.values():
        if len(versions) > 1:
            for p in versions:
                p["conflict"] = True
    for p in patterns:
        if p["conflict"]:
            p["warnings"].append("同款多版或同步冲突，需指定文件")
    return sorted(patterns, key=lambda p: (p["archive"], p["draft"], p["file"]))


def match_pattern(model, patterns, car):
    size = car["size"] if car else ""
    collection_sizes = set(model["collection_sizes"])
    hints = collection_sizes | {size}
    names = {compact(model["name"]), compact(model.get("original_name", model["name"]))}
    candidates = [car] if car else model["vehicle_candidates"]
    for candidate in candidates:
        names.update(
            (
                compact(candidate["make"] + candidate["model"]),
                compact(candidate["model"]),
            )
        )
    # Agreement among unresolved candidates is a useful suggestion, never an
    # assignment. Conflicting sizes stay out of the list until explicitly chosen.
    possible_sizes = {candidate["size"] for candidate in candidates}
    if len(possible_sizes) == 1:
        hints.update(possible_sizes)
    # Scan dedicated sewing files first. Keep the generic code as the fallback.
    key = compact(car["make"] + car["model"]) if car else ""
    dedicated = [p["id"] for p in patterns
                 if key and key != "chevroletelcamino" and compact(p["token"]) == key
                 and not p["size_candidates"] and p["kind"] == "standard"
                 and p["valid"] and not (p["archive"] or p["draft"] or p["conflict"]
                                        or p.get("duplicate_of"))]
    options, active = [], []
    for p in patterns:
        if p.get("duplicate_of"):
            continue
        if hints.intersection(p["size_candidates"]):
            if not p["archive"] and not p["draft"] and p["kind"] == "standard":
                active.append(p)
        elif p["size_candidates"] or compact(p["token"]) not in names:
            continue
        if p["valid"]:
            options.append(p["id"])
    if not car:
        return options, None, "需先确认车型或手动指定版型"
    if collection_sizes - {size}:
        return options, None, "模型集合尺码与 A0 不同，需核对"
    if dedicated:
        options = list(dict.fromkeys(dedicated + options))
        if len(dedicated) == 1:
            return options, dedicated[0], "定制缝纫版型同名唯一，待实车核验"
        return options, None, "同名定制版型有多份，请核对"
    if (
        len(active) == 1
        and active[0]["valid"]
        and not active[0]["conflict"]
        and active[0]["size"] == size
    ):
        return options, active[0]["id"], "A0 尺码唯一对应在用普通版"
    return options, None, "请指定具体版型" if options else "无对应的可用缝纫版型"
