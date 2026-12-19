"""AI 画板预览与 PDF 导出工作台。"""
import os
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pymupdf

from export_ai_pdf import ROOT, export
from .board_formats import DEFAULT_PLT_WIDTH, numeric_plot_width, export_format


PICKUPS = {"PK-L_0814", "PK-M_0814", "PK-S_0814", "PK-XL_0814",
           "PK-XXL-645_0814", "PK-XXL-680_0814"}
MODES = {"整体及分片": "both", "仅整体": "whole", "仅分片": "split"}


def destination(path):
    ai = ROOT / "AI"
    return ROOT / "PDF" / path.parent.relative_to(ai) if path.is_relative_to(ai) else path.parent


class Workbench:
    def __init__(self, window):
        self.window = window
        window.title("AI 画板 · 多格式导出工作台")
        window.geometry("1080x740")
        window.minsize(740, 480)
        self.files = []
        self.current = None
        self.drafts = {}
        self.entries = []
        self.checked = []
        self.selections = {}
        self.last_output = None
        self.stop = threading.Event()
        self.images = []
        self.events = queue.Queue()
        self.cache = tempfile.TemporaryDirectory(prefix="ai_board_preview_", ignore_cleanup_errors=True)
        self.busy = False
        self.search = tk.StringVar()
        self.mode = tk.StringVar(value="整体及分片")
        self.format = tk.StringVar(value="PDF")
        self.width_file = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AI-Artboards" / "plt-width.txt"
        try:
            saved = numeric_plot_width(self.width_file.read_text("utf-8"))
        except (OSError, ValueError):
            saved = DEFAULT_PLT_WIDTH
        self.width = tk.StringVar(value=saved)
        self.replace = tk.BooleanVar()
        self.status = tk.StringVar(value="请选择 AI 文件")
        bar = ttk.Frame(window, padding=10)
        bar.pack(fill="x")
        for title, action in [("打开文件", self.choose_file), ("打开目录", self.choose_dir),
                              ("导出当前", lambda: self.start([self.current])),
                              ("导出列表", lambda: self.start(self.visible)),
                              ("查看输出", self.open_output)]:
            ttk.Button(bar, text=title, command=action).pack(side="left", padx=3)
        settings = ttk.Frame(window, padding=(12, 0, 12, 6))
        settings.pack(fill="x")
        ttk.Label(settings, text="导出格式").pack(side="left")
        picker = ttk.Combobox(settings, textvariable=self.format, values=("PDF", "SVG", "PLT", "CDR"),
                              width=6, state="readonly")
        picker.pack(side="left", padx=6)
        self.mode_picker = ttk.Combobox(settings, textvariable=self.mode, values=list(MODES),
                                        state="readonly", width=10)
        self.mode_picker.pack(side="left", padx=6)
        self.width_field = ttk.Frame(settings)
        ttk.Label(self.width_field, text="PLT 线宽 (mm)").pack(side="left")
        width_entry = ttk.Entry(self.width_field, textvariable=self.width, width=10)
        width_entry.pack(side="left", padx=6)
        width_entry.bind("<FocusOut>", self.save_width)
        self.format.trace_add("write", self.format_changed)
        ttk.Checkbutton(settings, text="覆盖同名文件", variable=self.replace).pack(side="left")
        body = ttk.Panedwindow(window, orient="horizontal")
        body.pack(fill="both", expand=True, padx=12)
        left, right = ttk.Frame(body), ttk.Frame(body)
        body.add(left, weight=1)
        body.add(right, weight=4)
        ttk.Label(left, text="搜索 AI 文件").pack(anchor="w")
        ttk.Entry(left, textvariable=self.search).pack(fill="x", pady=5)
        self.listbox = tk.Listbox(left, width=26, exportselection=False)
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self.select)
        self.search.trace_add("write", lambda *_: self.refresh())
        self.title = ttk.Label(right, padding=6, font=("Microsoft YaHei", 12, "bold"))
        self.title.pack(fill="x")
        controls = ttk.Frame(right)
        controls.pack(fill="x")
        for caption, value in [("全选当前画板", True), ("清空选择", False)]:
            ttk.Button(controls, text=caption, command=lambda v=value: self.select_all(v)).pack(side="left")
        self.canvas = tk.Canvas(right, background="white", highlightthickness=0)
        scroll = ttk.Scrollbar(right, command=self.canvas.yview)
        scroll.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(fill="both", expand=True)
        self.rows = ttk.Frame(self.canvas)
        region = self.canvas.create_window(0, 0, anchor="nw", window=self.rows)
        self.rows.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(region, width=e.width))
        window.bind("<MouseWheel>", self.wheel)
        ttk.Label(window, textvariable=self.status, padding=8).pack(fill="x")
        ai = ROOT / "AI"
        self.load_directory(next((ai / name for name in ("皮卡", "通用") if (ai / name).is_dir()), ai))
        window.protocol("WM_DELETE_WINDOW", self.close)

    def format_changed(self, *_):
        if self.format.get() == "PLT":
            self.width_field.pack(side="left")
        else:
            self.width_field.pack_forget()
        single = self.format.get() in {"SVG", "PLT"}
        if single:
            self.mode.set("仅分片")
        self.mode_picker.configure(state="disabled" if single else "readonly")

    def save_width(self, _):
        try:
            width = numeric_plot_width(self.width.get())
            self.width_file.parent.mkdir(parents=True, exist_ok=True)
            self.width_file.write_text(width, encoding="utf-8")
        except ValueError:
            return
        except OSError:
            self.status.set("当前线宽已生效，本机未能保存偏好")

    def wheel(self, event):
        if str(event.widget).startswith(str(self.canvas)):
            self.canvas.yview_scroll(-int(event.delta / 120), "units")

    def remember(self):
        if self.current and self.entries:
            self.drafts[self.current] = [entry.get().strip() for entry in self.entries]
            self.selections[self.current] = [i for i, v in enumerate(self.checked, 1) if v.get()]

    def select_all(self, value):
        for check in self.checked:
            check.set(value)

    def load_directory(self, folder):
        self.files = sorted(p.resolve() for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".ai")
        self.base = folder
        self.search.set("")

    def choose_dir(self):
        folder = filedialog.askdirectory()
        if folder:
            self.load_directory(Path(folder))

    def choose_file(self):
        name = filedialog.askopenfilename(filetypes=[("Illustrator", "*.ai")])
        if name:
            path = Path(name).resolve()
            self.files = [path]
            self.base = path.parent
            self.search.set("")

    def refresh(self):
        self.visible = [p for p in self.files if self.search.get().casefold() in str(p.relative_to(self.base)).casefold()]
        self.listbox.delete(0, "end")
        for path in self.visible:
            self.listbox.insert("end", str(path.relative_to(self.base)))
        if self.visible:
            index = self.visible.index(self.current) if self.current in self.visible else 0
            self.listbox.selection_set(index)
            self.show(self.visible[index])
        else:
            self.show(None)

    def select(self, _):
        selected = self.listbox.curselection()
        if selected:
            self.show(self.visible[selected[0]])

    def show(self, path):
        self.remember()
        for child in self.rows.winfo_children():
            child.destroy()
        self.current, self.entries, self.images = path, [], []
        self.checked = []
        self.canvas.yview_moveto(0)
        self.title.configure(text=path.name if path else "没有匹配的文件")
        if not path:
            self.status.set("")
            return
        try:
            try:
                doc = pymupdf.open(path)
                if not doc.is_pdf or not doc.page_count:
                    doc.close()
                    raise ValueError("缺少 PDF 预览")
            except (RuntimeError, ValueError):
                with tempfile.TemporaryDirectory(dir=self.cache.name, ignore_cleanup_errors=True) as tmp:
                    export(path, Path(tmp), "whole", None, False)
                    doc = pymupdf.open(stream=(Path(tmp) / (path.stem + ".pdf")).read_bytes(), filetype="pdf")
            with doc:
                labels = self.drafts.get(path) or self.defaults(path, len(doc))
                for i, page in enumerate(doc):
                    row = ttk.Frame(self.rows, padding=8)
                    row.pack(fill="x")
                    check = tk.BooleanVar(value=i+1 in self.selections.get(path, []))
                    self.checked.append(check)
                    ttk.Checkbutton(row, text=f"画板 {i+1}", variable=check).pack(side="left")
                    scale = min(240 / page.rect.width, 148 / page.rect.height)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                    photo = tk.PhotoImage(data=pix.tobytes("png"))
                    self.images.append(photo)
                    preview = tk.Label(row, image=photo, width=250, height=152, background="white")
                    preview.pack(side="left")
                    fields = ttk.Frame(row, padding=12)
                    fields.pack(side="left", fill="x", expand=True)
                    ttk.Label(fields, text=f"画板 {i+1}   ·   分片文件名后缀").pack(anchor="w")
                    var = tk.StringVar(value=labels[i] if i < len(labels) else f"画板 {i+1}")
                    self.entries.append(var)
                    ttk.Entry(fields, textvariable=var).pack(fill="x", pady=6)
                self.status.set(f"{len(doc)} 个画板   ·   勾选后点击导出，再选择保存位置")
        except Exception as exc:
            self.entries.clear()
            self.status.set(f"预览失败  {exc}")

    @staticmethod
    def defaults(path, count):
        if path.parent in (ROOT / "AI" / "皮卡", ROOT / "AI" / "通用") and path.stem in PICKUPS and count == 4:
            return ["版型", "车型参考", "拼片", "用料"]
        return [f"画板 {i+1}" for i in range(count)]

    def open_output(self):
        if self.last_output and self.last_output.is_dir():
            os.startfile(self.last_output)
        else:
            self.status.set("本次尚未选择导出目录")

    def start(self, paths):
        self.remember()
        jobs = []
        mode, overwrite = MODES[self.mode.get()], self.replace.get()
        kind = self.format.get()
        try:
            width = numeric_plot_width(self.width.get()) if kind == "PLT" else DEFAULT_PLT_WIDTH
        except ValueError as exc:
            messagebox.showerror("线宽无效", str(exc))
            return
        for path in paths:
            selected = self.selections.get(path, [])
            if not selected:
                continue
            names = self.drafts.get(path)
            if names is None and path.parent == ROOT / "AI" / "皮卡" and path.stem in PICKUPS:
                names = self.defaults(path, 4)
            if mode != "whole" and names and any(not n or any(c in '<>:"/\\|?*' for c in n) for i,n in enumerate(names,1) if i in selected):
                messagebox.showerror("分片名称无效", path.name + " 含空白后缀或文件名禁用字符")
                return
            jobs.append((path, names, selected))
        if self.busy:
            return
        if not jobs:
            self.status.set("请先勾选要导出的画板")
            return
        chosen = filedialog.askdirectory(parent=self.window, title=f"选择 {kind} 导出目录",
                                         initialdir=self.last_output or self.base)
        if not chosen:
            return
        folder = self.last_output = Path(chosen)
        self.stop.clear()
        self.busy = True
        dialog = tk.Toplevel(self.window)
        dialog.title(f"正在导出 {kind}")
        dialog.transient(self.window)
        def cancel():
            self.stop.set()
            dialog.withdraw()
            self.status.set("正在完成当前文件，后续文件已取消")
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        progress = ttk.Label(dialog, padding=24, text=f"正在准备 {kind} 文件…")
        progress.pack()
        ttk.Button(dialog, text="取消后续文件", command=cancel).pack(pady=8)

        def run():
            failures = []
            completed = 0
            for i, (path, names, selected) in enumerate(jobs, 1):
                if self.stop.is_set():
                    break
                self.events.put(("progress", f"{i} / {len(jobs)}    {path.name}"))
                try:
                    target = folder / path.parent.relative_to(base) if batch else folder
                    export_format(path, target, mode, names, overwrite, selected, kind, width)
                    completed += 1
                except Exception as exc:
                    failures.append(f"{path.name}　{exc}")
            self.events.put(("done", (completed, failures)))

        def poll():
            while not self.events.empty():
                kind, data = self.events.get()
                if kind == "progress":
                    progress.configure(text=data)
                else:
                    self.busy = False
                    dialog.destroy()
                    completed, failures = data
                    self.status.set(f"已导出 {completed} / {len(jobs)} 个 AI 文件   ·   {folder}")
                    if failures:
                        messagebox.showerror("导出结果", "\n".join(failures))
                    return
            self.window.after(120, poll)

        base, batch = self.base, len(paths) > 1
        threading.Thread(target=run, daemon=False).start()
        poll()

    def close(self):
        self.stop.set()
        self.cache.cleanup()
        self.window.destroy()


def launch():
    window = tk.Tk()
    Workbench(window)
    window.mainloop()
