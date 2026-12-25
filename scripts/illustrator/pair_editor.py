"""Interactive local sewing editor. No external services or browser dependencies."""

from copy import deepcopy
from math import dist
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

if __package__:
    from .pattern_graph import span, opposite, ROLES, HEMS
    from .reconstructed_seams import flatten, MIN_LENGTH_RATIO, CRESCENT_TOLERANCE_MM
    from .seam_review import available, cap_fix, review_plan, review_reason
else:
    from pattern_graph import span, opposite, ROLES, HEMS
    from reconstructed_seams import flatten, MIN_LENGTH_RATIO, CRESCENT_TOLERANCE_MM
    from seam_review import available, cap_fix, review_plan, review_reason

ROLE_NAMES = dict(
    zip(ROLES, ("主顶片", "顶片插片", "上侧片", "下侧片", "左端片", "右端片", "忽略"))
)
HEM_NAMES = dict(zip(HEMS, ("车头", "车尾", "左侧", "右侧", "其他")))
COLORS = ("#1479cc", "#d56019")
AUTO = -1
MODES = ("自动配对", "选蓝边", "选橙边", "切分", "下摆", "拆除")


def append_chain(chain, s, size):
    """Preserve the order of panels and accept either click order within one panel."""
    if not chain or chain[-1]["source"] != s["source"]:
        if any(p["source"] == s["source"] for p in chain):
            raise ValueError("请连续选完同一块裁片，再选下一块")
        chain.append(s)
        return
    first = next(i for i, p in enumerate(chain) if p["source"] == s["source"])
    if chain[-1]["end"] % size == s["start"] % size:
        chain.append(s)
    elif s["end"] % size == chain[first]["start"] % size:
        chain.insert(first, s)
    else:
        raise ValueError("同一裁片请沿轮廓连续选择")


def fraction(points, x, y):
    """Project a click onto the polyline in arc-length coordinates."""
    best = (float("inf"), 0)
    total = 0
    for a, b in zip(points, points[1:]):
        d = dist(a, b)
        if not d:
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = min(1, max(0, ((x - a[0]) * dx + (y - a[1]) * dy) / (d * d)))
        best = min(best, (dist((x, y), (a[0] + dx * t, a[1] + dy * t)), total + t * d))
        total += d
    return best[1] / total


