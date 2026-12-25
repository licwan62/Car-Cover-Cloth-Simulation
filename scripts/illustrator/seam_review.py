"""Local suggestions for interactive review only. Never commit a guess on import."""

import itertools
from copy import deepcopy
from math import dist

if __package__:
    from .assembly_order import compile_order
    from .pattern_graph import opposite
    from .reconstructed_seams import (
        CRESCENT_TOLERANCE_MM,
        SIDE_REVIEW_MM,
        side_ease,
        MIN_LENGTH_RATIO,
    )
else:
    from assembly_order import compile_order
    from pattern_graph import opposite
    from reconstructed_seams import (
        CRESCENT_TOLERANCE_MM,
        SIDE_REVIEW_MM,
        side_ease,
        MIN_LENGTH_RATIO,
    )


def garment(g):
    panels = g.initial["panels"]
    center = next(p["source"] for p in panels if p["role"] == "CENTER")
    l, t, r, b = g.box[center]
    if len(g.mm[center]) != 4 or r - l < 2 * (b - t):
        return
    row = [center]
    sides = {}
    for role, y in (("UPPER", t), ("LOWER", b)):
        side = {"flank": [], "left_strip": None, "right_strip": None}
        sides[role.lower()] = side
        for p in panels:
            k = p["source"]
            if p["role"] != role:
                continue
            x, top, u, bottom = g.box[k]
            if u - x >= (r - l) * 0.5:
                side["flank"].append(k)
                continue
            if min(abs(y - top), abs(y - bottom)) > 2:
                return
            end = (
                "left_strip"
                if abs(x - l) < 2
                else "right_strip"
                if abs(u - r) < 2
                else None
            )
            if not end or side[end]:
                return
            side[end] = k
        side["flank"].sort(key=lambda k: abs(g.box[k][1] - y), reverse=True)
        if not 1 <= len(side["flank"]) <= 2:
            return
    row.extend(p["source"] for p in panels if p["role"] in ("LEFTEND", "RIGHTEND"))
    row.sort(key=lambda k: g.box[k][0])
    if len(row) != len(panels) - sum(
        len(s["flank"]) + bool(s["left_strip"]) + bool(s["right_strip"])
        for s in sides.values()
    ):
        return
    pos = row.index(center)
    moons = {p["source"] for p in panels if p["crescent"]}
    if (
        pos == 0
        or pos == len(row) - 1
        or any(k not in row[1:-1] or abs(row.index(k) - pos) != 1 for k in moons)
    ):
        return
    if any(g.box[i][2] > g.box[j][0] + 0.1 for i, j in itertools.pairwise(row)):
        return
    specs = {
        k: [[*a, *b, n] for (a, b, _), n in zip(g.mm[k], g.length[k])] for k in g.mm
    }
    order = dict(
        center=center,
        spine=row,
        **sides,
        ignored=[],
        fit="keep",
        reason="按裁片位置拼接",
        firm=[p["source"] for p in panels if p["fabric"] == "firm"],
    )
    plan = compile_order(order, specs, g.front, crescents=moons)
    state = {k: plan[k] for k in ("panels", "seams", "hems")}
    state["panels"].sort(key=lambda p: p["source"])
    for pair in state["seams"]:
        if pair["a"][0]["start"] > pair["a"][0]["end"]:
            for key in ("a", "b"):
                pair[key] = opposite(pair[key])
    state["seams"].sort(key=lambda p: len(p["a"]) + len(p["b"]))
    return state


def nearby(g, state):
    """Only propose mutually unique, facing edges close in both end positions."""
    edges = list(g.remaining(state))
    matches = [[] for _ in edges]
    for i, s in enumerate(edges):
        a, *_, b = g.points(s)
        length = g.total([s])
        if length < 1:
            continue
        for j in range(i):
            other = edges[j]
            if other["source"] == s["source"]:
                continue
            p, *_, q = g.points(other)
            limit = min(length, g.total([other]))
            if max(dist(a, q), dist(b, p)) > limit * 0.45:
                continue
            if abs(length - g.total([other])) > limit * 0.03:
                continue
            matches[i].append(j)
            matches[j].append(i)
    for i, m in enumerate(matches):
        if len(m) == 1 and i < m[0] and matches[m[0]] == [i]:
            yield {"a": [edges[i]], "b": opposite([edges[m[0]]])}


