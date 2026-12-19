"""Shared offline export and validation for automatic and user-edited seam plans."""

from collections import defaultdict
from math import ceil, dist, floor, isfinite

if __package__:
    from .reconstructed_layout import millimetre_pieces
    from .reconstructed_seams import (
        Run,
        flatten,
        stitch_writer,
        MIN_LENGTH_RATIO,
        SIDE_REVIEW_MM,
        CRESCENT_TOLERANCE_MM,
    )
else:
    from reconstructed_layout import millimetre_pieces
    from reconstructed_seams import (
        Run,
        flatten,
        stitch_writer,
        MIN_LENGTH_RATIO,
        SIDE_REVIEW_MM,
        CRESCENT_TOLERANCE_MM,
    )


def resize(segments, edit):
    xs, ys = zip(*flatten(segments))
    x, y = min(xs), min(ys)
    w, h = max(xs) - x, max(ys) - y
    dx, dy, dw, dh = (edit[k] for k in ("dx", "dy", "width_change", "height_change"))
    if min(w, h) <= 0 or any(
        type(v) not in (int, float) or not isfinite(v) or abs(v) > size * 0.15
        for v, size in ((dx, w), (dy, h), (dw, w), (dh, h))
    ):
        raise ValueError(f"图元 {edit['source']} 调整超限，原尺寸 {w:.3f} × {h:.3f} mm")

    def point(p):
        return p[0] + dx + (p[0] - x) * dw / w, p[1] + dy + (p[1] - y) * dh / h

    return [
        (point(a), point(b), tuple(map(point, c)) if c else None)
        for a, b, c in segments
    ]


def slice_points(segments, start, end):
    points = []
    for i in range(floor(start), ceil(end)):
        part = Run("", flatten([segments[i]]))
        lo = max(0, start - i) * part.length
        hi = min(1, end - i) * part.length
        if not points:
            points.append(part.at(lo))
        points.extend(p for p, s in zip(part.points, part.stations) if lo < s < hi)
        points.append(part.at(hi))
    return points


def endpoint_distances(a, b):
    """Compare the two ways of joining complete chains, including across panels."""
    p, q = a[0].points[0], a[-1].points[-1]
    r, s = b[0].points[0], b[-1].points[-1]
    return dist(p, r), dist(q, s), dist(p, s) + dist(q, r)


