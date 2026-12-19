"""Read one registered A0 market and produce conservative model candidates."""

import hashlib
import json
import re
import runpy
import unicodedata
from collections import defaultdict
from pathlib import Path

FIELDS = {
    "id": "DIMENSION-ID",
    "make": "MAKE",
    "model": "MODEL",
    "years": "YEAR",
    "version": "版本",
    "body": "结构",
    "cab": "CAB",
    "bed": "BED",
    "generation": "代际",
    "shape": "SHAPE",
    "category": "分类",
    "length_mm": "L-MM",
    "width_mm": "W-MM",
    "height_mm": "H-MM",
    "size": "自动尺码",
}
YEAR = re.compile(
    r"(?<![a-z0-9])((?:19|20)\d\d)(?:\s*[-–]\s*((?:19|20)\d\d))?(?![a-z0-9])",
    re.IGNORECASE,
)


def read_reference(root: Path, market: str):
    if market not in {"US", "EU", "RU"}:
        raise ValueError("未知市场 " + market)
    pipeline = json.loads((root / "pipeline.json").read_text(encoding="utf-8-sig"))
    node = next(n for n in pipeline["nodes"] if n["id"] == "size-calculation")
    paths = runpy.run_path(str(root / "lib/node_paths.py"))
    directory = paths["node_output"](root, node)
    manifest = paths["load_record"](directory / "manifest.json", root)
    source = {
        "node": node["id"],
        "market": market,
        "version": manifest["version"],
        "tables": [],
    }

    def records(file):
        if file not in node["outputs"]:
            raise ValueError(f"A0 未登记 {file}")
        entry = next(d for d in manifest["deliverables"] if d["file"] == file)
        contents = (directory / file).read_bytes()
        if hashlib.sha256(contents).hexdigest() != entry["sha256"]:
            raise ValueError(f"A0 清单与 {file} 不符，请检查车型库发布")
        table = json.loads(contents)
        if table["schema"] != "vehicle-pipeline/table-v1":
            raise ValueError(f"不支持的表格格式 {file}")
        source["tables"].append(
            {k: entry[k] for k in ("file", "artifact_file", "sha256")}
        )
        for row in table["rows"]:
            if len(row) != len(table["columns"]):
                raise ValueError(f"A0 列数错误 {file}")
            yield dict(zip(table["columns"], row))

    vehicles = {}
    for row in records(f"{market}/全量/全量表.json"):
        car = {k: row[v] for k, v in FIELDS.items()}
        for field in ("length_mm", "width_mm", "height_mm"):
            car[field] = int(car[field]) if car[field].isdigit() else None
        car["market"] = market
        if not car["id"] or car["id"] in vehicles:
            raise ValueError("A0 车型身份缺失或重复 " + car["id"])
        vehicles[car["id"]] = car
    if not vehicles:
        raise ValueError("A0 全量表为空")
    aliases = list(records("US/新旧尺码对应.json")) if market == "US" else []
    return vehicles, aliases, source


def compact(name):
    return "".join(
        c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum()
    )


def _prefixes(text):
    # Only split between whole words. "Prius C" must beat "Prius", "A3" must
    # never consume the first part of "A30".
    parts = re.findall(r"[^\W_]+", text)
    return [compact("".join(parts[:i])) for i in range(len(parts), 0, -1)]


def build_names(vehicles):
    names = defaultdict(list)
    for car in vehicles.values():
        make, model = car["make"], car["model"]
        # A0 may encode the same trim as either MODEL or 版本. Keep both
        # identities when a spelling such as "Civic Type R" has both readings.
        keys = set()
        for label in {model, *model.split("/")}:
            if label:
                base = compact(make + label)
                keys.update((base, base + compact(car["version"])))
                if base.endswith(("2dr", "4dr")):
                    keys.add(base[:-3])
                for door in re.findall(r"\b[24]dr\b", car["version"].lower()):
                    keys.add(base + door)
        for key in keys:
            names[key].append(car)
    return names


