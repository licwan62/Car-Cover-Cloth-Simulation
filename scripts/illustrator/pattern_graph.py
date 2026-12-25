"""Local panel graph, contact matching, and reusable boundary rules.

Canonical contours run clockwise in SVG coordinates. A station i+t denotes
fraction t of segment i's arc length. The editor and exporter share this unit.
"""

from collections import defaultdict
from copy import copy, deepcopy
from hashlib import sha256
import json
from math import dist, hypot
import os
from pathlib import Path
import re
import tempfile

if __package__:
    from .sewing_plan import export_plan, slice_points, resize
    from .reconstructed_layout import millimetre_pieces, is_grey
    from .reconstructed_seams import Run, flatten
else:
    from sewing_plan import export_plan, slice_points, resize
    from reconstructed_layout import millimetre_pieces, is_grey
    from reconstructed_seams import Run, flatten

RULE_DIR = Path(__file__).resolve().parents[2] / "config" / "sewing_rules"
ROLES = ("CENTER", "TOP", "UPPER", "LOWER", "LEFTEND", "RIGHTEND", "IGNORE")
HEMS = ("TOP_FRONT", "TOP_REAR", "LEFT", "RIGHT", "EXTRA")
VERSION = 1


def canonical(seg):
    pts = flatten(seg)
    if sum(x * v - y * u for (x, y), (u, v) in zip(pts, pts[1:])) < 0:
        seg = [(b, a, c[::-1] if c else None) for a, b, c in reversed(seg)]
    start = min(range(len(seg)), key=lambda i: seg[i][0])
    return seg[start:] + seg[:start]


def bounds(seg):
    xs, ys = zip(*flatten(seg))
    return min(xs), min(ys), max(xs), max(ys)


def collect(root, read):
    """Only explicit drawing layers constrain discovery. Never silently
    substitute a subset for a malformed or compound closed path."""
    layers = [
        e
        for e in root.iter()
        if e.get("id") in {"Pattern-pieces", "PANEL", "Panels", "01_PANEL"}
    ]
    layer = next((e for e in layers if e.get("id") == "Pattern-pieces"), None)
    if layer is None:
        layer = layers[0] if layers else root
    items = []

    def visit(el, fill=""):
        tag = el.tag.split("}")[-1]
        if tag in {"defs", "marker", "symbol", "clipPath", "pattern", "mask"} or (
            tag == "g" and el.get("id") in {"Dimensions", "pics", "HEM", "SEAM"}
        ):
            return
        style = dict(re.findall(r"([\w-]+)\s*:\s*([^;]+)", el.get("style", "")))
        if any(
            style.get(k, el.get(k)) == v
            for k, v in (("display", "none"), ("visibility", "hidden"))
        ):
            return
        fill = style.get("fill", el.get("fill", fill))
        if tag in {"path", "rect", "polygon"}:
            try:
                seg = read(el)
            except ValueError as err:
                if (
                    tag == "path"
                    and "closed, non-degenerate" in str(err)
                    and not el.get("d", "").strip().lower().endswith("z")
                ):
                    return
                raise
            if seg:
                items.append((canonical(seg), is_grey(fill)))
        elif tag in {"svg", "g", "switch"}:
            for child in el:
                visit(child, fill)
        elif tag in {"use", "circle", "ellipse"}:
            raise ValueError("请先将引用、圆形或椭圆扩展为独立路径")

    visit(layer)
    if not items:
        raise ValueError("没有可配对的闭合轮廓")
    return sorted(items, key=lambda item: (bounds(item[0]), repr(item)))


def span(k, a, b):
    return dict(source=k, start=a, end=b)