def export_plan(plan, elements, read, writer, feedback, model, aspect):
    output, add = writer()
    owners, raw, crescents = {}, {}, set()
    for panel in plan["panels"]:
        key, role = panel["source"], panel["role"]
        if key not in elements or key in owners:
            raise ValueError(f"无效或重复图元 {key}")
        owner = "CENTER" if role == "CENTER" else f"{role}{key}"
        owners[key] = owner
        if panel["crescent"]:
            crescents.add(owner)
        try:
            raw[key] = read(elements[key])
        except ValueError as exc:
            raise ValueError(f"图元 {key} 无法读取：{exc}") from exc
    skipped = [item["source"] for item in plan["ignored"]]
    if sorted(list(owners) + skipped) != sorted(elements):
        raise ValueError(
            f"逐项核对遗漏或重复图元，遗漏 {sorted(set(elements) - set(owners) - set(skipped))}"
        )
    if (
        list(owners.values()).count("CENTER") != 1
        or not plan["seams"]
        or not plan["hems"]
    ):
        raise ValueError("需要一个主顶片、缝线和下摆")
    if aspect:
        output.set("preserveAspectRatio", aspect)
    pieces = millimetre_pieces(output, raw)
    for key, segments in pieces.items():
        if any(
            not isfinite(v) or abs(v) > 1e6
            for a, b, c in segments
            for point in (a, b, *(c or ()))
            for v in point
        ):
            raise ValueError(f"图元 {key} 毫米坐标异常")
    output.set("data-stitch-layout", "reconstructed-mm")
    output.set("data-pattern-analysis", "svg")
    edited = set()
    for edit in plan["edits"]:
        key = edit["source"]
        if key not in pieces or key in edited:
            raise ValueError(f"无效或重复的改版图元 {key}")
        pieces[key] = resize(pieces[key], edit)
        edited.add(key)
    for panel in plan["panels"]:
        key = panel["source"]
        path = add("PANEL", "PANEL_" + owners[key], pieces[key], True)
        path.set("data-fabric", panel["fabric"])
        path.set("data-source", str(key))
        path.set("data-role", panel["role"])

    used = defaultdict(list)
    winding = {}
    for key, segments in pieces.items():
        pts = flatten(segments)
        area2 = sum(x * v - y * u for (x, y), (u, v) in zip(pts, pts[1:]))
        if abs(area2) < 1e-6:
            raise ValueError(f"图元 {key} 面积为零")
        winding[key] = 1 if area2 > 0 else -1

    def run(span):
        key = span["source"]
        if key not in pieces:
            raise ValueError(f"缝边引用未知裁片 {key}")
        n = len(pieces[key])
        a, b = (n if span[k] is None else span[k] for k in ("start", "end"))
        if not (0 <= a <= n and 0 <= b <= n and a != b):
            raise ValueError(f"图元 {key} 边界 {a}→{b} 无效，范围 0..{n}")
        lo, hi = sorted((a, b))
        used[key].append((lo, hi))
        pts = slice_points(pieces[key], lo, hi)
        return Run(owners[key], pts if a < b else pts[::-1])

    def chain(spans):
        runs = []
        for span in spans:
            part = run(span)
            if (
                runs
                and runs[-1].owner == part.owner
                and dist(runs[-1].points[-1], part.points[0]) < 1e-6
            ):
                part = Run(part.owner, runs.pop().points + part.points[1:])
            runs.append(part)
        if not runs:
            raise ValueError("空缝边链")
        return runs

    seams = [(chain(pair["a"]), chain(pair["b"])) for pair in plan["seams"]]
    hems = [(item["name"], run(item["span"])) for item in plan["hems"]]
    problems = []
    # Normalize for source winding so mirror exports and reversed paths agree.
    for i, pair in enumerate(plan["seams"], 1):
        directions = set()
        for label, sign in (("a", 1), ("b", -1)):
            for span in pair[label]:
                key = span["source"]
                n = len(pieces[key])
                start, end = (
                    n if span[k] is None else span[k] for k in ("start", "end")
                )
                directions.add(sign * winding[key] * (1 if start < end else -1))
        if len(directions) != 1:
            problems.append(f"第 {i} 组走向冲突，检查链内各段方向和两侧是否反向扭转")
    for key, segments in pieces.items():
        cursor = 0
        for start, end in sorted(used[key]):
            if start < cursor:
                problems.append(f"图元 {key} 重叠 {start}..{min(cursor, end)}")
            elif start > cursor:
                problems.append(f"图元 {key} 遗漏 {cursor}..{start}")
            cursor = max(cursor, end)
        if cursor != len(segments):
            problems.append(f"图元 {key} 遗漏 {cursor}→{len(segments)}")
    info = dict(
        reason=plan["reason"],
        chains=[],
        inset=0,
        original=0,
        side_review=SIDE_REVIEW_MM,
        crescent_limit=CRESCENT_TOLERANCE_MM,
        percent=round(100 * (1 - MIN_LENGTH_RATIO), 6),
    )
    if model is None:
        info["local_plan"] = plan
        output.set("data-pattern-analysis", "local")
    else:
        info.update(ai_model=model, ai_plan=plan)
    emit, hem = stitch_writer(add, info, crescents, [])
    for i, (a, b) in enumerate(seams, 1):
        start_gap, end_gap, opposite = endpoint_distances(a, b)
        if {r.owner for r in a} & {r.owner for r in b}:
            problems.append(f"第 {i} 组不能缝向自身")
            continue
        try:
            emit(a, b)
        except ValueError as exc:
            problems.append(f"第 {i} 组：{exc}")
            continue
        info["chains"][-1].update(
            start_gap=start_gap, end_gap=end_gap, opposite=opposite
        )
        if start_gap + end_gap > opposite + SIDE_REVIEW_MM:
            info.setdefault("orientation_warnings", []).append(
                f"第 {i} 组反接端距和更短（{opposite:.1f} / {start_gap + end_gap:.1f} mm），请检查走向"
            )
        for prefix, label in (("UPPER", "上侧"), ("LOWER", "下侧")):
            if any(r.owner == "CENTER" for r in a) and all(
                r.owner.startswith(prefix) for r in b
            ):
                info["chains"][-1]["side"] = label
    if problems:
        raise ValueError("\n".join(problems))
    graph = defaultdict(set)
    for a, b in zip(output[1][::2], output[1][1::2]):
        left, right = (el.get("id").split("_")[1] for el in (a, b))
        graph[left].add(right)
        graph[right].add(left)
    connected, todo = set(), ["CENTER"]
    while todo:
        key = todo.pop()
        connected.add(key)
        todo.extend(graph[key] - connected)
    if missing := set(owners.values()) - connected:
        raise ValueError(f"未连接到主顶片 {sorted(missing)}")
    names = set()
    for i, (name, part) in enumerate(hems, 1):
        label = "HEM_" + name
        if label in names or name == "EXTRA":
            label += f"_{i}"
        names.add(label)
        hem(label, part)
    check_rings(output)
    if feedback is not None:
        feedback.update(info)
    return output


def check_rings(output):
    """Blender joins the exported strokes on a 0.01 mm grid."""
    neighbors = defaultdict(lambda: defaultdict(set))
    for group in output[1:]:
        for path in group:
            owner = path.get("data-panel") or path.get("id").split("_")[1]
            points = [
                tuple(round(float(v), 2) for v in token[1:].split(","))
                for token in path.get("d").split()
            ]
            edges = neighbors[owner]
            for a, b in zip(points, points[1:]):
                if a == b or b in edges[a]:
                    raise ValueError(f"{owner} 在 {a} 存在过短或重合的缝段")
                edges[a].add(b)
                edges[b].add(a)
    for owner, edges in neighbors.items():
        todo = [next(iter(edges))]
        seen = set()
        while todo:
            point = todo.pop()
            seen.add(point)
            todo.extend(edges[point] - seen)
        if len(seen) != len(edges) or any(
            len(adjacent) != 2 for adjacent in edges.values()
        ):
            raise ValueError(f"{owner} 导出的缝边和下摆无法闭合成单一轮廓")


def measurements(elements, read, canvas, aspect):
    raw = {}
    for key, element in elements.items():
        try:
            raw[key] = read(element)
        except ValueError:
            continue
    if aspect:
        canvas.set("preserveAspectRatio", aspect)
    pieces = millimetre_pieces(canvas, raw)

    def measure(segment):
        a, b, _ = segment
        points = flatten([segment])
        length = sum(map(dist, points, points[1:]))
        return [round(v, 4) for v in (*a, *b, length)]

    return {key: list(map(measure, segments)) for key, segments in pieces.items()}
