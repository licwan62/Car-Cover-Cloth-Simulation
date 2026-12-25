"""Report calculated chain lengths separately from rounded SVG stitch paths."""

import json
from pathlib import Path
import xml.etree.ElementTree as ET
from html import escape
from math import dist


if __package__:
    from .reconstructed_seams import SIDE_EASE_RATIO, side_ease
else:
    from reconstructed_seams import SIDE_EASE_RATIO, side_ease


def side_warning(c, review):
    return (c["side"] and max(c["gap"], c["svg_gap"]) > review + 1e-9
            and not c.get("adaptive"))


def measure(path):
    points = [tuple(map(float, token[1:].split(","))) for token in path.get("d").split()]
    return sum(map(dist, points, points[1:]))


def span(chain):
    first, last = chain["start"], chain["end"]
    return f"S{first:03}" if first == last else f"S{first:03}–S{last:03}"


def adjustment_summary(data):
    def movement(dx):
        if round(dx, 2) == 0:
            return "未移动"
        return f"向{'左' if dx < 0 else '右'}移动 {abs(dx):.2f} mm"

    right = data.get("right_shift", 0)
    left = data["inset"] + right
    if right:
        return f"自适应调整，顶片左端{movement(left)}，右端{movement(right)}"
    return f"自适应调整，顶片{movement(left)}"


def movement_text(data):
    offset = data["inset"]
    right = data.get("right_shift", 0)
    if right:
        return f"左移 {-offset-right:.2f} mm，右端右移 {right:.2f} mm，边条同步移动"
    if not offset:
        return f"未移动（{data['reason']}）"
    note = "，左侧两块插片同步移动" if data.get("moved_strips") else ""
    return f"{'左移扩展' if offset < 0 else '右移缩短'} {abs(offset):.2f} mm{note}"


def summarize(data, seams, output, *, overwrite=True, groups=None):
    pairs = []
    warnings = data["warnings"] = []
    for left, right in zip(seams[::2], seams[1::2]):
        number, owner = left.get("id").split("_", 1)
        a, b = measure(left), measure(right)
        pairs.append(dict(number=number, left=owner, right=right.get("id").split("_", 1)[1],
                          a=a, b=b, gap=abs(a-b)))
    data["pairs"] = pairs
    inset, original = data["inset"], data["original"]
    movement = movement_text(data)
    lines = [f"顶片左端{movement}，长度 {original:.2f} → {original-inset:.2f} mm"]
    if "local_plan" in data:
        lines = [data["reason"]]
        warnings.extend(data.get("orientation_warnings", ()))
    if data.get("trial_changes"):
        warnings.append("试缝尺寸，裁剪前请核对")
        lines.extend(data["trial_changes"])
    if "ai_plan" in data:
        plan = data["ai_plan"]
        lines = [f"OpenAI {data['ai_model']} · {plan['reason']}"]
        lines.extend(f"图元 {p['source']} · {p['role']} · {p['fabric']}" for p in plan["panels"])
        lines.extend(f"忽略图元 {p['source']} · {p['reason']}" for p in plan["ignored"])
        lines.extend(f"图元 {e['source']} 平移 ({e['dx']}, {e['dy']}) mm，宽高变化 "
                     f"({e['width_change']}, {e['height_change']}) mm" for e in plan["edits"])
        warnings.append("AI 配对已通过长度校验，请在仿真中核对方向和接缝")
        warnings.extend(data.get("orientation_warnings", ()))
    chains = data["chains"]
    review = data["side_review"]
    for c in chains:
        group = pairs[c["start"]-1:c["end"]]
        c["svg_a"] = sum(p["a"] for p in group)
        c["svg_b"] = sum(p["b"] for p in group)
        c["svg_gap"] = abs(c["svg_a"] - c["svg_b"])
        if c["side"] and "ai_plan" in data:
            lines.append(f"{c['side']} 缝边 {c['a']:.2f} / {c['b']:.2f} mm，导出差 {c['svg_gap']:.2f} mm")
        elif c["side"]:
            c["before"] = c["a"] + inset
            lines.append(f"{c['side']} 红 {c['before']:.2f} → {c['a']:.2f}，"
                         f"绿 {c['b']:.2f}，导出差 {c['svg_gap']:.2f} mm")
        c["adaptive"] = bool(
            "local_plan" in data and c["side"] and not c["crescent"]
            and c["gap"] > review + 1e-9 and side_ease(c["a"], c["b"])
            and side_ease(c["svg_a"], c["svg_b"])
            and c["start_gap"] + c["end_gap"] <= c["opposite"] + review
        )
        if c["adaptive"]:
            lines.append(f"{c['side']}按弧长自适应，保留原尺寸，差值 {c['gap']:.2f} mm")
        if side_warning(c, review):
            warnings.append(f"{c['side']} {span(c)} 轮廓差 {c['gap']:.2f} mm，"
                            f"导出差 {c['svg_gap']:.2f} mm，超过 {review:g} mm 提醒值")
        if c["svg_gap"] > c["limit"] + 1e-9:
            warnings.append(f"{span(c)} 导出差 {c['svg_gap']:.2f} mm，超过整组限值 {c['limit']:.2f} mm")
    inserts = [c for c in chains if c["crescent"]]
    if inserts:
        peak = max(inserts, key=lambda c: c["gap"])
        lines.append(f"月牙最大轮廓差 {peak['gap']:.2f} / {data['crescent_limit']:g} mm（{span(peak)}）")
    peak = max(pairs, key=lambda p: p["gap"])
    lines.append(f"单对导出最大差 {peak['gap']:.2f} mm（{peak['number']}）")
    lines.append(f"普通整组允许差为较长边的 {data['percent']:g}%，侧边超过 {review:g} mm 提醒，已按弧长自适应的本地侧围（差值 ≤ {SIDE_EASE_RATIO:.0%}）除外")
    report = output.with_name(output.stem + "_缝合报告.html")
    if groups is None and output.is_file():
        groups = ET.parse(output).getroot()
    content = render(data, output.name, seams, groups)
    try:
        with report.open("w" if overwrite else "x", encoding="utf-8") as stream:
            stream.write(content)
        data["report"] = str(report)
        lines.append(f"明细见 {report.name}")
    except OSError as error:
        warnings.append(f"报告未保存，{error}")
    return "\n".join(lines + ["请核对 " + w for w in warnings])


