"""Build matched stitch stations for the named, millimetre-scale Pattern-pieces layout."""

from bisect import bisect_right
from itertools import accumulate
from math import ceil, dist


CRESCENT_TOLERANCE_MM = 10.0
SIDE_REVIEW_MM = 10.0
MIN_LENGTH_RATIO = 0.85
SIDE_EASE_RATIO = 0.01


def side_ease(a, b):
    """A complete flank can distribute small differences by normalized arc length."""
    return abs(a - b) <= max(a, b) * SIDE_EASE_RATIO + 1e-9


def check_seam_lengths(a, b, has_insert):
    if has_insert:
        gap = abs(a - b)
        if gap > CRESCENT_TOLERANCE_MM + 1e-9:
            raise ValueError(
                f"Seam length mismatch: crescent {a:.3f} vs {b:.3f} mm "
                f"(difference {gap:.3f} mm, maximum {CRESCENT_TOLERANCE_MM:g} mm)"
            )
    elif min(a, b) / max(a, b) < MIN_LENGTH_RATIO:
        raise ValueError(f"Seam length mismatch: {[a, b]} mm")


class Run:
    """An oriented part of one panel boundary with arc-length lookup."""

    def __init__(self, owner, points):
        self.owner = owner
        self.points = points
        self.stations = [0, *accumulate(dist(a, b) for a, b in zip(points, points[1:]))]
        self.length = self.stations[-1]
        if self.length <= 0:
            raise ValueError(f"Empty sewing edge on {owner}")

    def translate_x(self, dx):
        # Translation preserves arc-length stations and all queued references.
        self.points = [(x + dx, y) for x, y in self.points]

    def at(self, station):
        if station <= 0:
            return self.points[0]
        if station >= self.length:
            return self.points[-1]
        j = bisect_right(self.stations, station) - 1
        t = (station - self.stations[j]) / (self.stations[j + 1] - self.stations[j])
        return tuple(
            a + (b - a) * t for a, b in zip(self.points[j], self.points[j + 1])
        )


def flatten(segments):
    points = [segments[0][0]]
    for a, b, controls in segments:
        if controls:
            c, d = controls
            steps = max(8, ceil((dist(a, c) + dist(c, d) + dist(d, b)) / 8))
            for j in range(1, steps):
                t = j / steps
                points.append(
                    tuple(
                        (1 - t) ** 3 * x
                        + 3 * t * (1 - t) ** 2 * y
                        + 3 * t * t * (1 - t) * z
                        + t**3 * w
                        for x, y, z, w in zip(a, c, d, b)
                    )
                )
        points.append(b)
    return points


def lines(points):
    return [(a, b, None) for a, b in zip(points, points[1:])]


def side_offsets(sides):
    return [sum(r.length for r in roof) - sum(r.length for r in flank)
            for roof, flank in sides]


def fit_rounded_strips(sides, ends, available, pieces):
    """Split the two outer contours so both flanks need the same center shift."""
    # Moving an end junction towards the tip shortens that flank by exactly
    # the length added to the cap seam. The two end lengths must sum to
    # the cap height remaining beyond the crescent.
    upper, lower = side_offsets(sides)
    difference = upper + ends[0].length - lower - ends[1].length
    for i, length in enumerate(((available + difference) / 2, (available - difference) / 2)):
        roof, _ = sides[i]
        end = ends[i]
        j = next(j for j, run in enumerate(roof) if run.owner == end.owner)
        segments = pieces[("strip-upper", "strip-lower")[i]]
        # Only move within the terminal corner, never onto the long taper.
        corner = len(segments) - 2
        while corner > 0 and segments[corner - 1][2]:
            corner -= 1
        arc = Run(end.owner, flatten(segments[corner:-1]))
        cut = arc.length - length
        if length <= 0 or not corner or cut < 0:
            raise ValueError(f"Cannot fit rounded strip end on {end.owner}: {length:.2f} mm")
        point = arc.at(cut)
        k = bisect_right(arc.stations, cut)
        head = flatten(segments[:corner]) + arc.points[1:k]
        if head[-1] != point:
            head.append(point)
        tail = [point] + arc.points[k:]
        roof[j] = Run(end.owner, head)
        ends[i] = Run(end.owner, tail if i == 0 else tail[::-1])


