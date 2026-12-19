"""Read-only F0 drawing evidence and many-to-many Simulator assignments."""

import hashlib
import json
import re
import runpy
from collections import defaultdict

if __package__:
    from .catalog_vehicles import YEAR, _years_match, compact
else:
    from catalog_vehicles import YEAR, _years_match, compact

# Only apply to a fully named vehicle with matching A0 year and length.
# The second field is the expected A0 MODEL + version; arbitrary trim suffixes never match.
ALIASES = {
    "bmw5seriesgranturismo": "5seriesgt",
    "audia8": "a8s8",
    "audiq5sportback": "q5sq5sportback",
    "audiq8": "q8sq8rsq8",
    "lexusnx250": "nx",
    "audirs6avantgt": "rs6avant",
    "dodgechargersrthellcatredeye": "charger",
    "teslamodelsplaid": "models",
    "toyotarav4hybrid": "rav4",
    "fordmustangmachegt4x": "mustangmache",
    "jeepgrandcherokeetrackhawk": "grandcherokee",
    "chevrolettahoerstpolice": "tahoe",
    "cadillacescaladesuv": "escalade",
    "hyundaisantafe": "santafe",
    "hondafit": "fit",
    "toyotapriusv": "priusv",
    "mazdamx5miata": "mx5",
    "fordbroncowildtrak": "bronco4dr",
}
PICKUPS = {
    "fordf150lariatsupercab": ("F-150", "SuperCab", "6.5", ""),
    "fordf150lariatsupercrew": ("F-150", "SuperCrew", "5.5", ""),
    "fordf150xltreg65": ("F-150", "Regular", "6.5", ""),
    "fordf100reg8": ("F-100", "Regular", "8", ""),
    "fordf150raptorr": ("F-150 Raptor", "SuperCrew", "5.5", "R"),
    "chevroletelcamino": ("El Camino", "Regular", "6.5", ""),
    "toyotatacoma": ("Tacoma", "Double", "6", ""),
}