def dialog_summary(data):
    if "local_plan" in data:
        peak = max(p["gap"] for p in data["pairs"])
        msg = f"{data['reason']} · {len(data['pairs'])} 对缝线，最大导出差 {peak:.2f} mm"
        if data["warnings"]:
            msg += "\n" + data["warnings"][0]
        return msg
    """Keep the dialog short even when several chains need review."""
    if "ai_plan" in data:
        plan = data["ai_plan"]
        return (f"AI 识别 {len(plan['panels'])} 片，{len(data['pairs'])} 对缝线，"
                f"调整 {len(plan['edits'])} 片。\n{plan['reason']}\n请核对缝合报告及仿真。")
    lines = [f"顶片左端{movement_text(data)}"]
    if data.get("trial_changes"):
        lines.insert(0, "试缝版，裁剪前请核对尺寸")
    sides = [c for c in data["chains"] if c["side"]]
    review = data["side_review"]
    flagged = [c for c in sides if side_warning(c, review)]
    if flagged:
        gaps = "，".join(f"{c['side']} {max(c['gap'], c['svg_gap']):.2f}" for c in flagged)
        lines.append(f"侧边差值超过 {review:g} mm（{gaps} mm）")
    else:
        lines.append(f"侧边最大导出差 {max(c['svg_gap'] for c in sides):.2f} mm")
    over = [c for c in data["chains"] if c["svg_gap"] > c["limit"] + 1e-9]
    if over:
        lines.append(f"{len(over)} 组导出超限，请核对 {span(over[0])}")
    if not data.get("report"):
        lines.append("缝合报告未保存")
    return "\n".join(lines)


def page_header():
    html = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>缝合报告</title>