class Editor:
    def __init__(self, root, graph, name, reason):
        self.root, self.g = root, graph
        self.result = None
        root.geometry(
            f"{min(1380, root.winfo_screenwidth() - 40)}x{min(890, root.winfo_screenheight() - 100)}"
        )
        root.minsize(820, 540)
        self.undo_stack = []
        self.original = graph
        self.load_review()
        self.manual = False
        self.cuts = {}
        self.chains = [[], []]
        self.mode = tk.IntVar(root, AUTO)
        self.role = tk.StringVar(root)
        self.hemlabel = tk.StringVar(root, "自动位置")
        self.firm = tk.BooleanVar(root)
        self.moon = tk.BooleanVar(root)
        self.focus = next(
            p["source"] for p in self.state["panels"] if p["role"] == "CENTER"
        )
        self.zoom = 1
        self.dx = self.dy = 0
        self.hit = {}
        self.filter = tk.BooleanVar(root)
        root.title("缝合确认 · " + name)
        root.configure(bg="white")
        bar = tk.Frame(root, bg="white", padx=14, pady=9)
        bar.pack(fill="x")
        tk.Label(
            bar,
            text="缝合确认",
            font=("Microsoft YaHei", 13, "bold"),
            bg="white",
            fg="#16324b",
        ).pack(side="left")
        for label, cmd in (
            ("裁片设置", self.settings),
            ("逐组复核", self.review_all),
            ("全图", self.fit),
            ("撤销", self.undo),
        ):
            ttk.Button(bar, text=label, command=cmd, width=9).pack(side="right", padx=3)
        self.info = tk.Label(bar, bg="white", fg="#536a7c", anchor="w")
        self.info.pack(side="left", padx=14, fill="x", expand=True)
        self.tools = ttk.Frame(root, padding=6)
        for i, label in enumerate(MODES, start=AUTO):
            ttk.Radiobutton(
                self.tools,
                text=label,
                variable=self.mode,
                value=i,
                style="Toolbutton",
                command=self.draw,
            ).pack(side="left", padx=2)
        ttk.Combobox(
            self.tools,
            textvariable=self.hemlabel,
            values=["自动位置", *HEM_NAMES.values()],
            state="readonly",
            width=8,
        ).pack(side="left")
        ttk.Button(self.tools, text="清空选择", command=self.clear).pack(
            side="left", padx=4
        )
        ttk.Button(self.tools, text="其余设为下摆", command=self.finish_hems).pack(
            side="left"
        )
        self.body = tk.Frame(root, bg="white")
        self.body.pack(fill="both", expand=True)
        right = tk.Frame(self.body, bg="white", padx=16, pady=10)
        right.pack(side="right", fill="y")
        self.canvas = c = tk.Canvas(
            self.body, background="#eff4f8", highlightthickness=0
        )
        c.pack(fill="both", expand=True)

        def label(size=10, color="#24425b", bold=False):
            w = tk.Label(
                right,
                font=("Microsoft YaHei", size, "bold" if bold else "normal"),
                bg="white",
                fg=color,
                anchor="w",
                justify="left",
            )
            w.pack(fill="x", pady=3)
            return w

        self.status = label(11, bold=True)
        self.progress = ttk.Progressbar(right, length=255)
        self.progress.pack(fill="x", pady=(3, 12))
        self.title = label(13, bold=True)
        self.details = [label(10, color, True) for color in COLORS]
        for i, widget in enumerate(self.details):
            widget.bind("<Button-1>", lambda e, side=i: self.replace_side(side))
        self.sums = label()
        self.note = label(9, "#526879")
        self.primary = tk.Button(
            right,
            command=lambda: self.accept() if self.ready else self.join(),
            bg="#1265ae",
            fg="white",
            activebackground="#104f88",
            activeforeground="white",
            relief="flat",
            font=("Microsoft YaHei", 10, "bold"),
            pady=7,
            cursor="hand2",
        )
        self.primary.pack(fill="x", pady=(12, 5))
        actions = tk.Frame(right, bg="white")
        actions.pack(fill="x")
        self.modify = ttk.Button(
            actions,
            command=lambda: (
                self.reset()
                if self.manual and not self.pending
                else self.modify_current()
            ),
        )
        self.modify.pack(side="left", fill="x", expand=True)
        self.skip = ttk.Button(actions, text="稍后确认", command=self.defer)
        self.skip.pack(side="right", fill="x", expand=True, padx=(5, 0))
        self.legend = label(9, "#637689")
        self.legend.config(
            text="绿色  已缝合      灰色  下摆\n滚轮缩放  ·  按住中键平移"
        )
        self.options = tk.Toplevel(root)
        self.options.withdraw()
        self.options.title("裁片设置")
        self.options.protocol("WM_DELETE_WINDOW", self.options.withdraw)
        right = ttk.Frame(self.options, padding=14)
        right.pack(fill="both", expand=True)
        ttk.Label(right, text="当前裁片与用途").pack(anchor="w", pady=4)
        self.which = ttk.Combobox(right, state="readonly", width=22)
        self.which.pack(fill="x")
        self.which.bind(
            "<<ComboboxSelected>>", lambda e: self.choose(self.which.current() + 1)
        )
        roles = ttk.Combobox(
            right,
            textvariable=self.role,
            values=list(ROLE_NAMES.values()),
            state="readonly",
        )
        roles.pack(fill="x", pady=4)
        roles.bind("<<ComboboxSelected>>", self.change_panel)
        for var, title in (
            (self.firm, "加硬面料"),
            (self.moon, "月牙片 · 10 mm 容差"),
            (self.filter, "只选当前片（重合边）"),
        ):
            ttk.Checkbutton(
                right,
                text=title,
                variable=var,
                command=self.draw if var == self.filter else self.change_panel,
            ).pack(anchor="w")
        ttk.Button(right, text="重新自动匹配", command=self.reset).pack(
            fill="x", pady=8
        )
        ttk.Button(right, text="完成", command=self.options.withdraw).pack(fill="x")
        c.bind("<Configure>", self.draw)
        c.bind("<Button-1>", self.click)
        c.bind("<Button-3>", self.click)
        c.bind("<MouseWheel>", self.wheel)
        c.bind("<Button-2>", lambda e: setattr(self, "drag", (e.x, e.y)))
        c.bind("<B2-Motion>", self.pan)
        root.bind("<Control-z>", self.undo)
        root.bind("<Return>", self.join)
        root.bind("<Escape>", self.clear)
        self.advance()
        self.choose(self.focus)

    def panel(self, k):
        return next(p for p in self.state["panels"] if p["source"] == k)

    def choose(self, k):
        self.focus = k
        p = self.panel(k)
        self.role.set(ROLE_NAMES[p["role"]])
        self.firm.set(p["fabric"] == "firm")
        self.moon.set(p["crescent"])
        self.draw()

    def settings(self):
        self.options.transient(self.root)
        self.options.deiconify()
        self.options.lift()

    def load_review(self, use_saved=True):
        self.state, self.source = review_plan(self.original, use_saved=use_saved)
        self.g = self.original.preview(self.state)
        self.partial = bool(list(self.g.remaining(self.state)))
        self.quick = True
        self.pending = []
        passed = []
        for pair in self.state["seams"]:
            reason = review_reason(self.g, self.state, pair, self.partial)
            (self.pending if reason else passed).append(pair)
        self.state["seams"] = passed

    def review_all(self):
        self.remember()
        self.quick = False
        items = self.state["seams"] + self.pending + self.state["hems"]
        self.pending = [p for p in items if "a" in p] + [
            p for p in items if "span" in p
        ]
        self.state.update(seams=[], hems=[])
        self.advance()

    def advance(self):
        free = list(self.free())
        self.pending = [p for p in self.pending if available(p, free)]
        self.manual = not self.pending and bool(free)
        self.mode.set(AUTO)
        self.filter.set(False)
        self.chains = [[], []]
        if self.pending:
            item = self.pending[0]
            if "a" in item:
                self.chains = deepcopy([item["a"], item["b"]])
        self.draw()

    def defer(self):
        if len(self.pending) > 1 and not self.manual:
            self.remember()
            self.pending.append(self.pending.pop(0))
            self.advance()

    def modify_current(self):
        if self.manual:
            self.advance()
            return
        self.remember()
        self.manual = True
        if self.chains[0] and self.chains[0][0]["start"] > self.chains[0][0]["end"]:
            self.chains = [opposite(chain) for chain in self.chains]
        self.mode.set(3 if self.pending and "span" in self.pending[0] else AUTO)
        self.draw()

    def replace_side(self, side):
        if not self.manual or not self.chains[side]:
            return
        self.remember()
        self.chains[side] = []
        self.mode.set(AUTO)
        self.draw()

    def confirm(self, item=None):
        if item is None:
            item = self.pending[0]
        if "a" in item:
            a, b = map(self.g.total, self.chains)
            if self.over_limit(a, b):
                fix = cap_fix(self.g, self.state, item)
                if not fix:
                    self.info.config(text="长度差超限，请修改配对。")
                    return
                k, h, target = fix
                if not messagebox.askyesno(
                    "调整导出副本",
                    f"{k} 号端片高度从 {h:.2f} 调至 {target:.2f} mm，中心不动。\n调整会保存在本地规则中，原图保持不变。\n\n确认调整并缝合？",
                    parent=self.root,
                    default="no",
                ):
                    return
                self.remember()
                self.state.setdefault("cap_ratios", {})[str(k)] = target / (
                    self.original.box[k][3] - self.original.box[k][1]
                )
                self.g = self.original.preview(self.state)
            else:
                self.remember()
            self.state["seams"].append(item)
        else:
            self.remember()
            self.state["hems"].append(item)
        if self.pending and not self.manual:
            self.pending.pop(0)
        self.advance()

    def over_limit(self, a, b):
        moon = any(
            self.panel(s["source"])["crescent"] for chain in self.chains for s in chain
        )
        return (
            abs(a - b)
            > (CRESCENT_TOLERANCE_MM if moon else max(a, b) * (1 - MIN_LENGTH_RATIO))
            + 1e-9
        )

    def remember(self):
        self.undo_stack.append(
            deepcopy(
                (
                    self.state,
                    self.cuts,
                    self.chains,
                    self.pending,
                    self.manual,
                    self.source,
                    self.quick,
                    self.partial,
                    self.mode.get(),
                )
            )
        )
        self.undo_stack = self.undo_stack[-100:]

    def undo(self, *_):
        if self.undo_stack:
            (
                self.state,
                self.cuts,
                self.chains,
                self.pending,
                self.manual,
                self.source,
                self.quick,
                self.partial,
                mode,
            ) = self.undo_stack.pop()
            self.g = self.original.preview(self.state)
            self.mode.set(mode)
            self.choose(self.focus)

    def clear(self, *_):
        if self.manual:
            self.chains = [[], []]
            self.mode.set(AUTO)
            self.draw()

    def reset(self):
        if not messagebox.askyesno(
            "重新匹配", "清除本次修改，重新生成建议？", parent=self.root
        ):
            return
        self.remember()
        self.load_review(use_saved=False)
        self.cuts = {}
        self.advance()
        self.choose(self.focus)

    def change_panel(self, *_):
        self.remember()
        p = self.panel(self.focus)
        role = ROLES[list(ROLE_NAMES.values()).index(self.role.get())]
        if role == "CENTER":
            for other in self.state["panels"]:
                if other["role"] == "CENTER":
                    other["role"] = "TOP"
        if role == "IGNORE":
            self.state.get("cap_ratios", {}).pop(str(self.focus), None)
            self.g = self.original.preview(self.state)
            self.state["seams"] = [
                pair
                for pair in self.state["seams"]
                if all(s["source"] != self.focus for s in pair["a"] + pair["b"])
            ]
            self.state["hems"] = [
                h for h in self.state["hems"] if h["span"]["source"] != self.focus
            ]
        p.update(
            role=role,
            fabric="firm" if self.firm.get() else "soft",
            crescent=self.moon.get(),
        )
        if not self.manual or role == "IGNORE":
            self.advance()
        else:
            self.draw()

    def free(self):
        # Expose partial contacts when editing an automatically split seam.
        borders = {}
        if self.manual:
            for item in self.pending:
                for edge in item.get("a", []) + item.get("b", []):
                    borders.setdefault(edge["source"], set()).update(
                        (edge["start"], edge["end"])
                    )
        for s in self.g.remaining(self.state):
            k = s["source"]
            points = set(self.cuts.get(k, [])) | borders.get(k, set())
            cuts = [
                s["start"],
                *sorted(x for x in points if s["start"] < x < s["end"]),
                s["end"],
            ]
            for a, b in zip(cuts, cuts[1:]):
                yield span(k, a, b)

    def hem(self, s):
        name = next(
            (k for k, v in HEM_NAMES.items() if v == self.hemlabel.get()),
            self.g.hem_name(s),
        )
        self.state["hems"].append(dict(name=name, span=s))

    def finish_hems(self):
        if self.chains != [[], []]:
            self.info.config(text="请先完成配对或清空选择")
            return
        free = list(self.free())
        if free and messagebox.askyesno(
            "确认下摆",
            f"剩余 {len(free)} 段全部作为下摆？请确认没有漏缝。",
            parent=self.root,
        ):
            self.remember()
            for s in free:
                self.hem(s)
            self.advance()

    def join(self, *_):
        if not self.manual:
            if self.pending:
                self.confirm()
            return
        a, b = self.chains
        if not a or not b:
            self.info.config(text="请先选定蓝边和橙边，支持一对多")
            return
        if {s["source"] for s in a} & {s["source"] for s in b}:
            self.info.config(text="不能把裁片缝向自身")
            return
        self.confirm(dict(a=a, b=b))

    def accept(self):
        if any(self.chains) or list(self.free()):
            self.info.config(
                text="还有红色未处理边或未确认的选择，请先完成配对或标为下摆"
            )
            return
        try:
            self.original.save(self.state)
        except (ValueError, OSError) as e:
            messagebox.showerror("尚未保存", str(e)[:600], parent=self.root)
            return
        self.result = self.state
        self.root.destroy()

    def auto_side(self, source):
        # Keep continuous segments on one side. New panels fill the shorter
        # side, so a single long edge can be paired with several inserts.
        for side, chain in enumerate(self.chains):
            if any(edge["source"] == source for edge in chain):
                return side
        a, b = map(self.g.total, self.chains)
        return int(a > b)

    def click(self, e):
        c = self.canvas
        hits = [
            self.hit[i]
            for i in reversed(c.find_overlapping(e.x - 4, e.y - 4, e.x + 4, e.y + 4))
            if i in self.hit
            and (not self.filter.get() or self.hit[i][0]["source"] == self.focus)
        ]
        if not hits:
            return
        mode = 4 if e.state & 1 else 1 if e.num == 3 else self.mode.get()
        if self.manual and mode == AUTO:
            # For coincident outlines, let a second click pick the other panel.
            selected = {s["source"] for chain in self.chains for s in chain}
            if bool(self.chains[0]) != bool(self.chains[1]):
                hits.sort(key=lambda hit: hit[1] != "free" or hit[0]["source"] in selected)
            mode = self.auto_side(hits[0][0]["source"])
        if self.manual and mode in (0, 1):
            # When the two sides coincide, prefer the other panel over
            # toggling off the first selection.
            excluded = {s["source"] for s in self.chains[1 - mode]}
            hits.sort(key=lambda hit: hit[1] == "panel" or hit[0]["source"] in excluded)
        s, kind, index = hits[0]
        k = s["source"]
        if kind == "panel":
            self.choose(k)
            return
        if not self.manual and mode != 4:
            if kind == "free":
                self.info.config(text="点击「修改配对」后，可自行选择缝边。")
            elif kind == "seams":
                pair = self.state[kind][index]
                self.info.config(
                    text=f"已确认第 {index + 1} 组 · {self.g.total(pair['a']):.2f} / {self.g.total(pair['b']):.2f} mm"
                )
            return
        if kind != "free":
            if mode == 4:
                self.remember()
                self.state[kind].pop(index)
                self.manual = True
                self.clear()
            elif kind == "seams":
                pair = self.state[kind][index]
                self.draw()
                for i, chain in enumerate((pair["a"], pair["b"])):
                    for edge in chain:
                        self.stroke(edge, COLORS[i], kind, index, 5)
                self.guides(pair["a"], pair["b"])
                self.info.config(
                    text=f"第 {index + 1} 组   A {self.g.total(pair['a']):.2f} mm    B {self.g.total(pair['b']):.2f} mm"
                )
            return
        if mode == 4:
            return
        self.remember()
        if mode == 2:
            ratio = fraction(
                self.g.points(s),
                (e.x - self.ox) / self.factor,
                (e.y - self.oy) / self.factor,
            )
            length = self.g.total([s])
            part = simpledialog.askfloat(
                "切分缝边",
                f"自箭头起点量取，整段 {length:.3f} mm",
                initialvalue=round(ratio * length, 3),
                parent=self.root,
            )
            if part is None or not 0.02 < part < length - 0.02:
                self.undo()
                return
            self.cuts.setdefault(k, []).append(
                s["start"] + (s["end"] - s["start"]) * part / length
            )
            self.clear()
        elif mode == 3:
            self.hem(s)
            self.advance()
        else:
            try:
                for chain in self.chains:
                    for j, x in enumerate(chain):
                        if k == x["source"] and {s["start"], s["end"]} == {
                            x["start"],
                            x["end"],
                        }:
                            if j not in (0, len(chain) - 1):
                                raise ValueError("请先移除首段或末段")
                            chain.pop(j)
                            self.draw()
                            return
                append_chain(
                    self.chains[mode],
                    s if not mode else opposite([s])[0],
                    len(self.g.mm[k]),
                )
                self.draw()
            except ValueError as error:
                self.undo()
                self.info.config(text=str(error))

    def fit(self):
        self.zoom, self.dx, self.dy = 1, 0, 0
        self.draw()

    def wheel(self, e):
        old = self.zoom
        self.zoom = max(0.2, min(100, self.zoom * (1.25 if e.delta > 0 else 0.8)))
        self.dx += (e.x - self.canvas.winfo_width() / 2 - self.dx) * (
            1 - self.zoom / old
        )
        self.dy += (e.y - self.canvas.winfo_height() / 2 - self.dy) * (
            1 - self.zoom / old
        )
        self.draw()

    def pan(self, e):
        self.dx += e.x - self.drag[0]
        self.dy += e.y - self.drag[1]
        self.drag = e.x, e.y
        self.draw()

    def xy(self, p):
        return (p[0] * self.factor + self.ox, p[1] * self.factor + self.oy)

    def stroke(self, s, color, kind, index, width=3, arrow=False):
        pts = [self.xy(p) for p in self.g.points(s)]
        item = self.canvas.create_line(
            *pts,
            fill=color,
            width=width,
            activewidth=7,
            arrow="last" if arrow else "none",
        )
        self.hit[item] = (s, kind, index)
        return pts

    def guides(self, a, b):
        if a and b:
            for j in (0, -1):
                pts = [self.xy(self.g.points(chain[j])[j]) for chain in (a, b)]
                self.canvas.create_line(*pts, fill="#384e65", width=2, dash=(4, 4))

    def draw(self, *_):
        c = self.canvas
        c.delete("all")
        self.hit = {}
        w, h = max(100, c.winfo_width()), max(100, c.winfo_height())
        x, y, u, v = zip(*self.g.box.values())
        self.factor = (
            min((w - 58) / (max(u) - min(x)), (h - 58) / (max(v) - min(y))) * self.zoom
        )
        self.ox = w / 2 + self.dx - (max(u) + min(x)) * self.factor / 2
        self.oy = h / 2 + self.dy - (max(v) + min(y)) * self.factor / 2
        labels = []
        highlights = {
            s["source"]: color
            for chain, color in zip(self.chains, ("#dceefe", "#ffead8"))
            for s in chain
        }
        if not self.manual and self.pending and "span" in self.pending[0]:
            highlights[self.pending[0]["span"]["source"]] = "#dceefe"
        for k, seg in self.g.mm.items():
            p = self.panel(k)
            labels.append(f"{k} · {ROLE_NAMES[p['role']]}")
            a, b, r, t = self.g.box[k]
            item = c.create_polygon(
                *[self.xy(pt) for pt in flatten(seg)],
                fill=highlights.get(
                    k, "#e4f0f9" if self.manual and k == self.focus else "#ffffff"
                ),
                outline="#b5c0cb",
                stipple="gray25" if p["role"] == "IGNORE" else "",
            )
            self.hit[item] = (dict(source=k), "panel", 0)
            tx, ty = self.xy(((a + r) / 2, (b + t) / 2))
            c.create_text(
                tx,
                ty,
                text=labels[-1] if (r - a) * self.factor > 100 else str(k),
                fill="#233c55",
            )
        self.which.config(values=labels)
        self.which.current(self.focus - 1)
        for i, pair in enumerate(self.state["seams"]):
            for s in pair["a"] + pair["b"]:
                self.stroke(s, "#108474", "seams", i)
        for i, hem in enumerate(self.state["hems"]):
            self.stroke(hem["span"], "#8392a4", "hems", i)
        free = list(self.free())
        match = self.g.total(self.chains[0]) - self.g.total(self.chains[1])
        occupied = {s["source"] for s in self.chains[0]}
        for s in free:
            likely = (
                self.manual
                and match > 0.1
                and s["source"] not in occupied
                and abs(self.g.total([s]) - match) <= min(10, match * 0.05)
            )
            pts = self.stroke(
                s,
                "#8d39ac" if likely else "#bf5050" if self.manual else "#9eb2c5",
                "free",
                0,
                4 if likely else 3 if self.manual else 2,
                self.mode.get() == 2,
            )
            if not self.manual:
                continue
            for x, y in (pts[0], pts[-1]):
                c.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#74313b", outline="")
        item = self.pending[0] if self.pending and not self.manual else {}
        if "span" in item:
            self.stroke(item["span"], COLORS[0], "free", 0, 6, True)
        for i, chain in enumerate(self.chains):
            for s in chain:
                self.stroke(s, COLORS[i], "free", 0, 9 if i == 0 else 4, True)
        self.guides(*self.chains)
        self.update_review(free, item)

    def update_review(self, free, item):
        count = len(self.state["seams"])
        hems = len(self.state["hems"])
        done = count + hems
        left = len(self.pending)
        self.ready = not free and not any(self.chains)
        self.status.config(text=f"已处理 {count} 组缝线 · {hems} 段下摆")
        self.progress.config(
            value=done, maximum=max(1, done + left + int(bool(free and not left)))
        )
        if left > 1 and not self.manual:
            if not self.skip.winfo_manager():
                self.skip.pack(side="right", fill="x", expand=True, padx=(5, 0))
        else:
            self.skip.pack_forget()
        self.modify.config(
            text="返回建议"
            if self.manual and left
            else "重新推荐"
            if self.manual
            else "修改配对"
            if item
            else "手动编辑",
        )
        if self.manual:
            if not self.tools.winfo_manager():
                self.tools.pack(before=self.body, fill="x")
        else:
            self.tools.pack_forget()
        adjusted = (
            " · 已调整端片 " + "、".join(self.state["cap_ratios"])
            if self.state.get("cap_ratios")
            else ""
        )
        mode = "仅看异常" if self.quick else "逐组复核"
        self.info.config(
            text=f"{mode} · {len(self.g.mm)} 块裁片 · {self.source}{adjusted}"
        )
        self.primary.config(state="normal", bg="#1265ae")
        self.sums.config(fg="#24425b")
        for widget in self.details:
            widget.config(text="", cursor="")
        if self.ready:
            self.title.config(text="没有待处理项")
            self.sums.config(text="缝线和下摆已全部处理。")
            self.note.config(text="保存后，相同版型可复用规则。")
            self.primary.config(text="保存规则并导出")
            return
        if "span" in item:
            s = item["span"]
            self.title.config(text=f"确认下摆 · 还剩 {left} 项")
            self.details[0].config(
                text=f"{s['source']} 号片  ·  {HEM_NAMES[item['name']]}下摆"
            )
            self.sums.config(text=f"边长  {self.g.total([s]):.2f} mm")
            self.note.config(text="蓝色这条边留作开口，无需缝合。")
            self.primary.config(text="确认下摆    Enter")
            self.modify.config(text="修改下摆")
            return
        reason = review_reason(self.g, self.state, item, self.partial) if item else ""
        self.title.config(
            text=f"手动修改 · 剩 {len(free)} 段"
            if self.manual
            else f"{reason or '确认缝线'} · 剩 {left} 项"
        )
        a, b = map(self.g.total, self.chains)
        for i, (chain, length) in enumerate(zip(self.chains, (a, b))):
            ids = " + ".join(str(k) for k in dict.fromkeys(s["source"] for s in chain))
            self.details[i].config(
                cursor="hand2" if self.manual and chain else "",
                text=("蓝边  " if not i else "橙边  ")
                + (f"{ids} 号片\n{length:.2f} mm" if chain else "待选择")
                + ("   点击重选" if self.manual and chain else ""),
            )
        self.sums.config(
            text=f"长度差  {abs(a - b):.2f} mm" if a and b else "请选两侧要缝合的边"
        )
        self.primary.config(
            text="确认缝合    Enter", state="normal" if a and b else "disabled"
        )
        note = "沿虚线核对两端。蓝橙线重合时，\n橙线会显示在蓝线中间。"
        if self.manual:
            mode = self.mode.get()
            if mode == AUTO:
                if not a or not b:
                    self.sums.config(text="左键点击另一块裁片的对应边" if a or b else "左键点击第一条红边")
                note = "左键依次点两边，按 Enter 确认。\n一对多时，先点长边，再依次点短边。\n再点已选边可取消，紫色为候选。"
            elif mode in (0, 1):
                color = "蓝" if mode == 0 else "橙"
                note = f"左键连续选{color}边，右键选橙边。\n点击「自动配对」可恢复自动选色。"
            elif mode == 2:
                note = "点击红边上的切分位置，再确认长度。"
            elif mode == 3:
                note = "先选下摆位置，再点击要留作开口的边。"
            else:
                note = "点击绿边或灰边，拆除对应缝线或下摆。"
        if a and b and self.over_limit(a, b):
            self.sums.config(fg="#ab4815")
            fix = cap_fix(self.g, self.state, dict(a=self.chains[0], b=self.chains[1]))
            if fix:
                k, h, target = fix
                note = f"超出月牙片容差 {CRESCENT_TOLERANCE_MM:g} mm。建议调整\n{k} 号端片高度至 {target:.2f} mm。\n仅修改导出副本，原图保持不变。"
                self.primary.config(text="查看调整并确认…", bg="#a74b12")
            else:
                note = "长度差超过允许范围，请修改配对。"
                self.primary.config(state="disabled")
        elif reason == "核对方向":
            self.sums.config(fg="#ab4815")
            note = "反向连接的端点距离更短。\n请沿虚线核对两端是否接反。"
        elif reason == "邻近边待核对":
            note = "仅根据距离和长度找到相邻边。\n请确认这两条边确实需要缝合。"
        elif reason == "核对长度":
            self.sums.config(fg="#ab4815")
            note = f"差异为 {abs(a - b) / max(a, b):.1%}，在允许范围内。\n请核对方向和长度后再确认。"
        self.note.config(text=note)