def fit_center(sides, center):
    """Signed left-edge offset in mm: positive shortens, negative extends."""
    excess = side_offsets(sides)
    inset = sum(excess) / len(excess)
    if max(abs(value - inset) for value in excess) > SIDE_REVIEW_MM:
        raise ValueError(f"Cannot align both sides with one center edge. 上下侧需移动 "
                         f"{excess[0]:.2f} / {excess[1]:.2f} mm，平均移动 {inset:.2f} mm 后"
                         f"仍差 {abs(excess[0]-inset):.2f} mm，允许 {SIDE_REVIEW_MM:g} mm")
    if abs(inset) <= 1e-6:
        return 0.0
    spans = [(roof, next(i for i, r in enumerate(roof) if r.owner == "CENTER"))
             for roof, _ in sides]
    if any(inset >= roof[i].length - 1e-6 for roof, i in spans):
        raise ValueError(f"顶片需右移 {inset:.2f} mm，已达到边条起点，"
                         f"可用长度 {min(roof[i].length for roof, i in spans):.2f} mm")
    for roof, i in spans:
        run = roof[i]
        # Run.at clamps outside the old edge. Extend the horizontal span explicitly.
        x, y = run.points[0]
        start = (x + inset, y)
        roof[i] = Run("CENTER", [start, run.points[-1]])
    # On pickups the exposed span starts at the insert tip, not the corner.
    center[3].translate_x(inset)
    return inset


def stitch_writer(add, feedback, crescent_owners, sides):
    number = 0

    def emit_seam(first, second):
        # Carry each component junction to the opposite chain. No stitch spans
        # a change of panel, even when the opposing chain has different splits.
        nonlocal number
        stations = [
            [0, *accumulate(r.length for r in chain)] for chain in (first, second)
        ]
        lengths = [s[-1] for s in stations]
        # Include both strip ends when checking a composite cap seam.
        has_insert = any(r.owner in crescent_owners for r in first + second)
        limit = CRESCENT_TOLERANCE_MM if has_insert else max(lengths) * (1 - MIN_LENGTH_RATIO)
        first_number = number + 1
        try:
            check_seam_lengths(*lengths, has_insert)
        except ValueError as error:
            names = [" + ".join(r.owner for r in chain) for chain in (first, second)]
            raise ValueError(
                f"{names[0]} ↔ {names[1]}\n两侧 {lengths[0]:.3f} / {lengths[1]:.3f} mm，"
                f"差 {abs(lengths[0]-lengths[1]):.3f} mm，允许 {limit:.3f} mm\n{error}"
            ) from error
        stops = sorted({x / s[-1] for s in stations for x in s})
        for low, high in zip(stops, stops[1:]):
            if (high - low) * max(lengths) < 1e-5:
                continue
            number += 1
            count = max(1, ceil((high - low) * max(lengths) / 50))
            for chain, s, total in zip((first, second), stations, lengths):
                idx = bisect_right(s, (low + high) * total / 2) - 1
                run = chain[idx]
                pts = [
                    run.at((low + (high - low) * j / count) * total - s[idx])
                    for j in range(count + 1)
                ]
                add("SEAM", f"S{number:03}_{run.owner}", lines(pts))

        if feedback is not None:
            side = next((label for label, (roof, _) in zip(("上侧", "下侧"), sides)
                         if first is roof), "")
            feedback["chains"].append(dict(
                start=first_number, end=number, side=side, crescent=has_insert,
                a=lengths[0], b=lengths[1], gap=abs(lengths[0]-lengths[1]), limit=limit))

    def hem(name, run):
        count = max(1, ceil(run.length / 50))
        path = add(
            "HEM",
            name,
            lines([run.at(run.length * j / count) for j in range(count + 1)]),
        )
        path.set("data-panel", run.owner)

    return emit_seam, hem


