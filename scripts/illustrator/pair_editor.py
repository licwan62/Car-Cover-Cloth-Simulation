"""Interactive local sewing editor. No external services or browser dependencies."""

from copy import deepcopy
from math import dist
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

if __package__:
    from .pattern_graph import span, opposite, ROLES, HEMS
    from .reconstructed_seams import flatten
else:
    from pattern_graph import span, opposite, ROLES, HEMS
    from reconstructed_seams import flatten

ROLE_NAMES = dict(
    zip(ROLES, ("主顶片", "顶片插片", "上侧片", "下侧片", "左端片", "右端片", "忽略"))
)
HEM_NAMES = dict(zip(HEMS, ("车头", "车尾", "左侧", "右侧", "其他")))
COLORS = ("#1479cc", "#d56019")
MODES = ("选 A 边", "选 B 边", "切分", "下摆", "拆除")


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
        root.title("缝线配对 · " + name)
        root.geometry(
            f"{min(1380, root.winfo_screenwidth() - 40)}x{min(890, root.winfo_screenheight() - 100)}"
        )
        root.minsize(820, 540)
        self.undo_stack = []
        graph.propose()
        self.state = deepcopy(graph.initial)
        for propose in (graph.spine_plan, graph.automatic, graph.separated_row):
            try:
                suggestion = propose()
                if suggestion:
                    graph.compile(suggestion)
                    self.state = suggestion
                    self.state["panels"].sort(key=lambda panel: panel["source"])
                    break
            except (ValueError, IndexError, ZeroDivisionError):
                continue
        if graph.path.is_file():
            try:
                self.state = graph.load()
            except ValueError as e:
                reason = str(e)
        self.cuts = {}
        self.chains = [[], []]
        self.mode = tk.IntVar(root, 0)
        self.mode.trace_add("write", lambda *_: self.draw())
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
        bar = ttk.Frame(root, padding=8)
        bar.pack(fill="x")
        for i, label in enumerate(MODES):
            ttk.Radiobutton(
                bar, text=label, variable=self.mode, value=i, style="Toolbutton"
            ).pack(side="left", padx=2)
        ttk.Combobox(
            bar,
            textvariable=self.hemlabel,
            values=["自动位置", *HEM_NAMES.values()],
            state="readonly",
            width=9,
        ).pack(side="left", padx=4)
        for label, cmd in (
            ("撤销", self.undo),
            ("清空选择", self.clear),
            ("全图", self.fit),
        ):
            ttk.Button(bar, text=label, command=cmd, width=8).pack(side="left", padx=2)
        self.info = ttk.Label(root, padding=(12, 5), foreground="#854212")
        self.info.pack(fill="x")
        self.info.config(
            text=reason.splitlines()[0][:105]
            if reason
            else "复核后保存。原图保持不变。"
        )
        right = ttk.Frame(root, padding=10, width=240)
        right.pack(side="right", fill="y")
        self.canvas = c = tk.Canvas(root, background="#f2f6fa", highlightthickness=0)
        c.pack(fill="both", expand=True)
        self.status = ttk.Label(right, font=("Microsoft YaHei", 11, "bold"))
        self.status.pack(anchor="w", pady=4)
        self.sums = ttk.Label(right, justify="left", width=29)
        self.sums.pack(anchor="w")
        ttk.Button(right, text="配对 A ↔ B   Enter", command=self.join).pack(
            fill="x", pady=4
        )
        ttk.Label(
            right,
            text="左键选 A，右键选 B，可连选多段。\n沿虚线检查两端方向。滚轮缩放，\n中键拖动。按住 Shift 点击拆除。",
            foreground="#516477",
        ).pack(anchor="w")
        ttk.Separator(right).pack(fill="x", pady=8)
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
        ttk.Separator(right).pack(fill="x", pady=7)
        ttk.Label(
            right,
            text="红色 未处理    绿色 已配对\n紫色 候选边    灰色 下摆",
            foreground="#445f72",
        ).pack(anchor="w")
        ttk.Button(right, text="剩余边全部设为下摆", command=self.finish_hems).pack(
            fill="x", pady=5
        )
        ttk.Button(right, text="清除全部配对和下摆", command=self.reset).pack(fill="x")
        ttk.Button(right, text="保存规则并导出", command=self.accept).pack(
            side="bottom", fill="x", pady=8
        )
        c.bind("<Configure>", self.draw)
        c.bind("<Button-1>", self.click)
        c.bind("<Button-3>", self.click)
        c.bind("<MouseWheel>", self.wheel)
        c.bind("<Button-2>", lambda e: setattr(self, "drag", (e.x, e.y)))
        c.bind("<B2-Motion>", self.pan)
        root.bind("<Control-z>", self.undo)
        root.bind("<Return>", self.join)
        root.bind("<Escape>", self.clear)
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

    def remember(self):
        self.undo_stack.append(deepcopy((self.state, self.cuts, self.chains)))
        self.undo_stack = self.undo_stack[-100:]

    def undo(self, *_):
        if self.undo_stack:
            self.state, self.cuts, self.chains = self.undo_stack.pop()
            self.choose(self.focus)

    def clear(self, *_):
        self.chains = [[], []]
        self.mode.set(0)
        self.draw()

    def reset(self):
        self.remember()
        self.state.update(seams=[], hems=[])
        self.cuts = {}
        self.clear()

    def change_panel(self, *_):
        self.remember()
        p = self.panel(self.focus)
        role = ROLES[list(ROLE_NAMES.values()).index(self.role.get())]
        if role == "CENTER":
            for other in self.state["panels"]:
                if other["role"] == "CENTER":
                    other["role"] = "TOP"
        if role == "IGNORE":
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
        self.clear()

    def free(self):
        for s in self.g.remaining(self.state):
            k = s["source"]
            cuts = [
                s["start"],
                *sorted(x for x in self.cuts.get(k, []) if s["start"] < x < s["end"]),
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
            self.draw()

    def join(self, *_):
        a, b = self.chains
        if not a or not b:
            self.info.config(text="请先选定 A 和 B 两侧，支持一对多")
            return
        if {s["source"] for s in a} & {s["source"] for s in b}:
            self.info.config(text="不能把裁片缝向自身")
            return
        self.remember()
        self.state["seams"].append(dict(a=a, b=b))
        self.clear()
        self.info.config(text="已配对。点绿色缝线查看，Shift 点击可拆除。")

    def accept(self):
        if any(self.chains) or list(self.free()):
            self.info.config(
                text="还有红色未处理边或未确认的选择，请先完成配对或标为下摆"
            )
            return
        try:
            self.g.save(self.state)
        except (ValueError, OSError) as e:
            messagebox.showerror("尚未保存", str(e)[:600], parent=self.root)
            return
        self.result = self.state
        self.root.destroy()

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
        s, kind, index = hits[0]
        k = s["source"]
        mode = 4 if e.state & 1 else 1 if e.num == 3 else self.mode.get()
        if kind == "panel":
            self.choose(k)
            return
        if kind != "free":
            if mode == 4:
                self.remember()
                self.state[kind].pop(index)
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
            self.clear()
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
        for k, seg in self.g.mm.items():
            p = self.panel(k)
            labels.append(f"{k} · {ROLE_NAMES[p['role']]}")
            a, b, r, t = self.g.box[k]
            item = c.create_polygon(
                *[self.xy(pt) for pt in flatten(seg)],
                fill="#e4f0f9" if k == self.focus else "#ffffff",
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
                match > 0.1
                and s["source"] not in occupied
                and abs(self.g.total([s]) - match) <= min(10, match * 0.05)
            )
            pts = self.stroke(
                s,
                "#8d39ac" if likely else "#c64142",
                "free",
                0,
                4 if likely else 3,
                self.mode.get() == 2,
            )
            for x, y in (pts[0], pts[-1]):
                c.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#74313b", outline="")
        for i, chain in enumerate(self.chains):
            for s in chain:
                self.stroke(s, COLORS[i], "free", 0, 5, True)
        self.guides(*self.chains)
        a, b = map(self.g.total, self.chains)
        self.status.config(text=f"{len(self.g.mm)} 片 · 待处理 {len(free)} 段")
        self.sums.config(
            text=f"A  {a:.2f} mm     B  {b:.2f} mm\n差值  {abs(a - b):.2f} mm"
        )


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
        shapes = [flatten(draw(el)) for el in root]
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
            text=f"第 {root.get('data-artboard')} 页 · {root.get('data-layer')} · {len(root)} 片",
            tags=tag,
        )
        c.tag_bind(tag, "<Button-1>", lambda e, r=root: select(r))
    c.config(scrollregion=c.bbox("all"))
    window.wait_window(window)
    if not chosen:
        raise OSError("未选择画板")
    return chosen[0]
