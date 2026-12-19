"""Local regression inventory. All generated test SVGs stay under output/automation."""

from collections import Counter, defaultdict
import contextlib
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.illustrator import generate_sewing_svg as svg
from scripts.illustrator.sewing_plan import check_rings
from scripts.illustrator.reconstructed_seams import flatten
from math import dist
from scripts.illustrator.sewing_feedback import summarize

CACHE = ROOT / "output/automation/pattern-audit"
RESULT = ROOT / "output/reports/缝合全量核对"
SAMPLES = CACHE / "samples"


def inventory():
    for folder in ("AI", "SVG"):
        for path in sorted((ROOT / folder).rglob("*.svg")):
            if not {"视图", "SIX_VIEWS", "EIGHT_VIEWS"}.intersection(
                path.relative_to(ROOT).parts
            ):
                yield path
    yield from sorted(ROOT.glob("*.svg"))


def record(group, path, root):
    info = {}
    semantic = {"PANEL", "SEAM", "HEM"} <= {el.get("id") for el in root.iter()}
    key = sha256(ET.tostring(root)).hexdigest()
    row = dict(group="已有缝纫图" if semantic else group, path=path)
    try:
        if semantic:
            g = root
        else:
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    g = svg.convert_tree(root, compact=True, feedback=info)
            except ValueError as cause:
                if "crescent" not in str(cause):
                    raise
                info = {}
                g = svg.convert_tree(
                    root, compact=True, feedback=info, confirm_trial=lambda _: True
                )
                if not info.get("trial_changes"):
                    raise cause
        row["status"] = "已有图校验" if semantic else "自动完成"
        groups = {
            e.get("id"): e for e in g.iter() if e.get("id") in {"PANEL", "SEAM", "HEM"}
        }
        names = {
            e.get("id")
            for e in groups["PANEL"].iter()
            if e.get("id", "").startswith("PANEL_")
        }
        pairs = defaultdict(list)
        for e in groups["SEAM"].iter():
            if e.tag.split("}")[-1] not in {"path", "line", "rect"}:
                continue
            n, owner = e.get("id", "").removeprefix("SEAM_").split("_", 1)
            if "PANEL_" + owner not in names:
                raise ValueError("找不到缝线所属裁片 " + owner)
            pairs[n].append(e)
        if not pairs or any(len(v) != 2 for v in pairs.values()):
            raise ValueError("缝线未成对")
        row.update(count=len(names), pairs=len(pairs))
        if g.get("data-stitch-layout") == "reconstructed-mm":
            check_rings(g)
            if any(
                len(a.get("d").split()) != len(b.get("d").split())
                for a, b in pairs.values()
            ):
                raise ValueError("两侧缝点数量不一致")
        sample = SAMPLES / (key + ".svg")
        ET.ElementTree(g).write(sample, encoding="utf-8")
        row["sample"] = sample.name
        if info:
            summarize(info, g[1], sample, groups=g)
            row.update(
                move=round(info["inset"], 3),
                maximum=round(max(p["gap"] for p in info["pairs"]), 3),
            )
            if info.get("trial_changes"):
                row.update(status="试缝待确认", note="，".join(info["trial_changes"]))
            elif info["warnings"]:
                row.update(status="已生成待核对", note="，".join(info["warnings"]))
            if info.get("local_plan"):
                row["mode"] = info["reason"]
        elif not semantic:

            def length(e):
                data = e.get("d")
                # Compute lengths of the actual open stitch paths in drawing units.
                seg = svg.parse_path(data, open_stroke=True)
                points = flatten(seg)
                return sum(map(dist, points, points[1:]))

            # A large ratio is useful as a warning on legacy three-panel files.
            for a, b in pairs.values():
                try:
                    x, y = length(a), length(b)
                except (ValueError, IndexError):
                    continue
                if min(x, y) < max(x, y) * 0.85:
                    row.update(status="已生成待核对", note="三片式两侧长度差超过 15%")
    except Exception as error:
        row.update(
            status="校验失败" if semantic else "需要配对",
            note=str(error).splitlines()[0][:200],
        )
        if not semantic:
            try:
                gr = svg.pattern_graph(svg.without_dimensions(root))
                gr.propose()
                row.update(count=len(gr.mm), contacts=len(gr.initial["seams"]))
                if len(gr.mm) < 2:
                    row["status"] = "缺少轮廓"
            except Exception as why:
                row.update(status="无法识别", note=str(why)[:180])
    return row