def edit(graph, name, reason):
    root = tk.Toplevel() if tk._default_root else tk.Tk()
    editor = Editor(root, graph, name, reason)
    root.wait_window(root)
    if editor.result is None:
        raise OSError("已取消配对，未覆盖原文件")
    return editor.result


def choose_board(roots, source, reader):
    """Show visible AI board candidates without editing the original."""
    window = tk.Toplevel() if tk._default_root else tk.Tk()
    window.title("选择拼片画板 · " + source.name)
    window.geometry("900x635")
    chosen = []
    ttk.Label(
        window,
        text="请选择包含完整裁片的画板。这里只显示 AI 兼容视图中的可见路径。",
        padding=12,
    ).pack(anchor="w")
    frame = ttk.Frame(window)
    frame.pack(fill="both", expand=True)
    scroll = ttk.Scrollbar(frame)
    scroll.pack(side="right", fill="y")
    c = tk.Canvas(
        frame, background="#f2f6fa", yscrollcommand=scroll.set, highlightthickness=0
    )
    c.pack(fill="both", expand=True)
    scroll.config(command=c.yview)
    c.bind("<MouseWheel>", lambda e: c.yview_scroll(-1 if e.delta > 0 else 1, "units"))

    def select(root):
        chosen.append(root)
        window.destroy()

    for i, root in enumerate(roots):
        x = 10 + (i % 3) * 285
        y = 10 + (i // 3) * 190
        tag = f"board{i}"
        c.create_rectangle(
            x, y, x + 275, y + 180, fill="white", outline="#bed1dc", tags=tag
        )
        draw = reader(root)
        shapes = [flatten(draw(el)) for el in root if el.tag.endswith("}path")]
        xs, ys = zip(*(point for pts in shapes for point in pts))
        scale = min(245 / max(1, max(xs) - min(xs)), 122 / max(1, max(ys) - min(ys)))
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        for pts in shapes:
            coords = [
                (x + 137 + (a - cx) * scale, y + 74 + (b - cy) * scale) for a, b in pts
            ]
            c.create_polygon(*coords, fill="#e0f1f2", outline="#11736d", tags=tag)
        c.create_text(
            x + 135,
            y + 157,
            text=f"第 {root.get('data-artboard')} 页 · {root.get('data-layer')} · {len(shapes)} 片",
            tags=tag,
        )
        c.tag_bind(tag, "<Button-1>", lambda e, r=root: select(r))
    c.config(scrollregion=c.bbox("all"))
    window.wait_window(window)
    if not chosen:
        raise OSError("未选择画板")
    return chosen[0]
