"""Compile model-selected panel sequences into ranges on original SVG contours."""

from math import dist


def span(key, a, b):
    return dict(source=key, start=a, end=b)


def route(key, points, start, end, forward=True):
    """Follow the specified contour orientation, splitting at the SVG origin."""
    n = len(points)
    if not forward:
        return [
            span(key, s["end"], s["start"])
            for s in reversed(route(key, points, end, start))
        ]
    if start == end:
        raise ValueError(f"图元 {key} 的两端重合")
    if start < end:
        return [span(key, start, end)]
    result = [span(key, start, n)]
    if end:
        result.append(span(key, 0, end))
    return result


def compile_order(order, measurements, front, *, crescents=()):
    """Model chooses the order, contacts, material, hems and fitting strategy."""
    spine = order["spine"]
    center = order["center"]
    pieces = dict(measurements)
    if center not in spine or not spine:
        raise ValueError("纵向拼接链缺主顶片")
    pos = spine.index(center)
    panels, seams, hems = [], [], []

    def panel(key, role):
        panels.append(
            dict(
                source=key,
                role=role,
                crescent=key in crescents,
                fabric="firm" if key in order["firm"] else "soft",
            )
        )

    def sew(a, b):
        seams.append(dict(a=a, b=b))

    def hem(name, runs):
        for run in runs:
            hems.append(dict(name=name, span=run))

    def horizontal(key):
        return [
            j
            for j, (x, y, u, v, l) in enumerate(pieces[key])
            if abs(v - y) < 0.1 and l > 0.1
        ]

    def lr(key, j):
        x, _, u, _, _ = pieces[key][j]
        return (j, j + 1) if x < u else (j + 1, j)

    def corner_edges(key):
        pts = [s[:2] for s in pieces[key]]
        if key in crescents:
            # Clockwise crescent: the arc and chord meet at both tips.
            top = min(range(len(pts)), key=lambda i: pts[i][1])
            bottom = max(range(len(pts)), key=lambda i: pts[i][1])
            return [
                [],
                route(key, pts, top, bottom),
                [],
                route(key, pts, top, bottom, False),
            ]
        xs, ys = zip(*pts)

        # Four flanks between the corners may each contain many curves.
        def nearest(x, y):
            return min(range(len(pts)), key=lambda i: dist(pts[i], (x, y)))

        tl, tr, br, bl = [
            nearest(x, y)
            for x, y in [
                (min(xs), min(ys)),
                (max(xs), min(ys)),
                (max(xs), max(ys)),
                (min(xs), max(ys)),
            ]
        ]
        # On a tapered end panel a shoulder vertex can be closer to the
        # bounding-box corner than the tip of the actual joining edge.
        def vertical_edge(x, top, bottom):
            for i, (a, b, u, v, length) in enumerate(pieces[key]):
                if (
                    max(abs(a - x), abs(u - x)) < 0.1
                    and abs(v - b) > (max(ys) - min(ys)) / 2
                    and abs(length - abs(v - b)) < 0.1
                ):
                    j = (i + 1) % len(pts)
                    return (i, j) if b < v else (j, i)
            return top, bottom

        tl, bl = vertical_edge(min(xs), tl, bl)
        tr, br = vertical_edge(max(xs), tr, br)
        if len({tl, tr, br, bl}) != 4:
            raise ValueError(f"图元 {key} 无法定位四角")
        cw = (tr - tl) % len(pts) < (br - tl) % len(pts) < (bl - tl) % len(pts)
        return [
            route(key, pts, tl, tr, cw),
            route(key, pts, tr, br, cw),
            route(key, pts, bl, br, not cw),
            route(key, pts, tl, bl, not cw),
        ]

    edges = {key: corner_edges(key) for key in spine}
    for i, key in enumerate(spine):
        panel(key, "CENTER" if key == center else "LEFTEND" if i < pos else "RIGHTEND")

    def length(chain):
        total = 0
        for s in chain:
            lo, hi = sorted((s["start"], s["end"]))
            for i, segment in enumerate(pieces[s["source"]]):
                total += segment[4] * max(0, min(hi, i + 1) - max(lo, i))
        return total

    # The model orders each side from the outer hem towards the roof.
    def flank(keys, name):
        if not 1 <= len(keys) <= 2:
            raise ValueError("侧围需为整片或主体加增强片")
        for k in keys:
            panel(k, name)
        k = keys[0]
        pts = pieces[k]
        h = max(
            horizontal(k),
            key=lambda i: (pts[i][4], pts[i][1] * (-1 if name == "UPPER" else 1)),
        )
        left, right = lr(k, h)
        hem("LEFT" if name == "UPPER" else "RIGHT", [span(k, left, right)])
        left %= len(pts)
        right %= len(pts)
        forward = left == (right + 1) % len(pts)
        if len(keys) == 1:
            return route(k, pts, left, right, forward)
        patch = keys[1]
        base = max(horizontal(patch), key=lambda j: pieces[patch][j][4])
        a, b = lr(patch, base)

        # Match the two facing edges specified by the model, not a distant parallel edge.
        def cost(j):
            x, y = lr(k, j)
            return sum(
                dist(pts[i % len(pts)][:2], pieces[patch][u % len(pieces[patch])][:2])
                for i, u in ((x, a), (y, b))
            )

        joint = min((j for j in horizontal(k) if j != h), key=cost)
        u, v = lr(k, joint)
        sew([span(k, u, v)], [span(patch, a, b)])
        n = len(pieces[patch])
        return (
            route(k, pts, left, u % len(pts), forward)
            + route(patch, pieces[patch], a % n, b % n, a > b)
            + route(k, pts, v % len(pts), right, forward)
        )

    sides = []
    cuts = {}
    cap = {1: [], 3: []}
    for side, index in (("upper", 0), ("lower", 2)):
        spec = order[side]
        border = flank(spec["flank"], side.upper())
        roof = []
        for key in spine:
            if key != center:
                roof.extend(edges[key][index])
                continue
            full = edges[key][index]
            if not spec["left_strip"] and not spec["right_strip"]:
                roof.extend(full)
                continue
            if len(full) != 1:
                raise ValueError("带插条顶片需要直线接边")
            a, b = full[0]["start"], full[0]["end"]
            width = length(full)
            left, right = a, b
            trailing = []
            for label, end in (("left_strip", 3), ("right_strip", 1)):
                strip = spec[label]
                if strip is None:
                    continue
                panel(strip, "TOP")
                pts = pieces[strip]
                j = max(horizontal(strip), key=lambda i: pts[i][4])
                x, y = lr(strip, j)
                tip = max(
                    range(len(pts)),
                    key=lambda i: (
                        abs(pts[i][3] - pts[i][1])
                        if abs(pts[i][0] - pts[i][2]) < 0.1
                        else 0
                    ),
                )
                if tip == j or abs(pts[tip][0] - pts[tip][2]) >= 0.1:
                    raise ValueError(f"插条 {strip} 无竖向端边")
                start, stop = (
                    (tip, tip + 1) if pts[tip][1] < pts[tip][3] else (tip + 1, tip)
                )
                cap[end].append(span(strip, start, stop))
                fraction = pts[j][4] / width
                n = len(pts)
                if end == 1:
                    right = b - (b - a) * fraction
                    cuts[right] = (b, a, pts[j][4])
                    attach = span(center, right, b)
                    outer = start if index == 0 else stop
                    trailing = route(strip, pts, x % n, outer % n, x > y)
                else:
                    left = a + (b - a) * fraction
                    cuts[left] = (a, b, pts[j][4])
                    attach = span(center, a, left)
                    outer = start if index == 0 else stop
                    roof.extend(route(strip, pts, outer % n, y % n, x > y))
                sew([attach], [span(strip, x, y)])
            if (right - left) * (b - a) <= 0:
                raise ValueError("插条重叠")
            roof.extend([span(center, left, right), *trailing])
        sides.append((roof, border))
        sew(roof, border)

    for end in (1, 3):
        if cap[end]:
            if len(cap[end]) != 2:
                raise ValueError("端部插条需上下配对")
            neighbor = spine[pos + (1 if end == 1 else -1)] if crescents else center
            target = neighbor if neighbor in crescents else center
            edges[target][end] = cap[end][:1] + edges[target][end] + cap[end][1:]
    for a, b in zip(spine, spine[1:]):
        sew(edges[a][1], edges[b][3])
    for key, end, is_front in (
        (spine[0], 3, front == "left"),
        (spine[-1], 1, front == "right"),
    ):
        hem("TOP_FRONT" if is_front else "TOP_REAR", edges[key][end])

    edits = []
    if order["fit"] == "balance":
        gaps = [length(a) - length(b) for a, b in sides]
        shift = sum(gaps) / 2
        if abs(gaps[0] - gaps[1]) > 20:
            raise ValueError(f"两侧余差 {gaps} 无法同步调整")
        if abs(shift) > 0.001:
            if (
                len(pieces[center]) != 4
                or len(horizontal(center)) != 2
                or any(
                    abs(x - u) > 0.1 and abs(y - v) > 0.1
                    for x, y, u, v, _ in pieces[center]
                )
            ):
                raise ValueError("自动调长仅适用于矩形顶片")
            width = pieces[center][horizontal(center)[0]][4]
            if abs(shift) > 0.15 * width:
                raise ValueError("顶片调整超过15%")
            dx = shift if front == "right" else 0
            edits.append(
                dict(
                    source=center,
                    dx=round(dx, 5),
                    dy=0,
                    width_change=round(-shift, 5),
                    height_change=0,
                )
            )
            for side in ("upper", "lower"):
                strip = order[side]["left_strip" if front == "right" else "right_strip"]
                if strip:
                    edits.append(
                        dict(
                            source=strip,
                            dx=shift if front == "right" else -shift,
                            dy=0,
                            width_change=0,
                            height_change=0,
                        )
                    )
            for pair in seams:
                for s in pair["a"] + pair["b"]:
                    if s["source"] != center:
                        continue
                    for field in ("start", "end"):
                        p = s[field]
                        if p in cuts:
                            anchor, other, contact = cuts[p]
                            s[field] = anchor + (other - anchor) * contact / (
                                width - shift
                            )
    return dict(
        decision="export",
        reason=order["reason"],
        panels=panels,
        ignored=order["ignored"],
        edits=edits,
        seams=seams,
        hems=hems,
        assembly=order,
    )