def _years_match(name_year, car):
    reference = YEAR.fullmatch(car["years"])
    if not name_year or not reference:
        return False
    start, end = name_year
    lo, hi = reference.groups()
    return int(lo) <= int(start) <= int(end or start) <= int(hi or lo)


def match_vehicle(model, names):
    name = re.sub(r"\.\d{3}$", "", model["name"].strip())
    years = YEAR.findall(name)
    year = years[0] if len(years) == 1 else None
    label = YEAR.sub(" ", name)
    # Known spelling differences in local assets are suggestions only.
    hint = re.sub(r"\bporshe\b", "Porsche", label, flags=re.IGNORECASE)
    hint = re.sub(r"\bchevolet\b", "Chevrolet", hint, flags=re.IGNORECASE)
    hint = re.sub(r"\bodessey\b", "Odyssey", hint, flags=re.IGNORECASE)
    hint = re.sub(r"\b(2|4)[ -]?door\b", r"\1dr", hint, flags=re.IGNORECASE)
    hint = re.sub(
        r"\b(GLA|GLE|GLS)\b(?!-Class)", r"\1-Class", hint, flags=re.IGNORECASE
    )
    hint = re.sub(r"\bLexus NX\d+\b", "Lexus NX", hint, flags=re.IGNORECASE)
    hint = re.sub(
        r"\bSubaru XV Crosstrek\b", "Subaru Crosstrek", hint, flags=re.IGNORECASE
    )
    hint = re.sub(r"\bMINI Cooper Clubman\b", "MINI Clubman", hint, flags=re.IGNORECASE)
    hint = re.sub(
        r"\bMercedes-Benz E320\b", "Mercedes-Benz E-Class", hint, flags=re.IGNORECASE
    )
    hint = re.sub(r"\bBMW 750 Li\b", "BMW 7 Series", hint, flags=re.IGNORECASE)
    keys = _prefixes(hint)
    key = next((k for k in keys if k in names), None)
    if not key:
        return [], None, "未找到同品牌、同车系的记录"
    door = re.search(r"\b[24]dr\b", hint.lower())
    if door and key + door.group() in names:
        key += door.group()
    candidates = names[key]

    def rank(car):
        return (
            not _years_match(year, car),
            abs((car["length_mm"] or 0) - model["length_mm"]),
            car["id"],
        )

    ranked = sorted(candidates, key=rank)
    covered = [car for car in ranked if _years_match(year, car)]
    if not year:
        return ranked, None, "缺少明确的车型年"
    if not covered:
        return ranked, None, "车系相同，年份未覆盖"
    ranked = covered
    # Trim spelling, slash aliases and name-only approximations never authorize
    # an assignment. Exact length is a consistency check, not a tie breaker.
    exact = []
    for car in covered:
        base = compact(car["make"] + car["model"])
        version = compact(car["version"])
        body = compact(car["body"])
        if compact(label) in {
            base + version,
            base + version + body,
            base + body + version,
        }:
            exact.append(car)
    if len(exact) != 1:
        return ranked, None, "结构、版本或车系名称待确认"
    car = exact[0]
    if len(covered) > 1 and compact(label) == compact(car["make"] + car["model"]):
        return ranked, None, "同年存在多个车身配置"
    if (
        len(covered) > 1
        and any(
            other["body"] == car["body"] and other["version"] != car["version"]
            for other in covered
        )
        and not car["version"]
    ):
        return ranked, None, "同年同结构存在多个版本"
    if car["cab"] or car["bed"] or car["body"] == "Pickup":
        return ranked, None, "皮卡需核对驾驶室与货箱"
    if (
        "伪" in name
        or not car["length_mm"]
        or abs(car["length_mm"] - model["length_mm"]) > 5
    ):
        return ranked, None, "车长或模型真实性待确认"
    if any(
        not car[k] or abs(car[k] - model[k]) > limit
        for k, limit in (("height_mm", 150), ("width_mm", 400))
    ):
        return ranked, None, "宽度或高度差异待确认"
    return ranked, car["id"], "车型、年份和版本唯一，车长差不超过 5 mm"