def cap_fix(g, state, pair):
    """Offer only a centered rectangular end adjustment opposite a crescent."""
    panels = {p["source"]: p for p in state["panels"]}
    for side, other in (("a", "b"), ("b", "a")):
        if len(pair[side]) != 1 or not any(
            panels[s["source"]]["crescent"] for s in pair[other]
        ):
            continue
        edge = pair[side][0]
        k = edge["source"]
        if panels[k]["role"] not in ("LEFTEND", "RIGHTEND") or len(g.mm[k]) != 4:
            continue
        if any(
            c or min(abs(a[0] - b[0]), abs(a[1] - b[1])) > 0.01 for a, b, c in g.mm[k]
        ):
            continue
        a, *_, b = g.points(edge)
        height = g.box[k][3] - g.box[k][1]
        target = g.total(pair[other])
        if (
            abs(abs(a[1] - b[1]) - height) < 0.01
            and abs(target - height) <= 0.15 * height
        ):
            return k, height, target


def review_plan(g, use_saved=True):
    g.propose()
    if use_saved and g.path.is_file():
        try:
            return g.load(), "已保存的规则"
        except ValueError:
            pass
    for fn in (g.spine_plan, g.automatic, g.separated_row, lambda: garment(g)):
        try:
            plan = fn()
            if not plan:
                continue
            trial = deepcopy(plan)
            for pair in plan["seams"]:
                fix = cap_fix(g, plan, pair)
                if fix and abs(fix[1] - fix[2]) > CRESCENT_TOLERANCE_MM:
                    k, h, target = fix
                    trial.setdefault("cap_ratios", {})[str(k)] = target / h
            g.compile(trial)
            return plan, "按裁片位置和轮廓匹配"
        except (ValueError, IndexError, ZeroDivisionError):
            continue
    plan = deepcopy(g.initial)
    if not g.ambiguous:
        plan["seams"].extend(list(nearby(g, plan)))
    return plan, "按重合边和邻近边匹配"


def full_flank(state, pair):
    roles = {p["source"]: p["role"] for p in state["panels"]}
    a, b = ({roles[s["source"]] for s in pair[key]} for key in ("a", "b"))
    if "CENTER" in b:
        a, b = b, a
    return "CENTER" in a and b in ({"UPPER"}, {"LOWER"})


def review_reason(g, state, pair, partial=False):
    """Apply export limits, plus the stricter review threshold and endpoint check."""
    a, b = pair["a"], pair["b"]
    x, y = g.total(a), g.total(b)
    moons = {p["source"] for p in state["panels"] if p["crescent"]}
    has_moon = any(s["source"] in moons for s in a + b)
    limit = CRESCENT_TOLERANCE_MM if has_moon else max(x, y) * (1 - MIN_LENGTH_RATIO)
    if abs(x - y) > limit + 1e-9:
        return "长度超限"
    p, q = g.points(a[0])[0], g.points(a[-1])[-1]
    r, s = g.points(b[0])[0], g.points(b[-1])[-1]
    if dist(p, r) + dist(q, s) > dist(p, s) + dist(q, r) + SIDE_REVIEW_MM:
        return "核对方向"
    if abs(x - y) > SIDE_REVIEW_MM + 1e-9:
        if partial or has_moon or not full_flank(state, pair) or not side_ease(x, y):
            return "核对长度"
    if partial and pair not in g.initial["seams"]:
        return "邻近边待核对"
    return ""


def available(item, free):
    """A manual edit may consume all or part of a future suggestion."""
    for s in (
        item.get("a", [])
        + item.get("b", [])
        + ([item["span"]] if "span" in item else [])
    ):
        lo, hi = sorted((s["start"], s["end"]))
        covered = sum(
            max(0, min(e["end"], hi) - max(e["start"], lo))
            for e in free
            if e["source"] == s["source"]
        )
        if abs(covered - (hi - lo)) > 1e-9:
            return False
    return True