def scan():
    SAMPLES.mkdir(parents=True, exist_ok=True)
    RESULT.mkdir(parents=True, exist_ok=True)
    records = []
    for p in inventory():
        name = str(p.relative_to(ROOT))
        try:
            records.append(record("原始 SVG", name, ET.parse(p).getroot()))
        except Exception as e:
            records.append(
                dict(group="原始 SVG", path=name, status="无法识别", note=str(e))
            )
    # Cached native extractions are optional. No Illustrator process is
    # started by this audit. Recreate the compatible pages by content hash.
    index = CACHE / "ai-index.jsonl"
    native = {
        p: (key, error.splitlines()[0] if error else "")
        for p, key, error in map(
            json.loads, index.read_text("utf8").splitlines() if index.exists() else []
        )
    }
    from scripts.illustrator.ai_boards import boards as extract_boards

    board_dir = CACHE / "boards"
    board_dir.mkdir(exist_ok=True)
    cache = {}
    cache_file = board_dir / "audit-index.json"
    if cache_file.exists():
        cache = json.loads(cache_file.read_text("utf8"))
    version = sha256(
        (ROOT / "scripts/illustrator/ai_boards.py").read_bytes()
    ).hexdigest()
    if cache.get("version") != version:
        cache = {"version": version}
    tested = {}
    for p in sorted((ROOT / "AI").rglob("*.ai")):
        name = str(p.relative_to(ROOT))
        key = sha256(p.read_bytes()).hexdigest()
        if key not in tested:
            rows = []
            if key not in cache or any(
                not (board_dir / file).exists() for file in cache[key]
            ):
                files = []
                try:
                    for i, root in enumerate(extract_boards(p)):
                        dst = board_dir / f"{key}-{i}.svg"
                        ET.ElementTree(root).write(dst, encoding="utf-8")
                        files.append(dst.name)
                    cache[key] = files
                except Exception as exc:
                    print(p.name, str(exc)[:100])
            files = cache.get(key, [])
            for filename in files if isinstance(files, list) else []:
                root = ET.parse(CACHE / "boards" / filename).getroot()
                item = record("AI 兼容页", name, root)
                item.update(
                    page=root.get("data-artboard"),
                    layer=root.get("data-layer"),
                    svg=filename,
                )
                rows.append(item)
            tested[key] = rows
        base = CACHE / "native" / (key + ".svg")
        if base.exists():
            row = record("AI 原生", name, ET.parse(base).getroot())
        else:
            error = native.get(name, (None, "暂未读取"))[1]
            row = dict(
                group="AI 原生",
                path=name,
                status="未提取",
                note=error.replace("Illustrator PANEL extraction failed: ERROR: ", ""),
            )
        # Report one status per source file. Keep alternate pages separate.
        native_status = row["status"]
        primary = [
            r
            for r in tested[key]
            if r["layer"] in {"panel", "01_panel", "panels", "pattern-pieces"}
        ]
        usable = [r for r in tested[key] if r["status"] == "自动完成"]
        if native_status in {"未提取", "需要配对", "无法识别", "缺少轮廓"}:
            options = primary if len(primary) == 1 else usable
            if len(options) == 1 and options[0]["status"] in (
                "自动完成",
                "已生成待核对",
                "试缝待确认",
            ):
                row = dict(options[0], path=name, group="AI 兼容页")
                if row["status"] == "自动完成":
                    row["status"] = "兼容页通过"
            elif tested[key]:
                row.update(
                    group="AI 兼容页",
                    status="选择画板" if len(tested[key]) > 1 else "需要配对",
                    note="多张候选画板，请按图选择"
                    if len(tested[key]) > 1
                    else tested[key][0].get("note", "需核对"),
                )
        row.update(
            native_status=native_status,
            native_attempt=name in native,
            archive=".bak" in p.parts,
            sha=key,
            boards=len(tested[key]),
            usable=[r["page"] for r in tested[key] if r["status"] == "自动完成"],
        )
        records.append(row)
    cache_file.write_text(json.dumps(cache), encoding="utf8")
    boards = [r for v in tested.values() for r in v]
    (CACHE / "scan.json").write_text(
        json.dumps(dict(records=records, boards=boards), ensure_ascii=False),
        encoding="utf8",
    )
    print(Counter((row["group"], row["status"]) for row in records))
    print("AI pages", Counter(r["status"] for r in boards))
    return records, boards


if __name__ == "__main__":
    scan()