def opposite(chain):
    return [span(s["source"], s["end"], s["start"]) for s in reversed(chain)]


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Pattern:
    def __init__(self, root, reader, writer, front):
        self.writer, self.front = writer, front
        self.aspect = root.get("preserveAspectRatio")
        items = collect(root, reader(root))
        raw = {i: s for i, (s, _) in enumerate(items, 1)}
        canvas, _ = writer()
        if self.aspect:
            canvas.set("preserveAspectRatio", self.aspect)
        self.mm = millimetre_pieces(canvas, raw)
        self.raw = raw
        self.box = {k: bounds(s) for k, s in self.mm.items()}
        self.length = {
            k: [Run("", flatten([s])).length for s in seg] for k, seg in self.mm.items()
        }
        self.geometry = {}
        l, t = (
            min(b[0] for b in self.box.values()),
            min(b[1] for b in self.box.values()),
        )
        scale = max(max(b[2] - l, b[3] - t) for b in self.box.values())
        if not scale:
            raise ValueError("无有效裁片")

        def norm(pt):
            return [round((pt[0] - l) / scale, 8), round((pt[1] - t) / scale, 8)]

        signature = [
            VERSION,
            front,
            [
                [
                    firm,
                    [[norm(p) for p in (a, b, *(c or ()))] for a, b, c in self.mm[k]],
                ]
                for k, (_, firm) in enumerate(items, 1)
            ],
        ]
        self.key = sha256(json.dumps(signature).encode()).hexdigest()
        self.path = RULE_DIR / (self.key + ".json")

        def score(k):
            x, y, u, v = self.box[k]
            return (u - x) * (v - y)

        center = max(self.mm, key=score)
        x, y, u, v = self.box[center]

        def role(k):
            a, b, c, d = self.box[k]
            if k == center:
                return "CENTER"
            if d <= y + 0.05:
                return "UPPER"
            if b >= v - 0.05:
                return "LOWER"
            if c <= x + 0.05:
                return "LEFTEND"
            if a >= u - 0.05:
                return "RIGHTEND"
            return "TOP"

        self.initial = dict(
            panels=[
                dict(
                    source=k,
                    role=role(k),
                    fabric="firm" if firm else "soft",
                    crescent=(
                        len(seg) == 3 and sum(c is not None for _, _, c in seg) == 2
                    ),
                )
                for k, (seg, firm) in enumerate(items, 1)
            ],
            seams=[],
            hems=[],
        )
        self.ambiguous = False
        self.prepared = False

    def points(self, s):
        a, b = s["start"], s["end"]
        key = (s["source"], min(a, b), max(a, b))
        if key not in self.geometry:
            self.geometry[key] = slice_points(self.mm[key[0]], key[1], key[2])
        pts = self.geometry[key]
        return pts if a < b else pts[::-1]

    def total(self, chain):
        return sum(Run("", self.points(s)).length for s in chain)

    def remaining(self, state):
        used = defaultdict(list)
        for pair in state["seams"]:
            for s in pair["a"] + pair["b"]:
                used[s["source"]].append(sorted((s["start"], s["end"])))
        for h in state["hems"]:
            s = h["span"]
            used[s["source"]].append(sorted((s["start"], s["end"])))
        for panel in state["panels"]:
            if panel["role"] == "IGNORE":
                continue
            k = panel["source"]
            for i in range(len(self.mm[k])):
                cursor = i
                for a, b in sorted(used[k]):
                    if b <= cursor or a >= i + 1:
                        continue
                    if cursor < a:
                        yield span(k, cursor, a)
                    cursor = max(cursor, b)
                if cursor < i + 1:
                    yield span(k, cursor, i + 1)

    def hem_name(self, s):
        a, *_, b = self.points(s)
        if abs(b[0] - a[0]) >= abs(b[1] - a[1]):
            return "LEFT" if b[0] > a[0] else "RIGHT"
        return "TOP_FRONT" if (b[1] > a[1]) == (self.front == "right") else "TOP_REAR"

    def propose(self):
        if self.prepared:
            return
        self.prepared = True
        # Split coincident straight edges at projected contact endpoints.
        # Retain only mutual single candidates; a third layer is ambiguous.
        edges = [
            (k, i, a, b, c)
            for k, segs in self.mm.items()
            for i, (a, b, c) in enumerate(segs)
        ]
        contacts = []
        for j, (k, i, a, b, c) in enumerate(edges):
            for m, h, p, q, d in edges[j + 1 :]:
                if m == k:
                    continue
                if c or d:
                    if (
                        c
                        and d
                        and max(
                            dist(x, y) for x, y in zip((a, *c, b), (q, *d[::-1], p))
                        )
                        < 0.05
                    ):
                        contacts.append((span(k, i, i + 1), span(m, h + 1, h)))
                    continue
                if max(a[0], b[0]) + 0.05 < min(p[0], q[0]) or max(
                    p[0], q[0]
                ) + 0.05 < min(a[0], b[0]):
                    continue
                dx, dy = b[0] - a[0], b[1] - a[1]
                length = hypot(dx, dy)
                if (
                    length < 0.1
                    or max(abs((r[0] - a[0]) * dy - (r[1] - a[1]) * dx) for r in (p, q))
                    > 0.05 * length
                ):
                    continue
                start, stop = [
                    ((r[0] - a[0]) * dx + (r[1] - a[1]) * dy) / length**2
                    for r in (p, q)
                ]
                lo, hi = max(stop, 0), min(start, 1)
                if (hi - lo) * length < 0.1:
                    continue

                def snap(t, n):
                    return (
                        0 if t * n < 0.05 else 1 if (1 - t) * n < 0.05 else round(t, 10)
                    )

                other = dist(p, q)
                contacts.append(
                    (
                        span(k, i + snap(lo, length), i + snap(hi, length)),
                        span(
                            m,
                            h + snap((start - lo) / (start - stop), other),
                            h + snap((start - hi) / (start - stop), other),
                        ),
                    )
                )
        occupied = defaultdict(list)
        conflict = set()
        for j, pair in enumerate(contacts):
            for s in pair:
                a, b = sorted((s["start"], s["end"]))
                for l, r, n in occupied[s["source"]]:
                    if max(a, l) < min(b, r):
                        conflict.update((j, n))
                occupied[s["source"]].append((a, b, j))
        self.initial["seams"] = [
            dict(a=[a], b=[b]) for j, (a, b) in enumerate(contacts) if j not in conflict
        ]
        self.ambiguous = bool(conflict)

    def automatic(self):
        # A complete rectangular tiling has an unambiguous exterior.
        # Gaps, holes, loose panels and non-outer free edges need review.
        self.propose()
        if self.ambiguous or not self.initial["seams"]:
            return
        state = deepcopy(self.initial)
        x, y, u, v = zip(*self.box.values())
        limits = ((min(x), max(u)), (min(y), max(v)))
        for s in self.remaining(self.initial):
            pts = self.points(s)
            if not any(
                all(abs(p[axis] - bound) < 0.05 for p in pts)
                for axis in (0, 1)
                for bound in limits[axis]
            ):
                return
            state["hems"].append(dict(name=self.hem_name(s), span=s))
        return state

    def separated_row(self):
        """Join a single aligned run only when adjacent full edges face each
        other across a small gap. No nearest-length guessing across the sheet."""
        if len(self.mm) < 2 or self.ambiguous:
            return
        for axis in (0, 1):
            order = sorted(self.mm, key=lambda k: self.box[k][axis])
            first = self.box[order[0]]
            if any(
                abs(self.box[k][j] - first[j]) > 0.05
                for k in order
                for j in (1 - axis, 3 - axis)
            ):
                continue
            width = first[3 - axis] - first[1 - axis]
            if any(
                not -0.01 <= self.box[b][axis] - self.box[a][axis + 2] <= 0.05 * width
                for a, b in zip(order, order[1:])
            ):
                continue
            if any(
                len(parts) != 4
                or any(
                    c or min(abs(a[0] - b[0]), abs(a[1] - b[1])) > 0.01
                    for a, b, c in parts
                )
                for parts in self.mm.values()
            ):
                continue
            state = deepcopy(self.initial)
            state["seams"] = []
            for a, b in zip(order, order[1:]):
                i, j = (1, 3) if axis == 0 else (2, 0)
                state["seams"].append(
                    dict(a=[span(a, i, i + 1)], b=[span(b, j + 1, j)])
                )
            state["hems"] = [
                dict(name=self.hem_name(s), span=s) for s in self.remaining(state)
            ]
            return state

    def cap_edits(self, state):
        # Store ratios so a rule also works on a uniformly rescaled drawing.
        for key, ratio in state.get("cap_ratios", {}).items():
            k = int(key)
            if k not in self.box or not 0.85 <= ratio <= 1.15:
                raise ValueError("端片高度调整超限")
            _, top, _, bottom = self.box[k]
            change = (bottom - top) * (ratio - 1)
            yield dict(
                source=k, dx=0, dy=-change / 2, width_change=0, height_change=change
            )

    def preview(self, state):
        if not state.get("cap_ratios"):
            return self
        view = copy(self)
        view.mm, view.box, view.geometry = self.mm.copy(), self.box.copy(), {}
        for edit in self.cap_edits(state):
            k = edit["source"]
            view.mm[k] = resize(self.mm[k], edit)
            view.box[k] = bounds(view.mm[k])
        return view

    def compile(self, state, feedback=None, mode="手动配对"):
        panels = state["panels"]
        if sorted(p["source"] for p in panels) != list(self.mm):
            raise ValueError("规则与裁片数量不匹配")
        if any(
            p["role"] not in ROLES or p["fabric"] not in ("firm", "soft")
            for p in panels
        ):
            raise ValueError("未知裁片角色或材质")
        if any(h["name"] not in HEMS for h in state["hems"]):
            raise ValueError("未知下摆位置")
        plan = dict(
            panels=[p for p in panels if p["role"] != "IGNORE"],
            ignored=[
                dict(source=p["source"], reason="手动排除")
                for p in panels
                if p["role"] == "IGNORE"
            ],
            seams=state["seams"],
            hems=state["hems"],
            edits=list(self.cap_edits(state)),
            reason=mode,
        )
        for pair in plan["seams"]:
            for side in ("a", "b"):
                for s in pair[side]:
                    if s["source"] not in self.mm or not all(
                        0 <= s[k] <= len(self.mm[s["source"]]) for k in ("start", "end")
                    ):
                        raise ValueError("配对规则中的分割点超出轮廓")
            for chain in (pair["a"], pair["b"]):
                for a, b in zip(chain, chain[1:]):
                    if (
                        a["source"] == b["source"]
                        and dist(self.points(a)[-1], self.points(b)[0]) > 0.01
                    ):
                        raise ValueError("同一裁片的缝线不连续，请按顺序选择相邻边")
        info = {}
        out = export_plan(
            plan, self.raw, lambda s: s, self.writer, info, None, self.aspect
        )
        if feedback is not None:
            feedback.update(info)
        return out

    def save(self, state):
        self.compile(state)
        atomic_write(self.path, dict(version=VERSION, signature=self.key, state=state))

    def load(self):
        try:
            doc = json.loads(self.path.read_text(encoding="utf8"))
            if doc["version"] != VERSION or doc["signature"] != self.key:
                raise ValueError("版型签名不匹配")
            self.compile(doc["state"])
            return doc["state"]
        except (
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            ValueError,
            OSError,
        ) as e:
            raise ValueError(f"规则未通过复核，请重新配对：{e}") from e

    def spine_plan(self):
        """Find a longitudinal row of any length between two complete flanks."""
        if __package__:
            from .assembly_order import compile_order
        else:
            from assembly_order import compile_order
        if len(self.mm) < 4:
            return
        candidates = []
        for k, b in self.box.items():
            if len(self.mm[k]) != 4 or b[2] - b[0] <= 2 * (b[3] - b[1]):
                continue
            if any(
                c or min(abs(a[0] - z[0]), abs(a[1] - z[1])) > 0.05
                for a, z, c in self.mm[k]
            ):
                continue
            upper = []
            lower = []
            row = []
            for j, (l, t, r, u) in self.box.items():
                if u <= b[1] + 0.05:
                    upper.append(j)
                elif t >= b[3] - 0.05:
                    lower.append(j)
                else:
                    row.append(j)
            if len(upper) != 1 or len(lower) != 1:
                continue
            row.sort(key=lambda j: self.box[j][0])
            if any(
                self.box[i][2] > self.box[j][0] + 0.05 for i, j in zip(row, row[1:])
            ):
                continue
            if any(
                self.box[j][2] - self.box[j][0] >= b[2] - b[0] for j in row if j != k
            ):
                continue
            if any(
                self.box[j][2] - self.box[j][0] < (b[2] - b[0]) * 0.5
                for j in upper + lower
            ):
                continue
            candidates.append((k, upper, lower, row))
        if len(candidates) != 1:
            return
        k, up, down, row = candidates[0]
        specs = {
            j: [[*a, *b, n] for (a, b, _), n in zip(self.mm[j], self.length[j])]
            for j in self.mm
        }

        def side(keys):
            return dict(flank=keys, left_strip=None, right_strip=None)

        order = dict(
            center=k,
            spine=row,
            upper=side(up),
            lower=side(down),
            ignored=[],
            firm=[p["source"] for p in self.initial["panels"] if p["fabric"] == "firm"],
            fit="keep",
            reason="纵向拼接",
        )
        plan = compile_order(order, specs, self.front)
        if any(
            abs(self.total(pair["a"]) - self.total(pair["b"])) > 10
            for pair in plan["seams"]
        ):
            return
        return {field: plan[field] for field in ("panels", "seams", "hems")}

    def solve(self, feedback):
        if self.path.is_file():
            return self.compile(self.load(), feedback, "复用本地规则")
        for propose in (self.spine_plan, self.automatic, self.separated_row):
            try:
                state = propose()
                if state is not None:
                    return self.compile(state, feedback, "几何自动配对")
            except (ValueError, IndexError, ZeroDivisionError):
                continue
        # A single center shift cannot fit asymmetric flanks. Use the same
        # validated, unmodified contours as the editor when no review remains.
        if __package__:
            from .seam_review import garment, review_reason, full_flank, SIDE_REVIEW_MM
        else:
            from seam_review import garment, review_reason, full_flank, SIDE_REVIEW_MM
        try:
            state = garment(self)
            if state and any(
                full_flank(state, pair)
                and abs(self.total(pair["a"]) - self.total(pair["b"])) > SIDE_REVIEW_MM
                for pair in state["seams"]
            ) and not any(review_reason(self, state, pair) for pair in state["seams"]):
                return self.compile(state, feedback, "侧围按弧长自适应")
        except (ValueError, IndexError, ZeroDivisionError, StopIteration):
            pass
        raise ValueError(f"识别到 {len(self.mm)} 块裁片，需要确认剩余缝边")