def improve(m, rows, vid, reason):
    if vid or "伪" in m["name"]:
        return vid, reason
    name = re.sub(r"\.\d{3}$", "", m["name"].strip())
    years = YEAR.findall(name)
    if len(years) != 1:
        return None, reason
    key = compact(YEAR.sub("", name))
    exact = [
        r
        for r in rows
        if _years_match(years[0], r) and r["length_mm"] == m["length_mm"]
    ]
    if key in PICKUPS:
        exact = [
            r
            for r in exact
            if tuple(r[k] for k in ("model", "cab", "bed", "version")) == PICKUPS[key]
        ]
    elif key in ALIASES:
        exact = [r for r in exact if compact(r["model"] + r["version"]) == ALIASES[key]]
    else:
        return None, reason
    if len(exact) != 1:
        return None, reason
    r = exact[0]
    if (
        not r["height_mm"]
        or not r["width_mm"]
        or abs(m["height_mm"] - r["height_mm"]) > 180
        or abs(m["width_mm"] - r["width_mm"]) > 500
    ):
        return None, reason
    if (
        abs(m["height_mm"] - r["height_mm"]) > 150
        or abs(m["width_mm"] - r["width_mm"]) > 400
    ):
        m.setdefault("warnings", []).append("车宽含镜或高度存在偏差，套车前复核外形")
    why = "驾驶室及货箱" if key in PICKUPS else "车系及版本别名"
    return (
        r["id"],
        f"年款、车长及{why}唯一对应 A0 · {r['model']} {r['version']} {r['cab']} {r['bed']}".strip(),
    )


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drawings(cars, root):
    node = next(
        n
        for n in json.loads((cars / "pipeline.json").read_bytes())["nodes"]
        if n["id"] == "custom-analysis"
    )
    paths = runpy.run_path(str(cars / "lib/node_paths.py"))
    folder = paths["node_output"](cars, node)
    manifest = paths["load_record"](folder / "manifest.json", cars)
    entry = next(e for e in manifest["deliverables"] if e["file"] == "版型登记.json")
    raw = (folder / entry["file"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError("F0 版型清单未通过 SHA 校验")
    items = json.loads(raw)["items"]
    files = {}
    for area, base in [
        ("Simulator", root / "PDF"),
        ("F0", cars / node["path"] / "data/pdf"),
    ]:
        for p in base.rglob("*.pdf"):
            if not p.is_symlink():
                files[digest(p)] = (area, p.relative_to(base).as_posix())
    for d in items:
        d["area"], d["relative"] = files.get(d["pdf_sha256"], ("", ""))
        d["type"] = (
            "定制"
            if d["id"].startswith("PAT-")
            else "防冰雹"
            if d["id"].startswith("HAIL-")
            else "通用"
        )
    for sha, (area, relative) in files.items():
        if (
            area == "Simulator"
            and "版型" in relative
            and not any(d["pdf_sha256"] == sha for d in items)
        ):
            items.append(
                {
                    "id": "LOCAL-" + sha[:14],
                    "type": "本地图纸",
                    "source_label": relative,
                    "pdf_file": relative,
                    "pdf_sha256": sha,
                    "edition": sha,
                    "area": area,
                    "relative": relative,
                    "fitment_status": "未列入 F0",
                    "pending": ["用途待确认"],
                }
            )
    return items, {
        "version": manifest["version"],
        "file": entry["artifact_file"],
        "sha256": entry["sha256"],
    }


def mark_versions(patterns):
    groups = defaultdict(list)
    for p in patterns:
        if not p["archive"] and not p["draft"]:
            groups[p["kind"], p["token"]].append(p)
    for group in groups.values():
        canonical = [
            p
            for p in group
            if not re.search("conflicted copy|冲突", p["name"], re.IGNORECASE)
        ]
        if (
            len(canonical) == 1
            and len(group) > 1
            and len({p["sha256"] for p in group}) == 1
        ):
            for p in group:
                if p is not canonical[0]:
                    p["duplicate_of"] = canonical[0]["id"]
                else:
                    p["conflict"] = False
                    p["warnings"] = [s for s in p["warnings"] if "同步冲突" not in s]


def drawings_for(m, items):
    selected = []
    pending = []
    car = m.get("vehicle")
    name = compact(m["name"])
    for d in items:
        key = d["id"]
        if d["type"] == "本地图纸":
            continue
        if d["type"] != "定制":
            if m["size"] and compact(key.split("-", 1)[1]) == compact(m["size"]):
                (
                    selected
                    if key.startswith("GEN-")
                    and "暂定" not in d["fitment_status"]
                    and not d["pending"]
                    and not set(m["collection_sizes"]) - {m["size"]}
                    else pending
                ).append(key)
            continue
        base = compact(d["make"] + d["model"])
        if not (base in name or (car and base == compact(car["make"] + car["model"]))):
            continue
        if base == "fordbronco" and "broncosport" in name:
            continue
        if base == "fordmustang" and "mache" in name:
            continue
        doors = re.search(r"([24])(?:dr|door)", name)
        if d["doors"] and doors and doors[1] != d["doors"]:
            continue
        years = YEAR.findall(m["name"])
        ranges = d["year_ranges"]
        if len(years) == 1 and ranges:
            a, b = years[0]
            if not any(
                int(x["start"]) <= int(a) <= int(b or a) <= int(x["end"])
                for x in ranges
            ):
                continue
            if (
                car
                and base == compact(car["make"] + car["model"])
                and (not d["doors"] or doors)
                and base != "toyotaprius"
            ):
                selected.append(key)
                continue
        pending.append(key)
    return selected, pending


def attach(data, links):
    items = data.get("drawings", [])
    lookup = {p["id"]: p for p in data["patterns"]}
    docs = {d["id"]: d for d in items}
    for m in data["models"]:
        m["drawing_ids"], m["drawing_candidates"] = drawings_for(m, items)
        manual = links.get(m["id"], {})
        primary = m.get("pattern_id")
        chosen = [primary] if primary else []
        if (
            not manual.get("pattern")
            and m.get("vehicle")
            and m["pattern_status"] != "stale"
        ):
            car = m["vehicle"]
            if compact(car["make"] + car["model"]) in (
                "teslamodelx",
                "dodgechallenger",
            ):
                for p in lookup.values():
                    if (
                        not (
                            p["archive"]
                            or p["draft"]
                            or p["conflict"]
                            or p.get("duplicate_of")
                        )
                        and p["valid"]
                        and compact(p["token"]) == compact(car["make"] + car["model"])
                    ):
                        chosen.append(p["id"])
                        if not primary:
                            m.update(
                                pattern_status="automatic",
                                pattern_reason="专车缝纫版型同名唯一，待实车核验",
                            )
        for kind, table, sha in [
            ("patterns", lookup, "sha256"),
            ("drawings", docs, "edition"),
        ]:
            record = manual.get(kind)
            if not record:
                continue
            ok = (
                record["model"] == m["sha256"]
                and record["vehicle"] == m["vehicle_id"]
                and all(
                    k in table and table[k][sha] == v
                    for k, v in record["files"].items()
                )
            )
            ids = list(record["files"]) if ok else []
            if kind == "patterns":
                chosen = ids
                m.update(
                    pattern_status="confirmed" if ok else "stale",
                    pattern_reason="人工登记" if ok else "车型或版型变动，请重新登记",
                )
            else:
                m["drawing_ids"] = ids
                m["drawing_stale"] = not ok
        m["pattern_ids"] = list(dict.fromkeys(chosen))
        m["pattern_id"] = chosen[0] if chosen else None
        m["drawing_candidates"] = [
            k for k in m["drawing_candidates"] if k not in m["drawing_ids"]
        ]
        todo = []
        if not m["vehicle_id"]:
            todo.append("核对车型" if m["vehicle_candidates"] else "缺少车型")
        if m.get("warnings"):
            todo.append("模型提示")
        if not chosen:
            todo.append(
                "核对缝纫版"
                if any(not lookup[k]["archive"] for k in m["pattern_candidates"])
                else "缺少在用 SVG"
            )
        if m.get("drawing_stale") or m["drawing_candidates"]:
            todo.append("核对图纸")
        if not m["drawing_ids"] and not m["drawing_candidates"]:
            todo.append("缺少图纸")
        m["todo"] = todo
    return data


def pdf_base(cars, root, area):
    if area == "Simulator":
        return root / "PDF"
    node = next(
        n
        for n in json.loads((cars / "pipeline.json").read_bytes())["nodes"]
        if n["id"] == "custom-analysis"
    )
    return cars / node["path"] / "data/pdf"