def configure(pieces, add, front, stiff, feedback=None, confirm_trial=None):
    def ends(side):
        names = [
            key
            for key in pieces
            if key == side + "-end" or key.startswith(side + "-end-")
        ]
        return sorted(names, key=lambda key: min(s[0][0] for s in pieces[key]))

    left, right = ends("left"), ends("right")
    expected = {
        "center",
        "strip-upper",
        "strip-lower",
        "upper-grey",
        "lower-grey",
        "upper-white",
        "lower-white",
        *left,
        *right,
    }
    double = "strip-upper-2" in pieces
    if double:
        expected.update(("strip-upper-2", "strip-lower-2"))
    seven = double and not left and not right
    if seven:
        expected.difference_update(("upper-grey", "lower-grey"))
    if set(pieces) != expected or (not seven and (not left or not right)):
        raise ValueError("Incomplete or unrecognized reconstructed panel layout")

    def owner(key):
        return key.upper().replace("-", "")

    def edge(key, segments, axis=0):
        points = flatten(segments)
        if points[0][axis] > points[-1][axis]:
            points.reverse()
        return Run(owner(key), points)

    crescent_owners = set()

    def quad(key):
        segments = pieces[key]
        if key != "center" and len(segments) == 3:
            # A crescent insert tapers to a point at both ends. Its two
            # cubic segments form one continuous seam opposite the chord.
            for i, (a, b, controls) in enumerate(segments):
                if controls is not None or abs(a[0] - b[0]) >= 0.01:
                    continue
                arc = segments[i + 1:] + segments[:i]
                x, y = arc[0][1]
                if (not all(s[2] for s in arc) or abs(x - a[0]) < 0.01
                        or not min(a[1], b[1]) < y < max(a[1], b[1])):
                    continue
                chord = edge(key, [segments[i]], 1)
                curved = edge(key, arc, 1)
                right, left = (chord, curved) if x < a[0] else (curved, chord)
                crescent_owners.add(owner(key))
                return [None, right, None, left]
        if key != "center" and len(segments) > 4:
            # A bowed left side can consist of two cubics meeting at mid-height.
            if (len(segments) == 5 and all(s[2] is None for s in segments[:3])
                    and all(s[2] for s in segments[3:])
                    and abs(segments[1][0][0] - segments[1][1][0]) < 0.01
                    and all(abs(a[1] - b[1]) < 0.01 for a, b, _ in segments[:3:2])):
                return [edge(key, segments[:1]), edge(key, segments[1:2], 1),
                        edge(key, segments[2:3]), edge(key, segments[3:], 1)]
            # End panels start at the upper left and run clockwise. Each
            # contour between the two vertical sides is one sewing run.
            sides = [
                i for i, (a, b, controls) in enumerate(segments)
                if controls is None and abs(a[0] - b[0]) < 0.01
            ]
            if (len(sides) != 2 or sides[1] != len(segments) - 1
                    or not 0 < sides[0] < sides[1] - 1):
                raise ValueError(f"Cannot identify two vertical sides on {key}")
            right, left = sides
            return [
                edge(key, segments[:right]),
                edge(key, [segments[right]], 1),
                edge(key, segments[right + 1:left]),
                edge(key, [segments[left]], 1),
            ]
        if len(segments) != 4:
            raise ValueError(f"{key} requires a four-edge end or center panel")
        return [
            edge(key, [segment], axis) for segment, axis in zip(segments, (0, 1, 0, 1))
        ]

    # Keep numbering in layout order, but sample only after both flanks
    # have determined the common position of the center's left edge.
    pending = []
    sides = []

    def sew(first, second):
        pending.append((first, second))

    emit_seam, hem = stitch_writer(add, feedback, crescent_owners, sides)

    center = quad("center")
    caps = {key: quad(key) for key in left + right}
    # Separate crescent inserts from the end panels before pairing edges.
    left_insert = not seven and double and caps[left[-1]][0] is None
    right_insert = not seven and caps[right[0]][0] is None
    left_stack = left[:-1] if left_insert else left
    right_stack = right[1:] if right_insert else right
    if not seven and (not left_stack or not right_stack):
        raise ValueError("Missing full-width end panel beyond crescent insert")
    # Trial only: two crescents, one pair of strips and a rectangular
    # outer cap. Never resize the crescent or relax its seam tolerance.
    trial = []
    rounded = right_insert and any(pieces[key][-2][2] for key in ("strip-upper", "strip-lower"))
    strip_ends = [edge(k, pieces[k][-2:-1], 1) for k in ("strip-upper", "strip-lower")]
    # Prefer the center-only join when it fits. A full-width chord instead
    # takes both strip ends, leaving only the arc to join the outer cap.
    full_insert = False
    if right_insert and not rounded:
        extra = caps[right[0]][3].length - center[1].length
        full_insert = (extra > CRESCENT_TOLERANCE_MM
                       and abs(extra - sum(end.length for end in strip_ends)) <= CRESCENT_TOLERANCE_MM)
    if (confirm_trial and not rounded and not full_insert and not double and right_insert and len(left) == 2
            and caps[left[-1]][0] is None and len(right_stack) <= 2):
        key = right_stack[0]
        rect = pieces[key]
        same = all(pieces[k] == rect and (k in stiff) == (key in stiff) for k in right_stack)
        if same and len(rect) == 4 and all(
                c is None and abs(a[axis]-b[axis]) < 1e-6
                for (a,b,c), axis in zip(rect, (1,0,1,0))):
            target = caps[right[0]][1].length + sum(end.length for end in strip_ends)
            height = caps[key][3].length
            if abs(target-height) > CRESCENT_TOLERANCE_MM:
                if feedback is not None:
                    feedback["trial_cap"] = dict(owner=owner(key), before=height, after=target)
                pieces = pieces.copy()
                if len(right_stack) == 2:
                    del pieces[right.pop()]
                    right_stack.pop()
                    trial.append("合并 1 个完全重合的右端片")
                (x0,y0), (x1,y1) = rect[0][0], rect[2][0]
                lo, hi = (y0+y1-target)/2, (y0+y1+target)/2
                pieces[key] = lines([(x0,lo),(x1,lo),(x1,hi),(x0,hi),(x0,lo)])
                caps[key] = quad(key)
                trial.append(f"右端片高度 {height:.2f} → {target:.2f} mm（中心不变）")

    for stack in (left_stack, right_stack):
        for a, b in zip(stack, stack[1:]):
            sew([caps[a][1]], [caps[b][3]])
    if not double:
        sew([caps[left[-1]][1]], [center[3]])
    left_hem, right_hem = "HEM_TOP_REAR", "HEM_TOP_FRONT"
    if front == "left":
        left_hem, right_hem = right_hem, left_hem
    if not seven:
        hem(left_hem, caps[left[0]][3])
        hem(right_hem, caps[right[-1]][1])
    left_ends = []
    moving_strips = {}
    for side, side_id, index in [("upper", "LEFT", 0), ("lower", "RIGHT", 2)]:
        strip = "strip-" + side
        curve = pieces[strip]
        exposed = edge(strip, curve[:-2])
        inside = edge(strip, curve[-1:])
        border = center[index]
        x = inside.points[0][0]
        y = border.points[0][1]
        if not border.points[0][0] < x < border.points[-1][0]:
            raise ValueError(f"{strip} tip is outside the center panel")
        tip = (x, y)
        sew([Run("CENTER", [tip, border.points[-1]])], [inside])
        start = border.points[0]
        leading = []
        if double:
            # The mirrored strip starts with its vertical end and finishes
            # with the long edge against the center, running back to the left.
            key = strip + "-2"
            mirror = pieces[key]
            inner = edge(key, mirror[-1:])
            left_tip = (inner.points[-1][0], y)
            if not start[0] < left_tip[0] < x:
                raise ValueError(f"Invalid or overlapping strip tip on {key}")
            attachment = Run("CENTER", [start, left_tip])
            sew([attachment], [inner])
            left_ends.append(edge(key, mirror[:1], 1))
            leading.append(edge(key, mirror[1:-1]))
            moving_strips[key] = (attachment, inner, left_ends[-1], leading[0])
            start = left_tip
        roof = (
            [caps[key][index] for key in left if caps[key][index] is not None]
            + leading + [Run("CENTER", [start, tip]), exposed]
            + [caps[key][index] for key in right if caps[key][index] is not None]
        )
        white, grey = side + "-white", side + "-grey"
        if seven:
            body = pieces[white]
            flank = [edge(white, body[:-1])]
            sides.append((roof, flank))
            sew(roof, flank)
            hem("HEM_" + side_id, edge(white, body[-1:]))
            continue
        body, patch = pieces[white], pieces[grey]
        # Overlay subtraction produces an exact reversed edge, including
        # sloping joins. Separately drawn pieces may be spaced apart.
        base_end, base_start, _ = patch[-1]
        joint = [
            j for j, segment in enumerate(body[:-1])
            if segment[2] is None and dist(segment[0], base_start) <= 0.1
            and dist(segment[1], base_end) <= 0.1  # Illustrator rounding, in mm
        ] or [
            j
            for j, (a, b, c) in enumerate(body[:-1])
            if c is None and abs(a[1] - b[1]) < 0.01
        ]
        if len(joint) != 1:
            raise ValueError(f"Cannot identify horizontal color seam on {white}")
        (j,) = joint
        # The 003 grey cap has an extra collinear node on its base.
        cut = len(patch) - 1
        while (
            cut > 0
            and patch[cut - 1][2] is None
            and abs(patch[cut - 1][0][1] - patch[-1][1][1]) < 0.01
        ):
            cut -= 1
        sew([edge(white, body[j : j + 1])], [edge(grey, patch[cut:])])
        flank = [
            edge(white, body[:j]),
            edge(grey, patch[:cut]),
            edge(white, body[j + 1 : -1]),
        ]
        sides.append((roof, flank))
        sew(roof, flank)
        hem("HEM_" + side_id, edge(white, body[-1:]))
    if double and not seven:
        border = center[3]
        if left_insert:
            sew([border], [caps[left[-1]][1]])
            border = caps[left[-1]][3]
        sew([left_ends[0], border, left_ends[1]], [caps[left_stack[-1]][1]])
    border = center[1]
    if right_insert:
        chord = caps[right[0]][3]
        sew([strip_ends[0], border, strip_ends[1]] if full_insert else [border], [chord])
        border = caps[right[0]][1]
    if not seven:
        cap = caps[right_stack[0]][3]
        if full_insert:
            sew([border], [cap])
        elif rounded and abs(cap.length - border.length) <= CRESCENT_TOLERANCE_MM:
            # The crescent alone spans the cap. Both rounded tips continue
            # along the flanks, with no short or reversed end runs.
            for (roof, _), end, key in zip(sides, strip_ends, ("strip-upper", "strip-lower")):
                j = next(j for j, run in enumerate(roof) if run.owner == end.owner)
                roof[j] = edge(key, pieces[key][:-1])
            sew([border], [cap])
        else:
            if rounded:
                fit_rounded_strips(sides, strip_ends, cap.length - border.length, pieces)
            sew([strip_ends[0], border, strip_ends[1]], [cap])

    inset = 0.0
    offsets = side_offsets(sides)
    if double and abs(offsets[0] - offsets[1]) > 2 * SIDE_REVIEW_MM:
        # A common shift cannot meet both tolerances. Keep the original
        # pickup layout and let the side checks flag it for review.
        reason = "上下侧所需移动量不一致"
    else:
        inset = fit_center(sides, center)
        reason = "左移扩展" if inset < 0 else "右移缩短" if inset > 0 else "已对齐"
    right_shift = 0.0
    if inset:
        top, bottom = center[3].points
        tr, br = center[1].points
        if inset < 0 and left and owner(left[-1]) in crescent_owners:
            # Keep both inserts fixed. If the extension reaches the left
            # insert, share the remaining clearance between the two ends.
            over = max(p[0] for run in caps[left[-1]] if run for p in run.points) - top[0]
            if over >= 0:
                room = min(p[0] for run in caps[right[0]] if run for p in run.points) - tr[0]
                if room <= over:
                    raise ValueError(f"顶片扩展后与月牙重叠，左右端片间距还需增加超过 {over-room:.2f} mm")
                right_shift = min(-inset, (over + room) / 2)
        pieces = dict(pieces, center=lines([top, tr, br, bottom, top]))

        def move_panel(key, dx):
            def shift(point):
                return (point[0] + dx, point[1])
            pieces[key] = [(shift(a), shift(b), tuple(map(shift, controls)) if controls else None)
                           for a, b, controls in pieces[key]]
        for key, runs in moving_strips.items():
            move_panel(key, inset)
            for run in runs:
                run.translate_x(inset)
        if right_shift:
            shifted = ["center", "strip-upper", "strip-lower", *moving_strips]
            for key in shifted:
                move_panel(key, right_shift)
            owners = {owner(key) for key in shifted}
            for run in {r for pair in pending for chain in pair for r in chain if r.owner in owners}:
                run.translate_x(right_shift)

    if seven:
        # Emit after fitting so the left hems use the translated coordinates.
        for name, end, inserts in ((left_hem, center[3], left_ends),
                                   (right_hem, center[1], strip_ends)):
            hem(name, end)
            hem(name + "_UPPER", inserts[0])
            hem(name + "_LOWER", inserts[1])

    if trial:
        if inset:
            trial.append(f"顶片长度 {center[0].length:.2f} → {center[0].length-inset:.2f} mm")
        if feedback is not None:
            feedback["trial_changes"] = trial

    if feedback is not None:
        feedback["moved_strips"] = list(moving_strips) if inset else []
        feedback.update(inset=inset, right_shift=right_shift, original=center[0].length, reason=reason,
                        side_review=SIDE_REVIEW_MM, crescent_limit=CRESCENT_TOLERANCE_MM,
                        percent=round(100 * (1 - MIN_LENGTH_RATIO), 6), chains=[])

    for key, segments in pieces.items():
        path = add("PANEL", "PANEL_" + owner(key), segments, True)
        path.set("data-fabric", "firm" if key in stiff else "soft")
        if key == "center" and inset:
            path.set("data-left-inset-mm", f"{inset+right_shift:.6f}")
            if right_shift:
                path.set("data-right-extension-mm", f"{right_shift:.6f}")
    for first, second in pending:
        emit_seam(first, second)
    if trial and not confirm_trial("\n".join(trial)):
        raise OSError("已取消试缝，未修改源文件或发送数据。")