<style>body{margin:2vw;font:15px/1.65 "Microsoft YaHei",sans-serif;color:#183445}
h1{font-size:23px;overflow-wrap:anywhere}h2{font-size:19px;margin:26px 0 6px}
p{margin:4px 0}aside{background:#eaf5f7;padding:14px 20px;border-left:4px solid #087b76}
strong{display:block;color:#a0360b}div{overflow:auto}table{width:100%;border-collapse:collapse;
font-variant-numeric:tabular-nums}td,th{padding:6px 11px;text-align:right;white-space:nowrap;
border-bottom:1px solid #dfebef}th{background:#edf3f7}td:first-child,th:first-child{text-align:left}
tr:hover{background:#f3faf9}</style><body>"""
    return html


def render(data, name, seams, groups):
    """Embed just the generated geometry and stitch measurements, never source markup."""
    panels = {} if groups is None else {
        el.get("id").removeprefix("PANEL_"): el.get("d") for el in groups[0]}
    paths = {el.get("id"): el.get("d") for el in seams}
    issues = []
    for c in data["chains"]:
        direction = ("opposite" in c and
                     c["start_gap"] + c["end_gap"] > c["opposite"] + data["side_review"])
        over = c["svg_gap"] > c["limit"] + 1e-9
        if direction or over or side_warning(c, data["side_review"]):
            issues.append(dict(start=c["start"], end=c["end"], side=c["side"] or "拼接",
                               a=c["svg_a"], b=c["svg_b"], gap=c["svg_gap"],
                               direction=direction, over=over, limit=c["limit"]))
    pairs = []
    for p in data["pairs"]:
        n = p["number"]
        c = next(c for c in data["chains"] if c["start"] <= int(n[1:]) <= c["end"])
        flagged = (c["svg_gap"] > c["limit"] + 1e-9 or
                   side_warning(c, data["side_review"]))
        kind = ("review" if flagged else "crescent" if c["crescent"] else
                "side" if c["side"] else "join")
        pairs.append(dict(id=n, kind=kind, gap=round(p["gap"], 2),
                          owners=[p["left"], p["right"]],
                          paths=[paths[n + "_" + p[k]] for k in ("left", "right")]))
    view = dict(panels=panels, pairs=pairs, issues=issues, file=name, inset=data["inset"], rightShift=data.get("right_shift", 0),
                trial=data.get("trial_changes", []), cap=data.get("trial_cap"),
                warnings=data["warnings"], moved=data.get("moved_strips", []))
    template = Path(__file__).with_name("sewing_view.html").read_text("utf8")
    title = name.removesuffix(".svg").removesuffix("_sewing").replace("_", " ")
    return template.replace("__TITLE__", escape(title)).replace(
        "__DRAWING__", json.dumps(view, ensure_ascii=False).replace("<", "\\u003c"))


def batch_overview(results, folder):
    from pathlib import Path
    from urllib.parse import quote

    rows = []
    for result in results:
        name = escape(Path(result["source"]).name)
        d = result.get("feedback")
        if not d:
            message = escape(result.get("error", "无多裁片数据"))
            rows.append((0 if "error" in result else 3,
                         f"<tr><td>{name}</td><td colspan='7'>{message}</td></tr>"))
            continue
        if "report" in d:
            href = quote(Path(d["report"]).relative_to(folder.resolve()).as_posix())
            name = f'<a href="{href}">{name}</a>'
        peak = max(d["pairs"], key=lambda p: p["gap"])
        sides = [c for c in d["chains"] if c["side"]]
        priority = 0 if d["warnings"] else 1 if d["inset"] else 2
        state = ["<strong>待核对</strong>", "已调整", "未移动"][priority]
        cells = [name, state, movement_text(d) if d["inset"] else "—", f"{d['original']-d['inset']:.2f}",
                 *(f"{c['svg_gap']:.2f}" for c in sides), f"{peak['number']} · {peak['gap']:.2f}",
                 escape(" / ".join(d["warnings"]) or d["reason"])]
        if "local_plan" in d:
            cells[1] = state if d["warnings"] else d["reason"]
            cells[2:4] = ["—", "—"]
        if "ai_plan" in d:
            cells[2:4] = [f"调整 {len(d['ai_plan']['edits'])} 片", "—", "—", "—"]
        rows.append((priority, "<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>"))
    path = folder / "批量缝合报告.html"
    html = page_header() + "<h1>批量缝合报告 · mm</h1><p>按待核对、已调整、未移动排列。点击文件名查看轮廓长度、容差及每对缝线。</p>"
    html += "<div><table><thead><tr>" + "".join(f"<th>{v}</th>" for v in
        ("文件", "状态", "顶片左端", "最终顶片长度", "上侧导出差", "下侧导出差", "最大单对差", "说明")) + "</tr></thead><tbody>"
    html += "".join(row for _, row in sorted(rows, key=lambda r: r[0]))
    path.write_text(html + "</tbody></table></div></body></html>", encoding="utf8")
    return path
