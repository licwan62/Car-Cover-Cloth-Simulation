"""Temporary same-scale vehicle comparisons for the marked lightweight parking scene."""

import hashlib
import json
import math
import re
from pathlib import Path
from typing import ClassVar

import bpy
from mathutils import Euler, Matrix, Vector

COLORS = (
    (0.10, 0.86, 0.76, 1),
    (1, 0.46, 0.13, 1),
    (0.32, 0.55, 1, 1),
    (0.98, 0.32, 0.62, 1),
)
SIDE = Euler((math.pi / 2, 0, 0)).to_quaternion()
DOWN = Euler((0, 0, 0)).to_quaternion()
MODES = (("SIDE", "侧视"), ("FRONT", "正视"), ("TOP", "俯视"))
PER_PAGE = 5
MAX_CARS = 4
_READ = _ROOT = None


def inventory(scene):
    return {o["parking_slot"]: o for o in scene.objects if o.get("parking_id")}


def picked(scene, cars):
    return list(
        dict.fromkeys(k for k in scene.get("cc_choices", "").split(",") if k in cars)
    )


def from_selection(context):
    selection = sorted(
        (o for o in context.selected_objects if o.get("parking_id")),
        key=lambda o: (o != context.active_object, o["parking_slot"]),
    )
    return [o["parking_slot"] for o in selection]


def size_label(o):
    code = o.get("parking_size_code", "")
    return (code + "  " if code else "") + o["parking_size"]


def matching(wm, cars):
    words = wm.cc_park_search.casefold().split()
    # H1 is a size code. H10 is a parking slot.
    code = words[0] if words and re.fullmatch(r"(?:[hlv][0-4]|[scp][0-5]|y[0-7]|j0)", words[0]) else ""
    result = []
    for slot, o in cars.items():
        if code and o.get("parking_size_code", "").casefold() != code:
            continue
        if wm.cc_park_group and wm.cc_park_group != slot[0]:
            continue
        if wm.cc_park_size and wm.cc_park_size != o["parking_size"]:
            continue
        haystack = " ".join(
            [
                slot,
                o["parking_name"],
                o["parking_type"],
                size_label(o),
                o["parking_portrait"],
                " ".join(map(str, o["parking_dimensions_mm"])),
            ]
        )
        if all(word in haystack.casefold() for word in words):
            result.append(slot)
    return sorted(result)


def file_key(lib):
    return str(Path(bpy.path.abspath(lib.filepath)).resolve()).casefold()


def detailed_mesh(o, owned):
    """Link exactly one catalog object. Use the source's transform, without its modifiers."""
    mid = o["parking_id"]
    if not re.fullmatch(r"m-[0-9a-f]{20,32}", mid):
        raise ValueError("车辆编号无效")
    item = _READ(_ROOT() / mid)
    path = item["path"].resolve()
    if item["file_sha256"] != o["parking_sha"]:
        raise ValueError(o.name + " 的原车版本已变，请先刷新轻量版")
    key = str(path).casefold()
    lib = next((lib for lib in bpy.data.libraries if file_key(lib) == key), None)
    ref = next(
        (
            v
            for v in bpy.data.objects
            if v.library == lib and lib and v.get("model_asset_id") == mid
        ),
        None,
    )
    if ref is None:
        with path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != item["file_sha256"]:
                raise ValueError(o.name + " 的单车文件与原库登记不一致")
        with bpy.data.libraries.load(str(path), link=True, relative=True) as (src, dst):
            if item["label"] not in src.objects:
                raise ValueError("原库缺少车辆对象")
            dst.objects = [item["label"]]
        ref = dst.objects[0]
        if lib is None and ref and ref.library:
            owned.add(ref.library.session_uid)
    if (
        not ref
        or ref.is_missing
        or ref.type != "MESH"
        or ref.get("model_asset_id") != mid
    ):
        raise ValueError("原车对象已丢失或编号不一致")
    return ref.data, ref.matrix_basis.copy()


# Never purge unrelated data. A library with an external user must stay loaded.
_OWNED = set()


def release_libraries():
    if not _OWNED:
        return
    users = bpy.data.user_map()
    unused = []
    for lib in list(bpy.data.libraries):
        if lib.session_uid not in _OWNED:
            continue
        linked = {d for d in users if d.library == lib}
        if any(
            other not in linked for d in linked for other in users[d] if other != lib
        ):
            continue
        unused.append(lib)
    if unused:
        bpy.data.batch_remove(ids=unused)
    _OWNED.intersection_update(lib.session_uid for lib in bpy.data.libraries)


def remove_stage(stage):
    if not stage:
        return
    for o in list(stage.objects):
        if not o.get("cc_compare_temp"):
            continue
        if len(o.users_collection) > 1 or o.users > 1:
            stage.objects.unlink(o)
            continue
        camera = o.data if o.type == "CAMERA" else None
        curve = o.data if o.type in {"CURVE", "FONT"} else None
        bpy.data.objects.remove(o, do_unlink=True)
        if camera and not camera.users:
            bpy.data.cameras.remove(camera)
        if curve and not curve.users:
            bpy.data.curves.remove(curve)
    if not stage.objects and not stage.children:
        bpy.data.collections.remove(stage)
    else:
        del stage["cc_stage"]


def attach(stage, name, data, color):
    o = bpy.data.objects.new(name, data)
    stage.objects.link(o)
    o["cc_compare_temp"] = True
    o.color = color
    return o


def label(stage, text, xyz, height, color, side=False, width=20, align="LEFT"):
    font = bpy.data.curves.new("对比标注", "FONT")
    font.body = text
    font.align_x = align
    font.align_y = "CENTER"
    font.size = min(height, width / (max(len(text), 1) * 0.62))
    font.resolution_u = 2
    o = attach(stage, "标注", font, color)
    o.location = xyz
    if side:
        o.rotation_euler = SIDE.to_euler()
    o.hide_select = True


def stroke(stage, paths, color, radius, z, close=False):
    curve = bpy.data.curves.new("对比轮廓", "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = radius
    curve.bevel_resolution = 1
    for path in paths:
        if len(path) < 2:
            continue
        spline = curve.splines.new("POLY")
        spline.points.add(len(path) - 1)
        spline.points.foreach_set("co", [a for x, y in path for a in (x, y, z, 1)])
        spline.use_cyclic_u = close
    o = attach(stage, "原车投影" if close else "标尺", curve, color)
    o.hide_select = True


def dims(o):
    return tuple(o["parking_dimensions_mm"])


def display_name(o):
    return o["parking_slot"] + "   " + size_label(o) + "    " + o["parking_name"]


def dim_label(o):
    return " x ".join(map(str, dims(o))) + " mm"


def draw_traces(stage, cars, mode, anchor):
    """All outlines are from original mesh projections, even in the low-memory mode."""
    length, width, height = [max(v) / 1000 for v in zip(*(dims(o) for o in cars))]
    w = width if mode == "FRONT" else length
    h = width if mode == "TOP" else height
    pad = max(0.10, w / 40)
    gray = (0.18, 0.23, 0.29, 1)
    grid = [((i / 2, 0), (i / 2, h)) for i in range(int(w * 2) + 1)]
    grid += [((0, i / 2), (w, i / 2)) for i in range(int(h * 2) + 1)]
    stroke(stage, grid, gray, 0.0023, -0.04)
    for i in range(int(w) + 1):
        label(
            stage,
            f"{i} m",
            (i, -pad, 0),
            pad * 0.82,
            (0.55, 0.68, 0.82, 1),
            align="CENTER",
        )
    for i, o in enumerate(cars):
        l, b, _ = (v / 1000 for v in dims(o))
        shift = (length - l) * {"NOSE": 0, "MID": 0.5, "REAR": 1}[anchor]
        paths = json.loads(o["parking_profile"])[mode]

        def convert(x, y, shift=shift, b=b):
            if mode == "TOP":
                return (y / 1000 + shift, x / 1000 + (width - b) / 2)
            if mode == "FRONT":
                return (x / 1000 + (width - b) / 2, y / 1000)
            return (x / 1000 + shift, y / 1000)

        stroke(
            stage,
            [[convert(x, y) for x, y in path] for path in paths],
            COLORS[i],
            pad * (0.062 - i * 0.008),
            i * 0.028,
            True,
        )
        y = h + 0.20 + (len(cars) - 1 - i) * pad * 1.46
        label(stage, display_name(o), (0, y, 0), pad * 1.1, COLORS[i], width=w * 0.75)
        label(
            stage,
            dim_label(o),
            (w, y, 0),
            pad * 0.86,
            COLORS[i],
            width=w * 0.27,
            align="RIGHT",
        )
    return DOWN, Vector((w / 2, y / 2, 0)), w + 0.48, y + pad * 4


def arrange(stage, cars, mode, anchor, full):
    length, width, height = [max(v) / 1000 for v in zip(*(dims(o) for o in cars))]
    pitch = max(3.35, width + 0.83)
    rise = height + 0.61
    side = mode == "SIDE"
    n = len(cars)
    for i, o in enumerate(cars):
        data, basis = detailed_mesh(o, _OWNED) if full else (o.data, Matrix.Identity(4))
        v = attach(
            stage,
            "对比 " + o["parking_slot"] + " " + o["parking_name"],
            data,
            COLORS[i],
        )
        v["cc_origin_slot"] = o["parking_slot"]
        l = dims(o)[0] / 1000
        shift = (length - l) * {"NOSE": 0, "MID": 0.5, "REAR": 1}[anchor]
        if side:
            z = (n - 1 - i) * rise
            transform = Matrix.Translation((l / 2 + shift, 0, z)) @ Matrix.Rotation(
                -math.pi / 2, 4, "Z"
            )
            x = -0.28
            label(
                stage,
                display_name(o),
                (x, -0.1, z + 0.98),
                0.23,
                COLORS[i],
                True,
                3.68,
                "RIGHT",
            )
            label(
                stage,
                dim_label(o),
                (x, -0.1, z + 0.62),
                0.205,
                (0.72, 0.79, 0.88, 1),
                True,
                3.32,
                "RIGHT",
            )
        else:
            x = (i - (n - 1) / 2) * pitch
            transform = Matrix.Translation((x, l / 2 + shift, 0))
            front = mode == "FRONT"
            for j, text in enumerate((display_name(o), dim_label(o))):
                d = -0.3 - j * 0.34
                pos = (x, -0.2, d) if front else (x, d, 0.01)
                label(
                    stage,
                    text,
                    pos,
                    0.21,
                    COLORS[i] if not j else (0.72, 0.79, 0.88, 1),
                    front,
                    pitch - 0.12,
                    "CENTER",
                )
        v.matrix_world = transform @ basis
    if side:
        return (
            SIDE,
            Vector(((length - 4) / 2, 0, (n * rise - 0.61) / 2)),
            length + 4.35,
            n * rise,
        )
    if mode == "FRONT":
        return SIDE, Vector((0, 0, (height - 0.76) / 2)), n * pitch, height + 1.05
    return DOWN, Vector((0, (length - 0.76) / 2, 0)), n * pitch, length + 1.15


def viewport(context):
    if context.area and context.area.type == "VIEW_3D":
        return context.area
    return next((a for a in context.screen.areas if a.type == "VIEW_3D"), None)


def frame(area, rotation, center, w, h):
    space = area.spaces.active
    view = space.region_3d
    aspect = max(1, area.width) / max(1, area.height)
    view.view_perspective = "ORTHO"
    view.view_rotation = rotation
    view.view_location = center
    view.view_distance = max(w, h * aspect) * (space.lens / 72) * 1.22


def switch(context, keys, mode, trace=False, full=False, anchor="NOSE"):
    sc = context.scene
    floor = next((c for c in sc.collection.children if c.get("cc_park_floor")), None)
    old = next((c for c in sc.collection.children if c.get("cc_stage")), None)
    area = viewport(context)
    if not floor or not area or area.spaces.active.local_view:
        raise ValueError("请在轻量停车场的普通 3D 视图操作，先退出局部视图")
    if context.mode != "OBJECT":
        raise ValueError("请先切换到物体模式")
    sp = area.spaces.active
    view = sp.region_3d
    if mode == "PARK":
        if old:
            sc.camera = sc.get("cc_prev_camera")
            if "cc_prev_camera" in sc:
                del sc["cc_prev_camera"]
        remove_stage(old)
        floor.hide_viewport = floor.hide_render = False
        snap = sc.get("cc_park_view")
        if snap:
            view.view_location, view.view_rotation, view.view_distance = (
                snap[:3],
                snap[3:7],
                snap[7],
            )
            view.view_perspective = sc.get("cc_park_perspective", "ORTHO")
            del sc["cc_park_view"]
        sc["cc_park_mode"] = "PARK"
        sc["cc_compare_full"] = sc["cc_trace"] = False
        context.view_layer.update()
        release_libraries()
        return
    cars = inventory(sc)
    if not 2 <= len(keys) <= MAX_CARS or len(set(keys)) != len(keys):
        raise ValueError("请选 2 至 4 辆不同的车")
    items = [cars[k] for k in keys]
    stage = bpy.data.collections.new("停车场 · 临时对比")
    stage["cc_stage"] = True
    sc.collection.children.link(stage)
    try:
        if trace:
            full = False
            framing = draw_traces(stage, items, mode, anchor)
        else:
            framing = arrange(stage, items, mode, anchor, full)
    except Exception:
        remove_stage(stage)
        release_libraries()
        raise
    if not old:
        sc["cc_park_view"] = [
            *view.view_location,
            *view.view_rotation,
            view.view_distance,
        ]
        sc["cc_park_perspective"] = view.view_perspective
    if not old and sc.camera:
        sc["cc_prev_camera"] = sc.camera
    rotation, center, w, h = framing
    lens = bpy.data.cameras.new("对比图")
    lens.type = "ORTHO"
    lens.ortho_scale = (
        max(w, h * sc.render.resolution_x / sc.render.resolution_y) * 1.12
    )
    camera = attach(stage, "对比图", lens, (1, 1, 1, 1))
    camera.rotation_euler = rotation.to_euler()
    camera.location = center + rotation @ Vector((0, 0, 40))
    camera.hide_select = True
    sc.camera = camera
    remove_stage(old)
    floor.hide_viewport = floor.hide_render = True
    sc["cc_choices"] = ",".join(keys)
    sc["cc_park_mode"] = mode
    sc["cc_trace"] = trace
    sc["cc_compare_full"] = full
    sc["cc_anchor"] = anchor
    context.view_layer.update()
    camera.hide_set(True)
    frame(area, *framing)
    release_libraries()


def enabled(ctx):
    return bool(ctx.scene and ctx.scene.get("cc_parking") == 1)


class CC_OT_park(bpy.types.Operator):
    bl_idname = "cc.parking"
    bl_label = "停车对比"
    bl_options: ClassVar = {"INTERNAL"}
    action: bpy.props.StringProperty()
    value: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return enabled(context)

    def execute(self, context):
        sc, wm = context.scene, context.window_manager
        op, value = self.action, self.value
        cars = inventory(sc)
        keys = picked(sc, cars)
        mode = sc.get("cc_park_mode", "PARK")
        trace, full = bool(sc.get("cc_trace")), bool(sc.get("cc_compare_full"))
        anchor = sc.get("cc_anchor", "NOSE")
        try:
            if op in {"GROUP", "SIZE", "PAGE", "RESET"}:
                if op == "PAGE":
                    wm.cc_park_page = int(value)
                else:
                    wm.cc_park_page = 0
                    if op in {"GROUP", "RESET"}:
                        wm.cc_park_group = value
                    wm.cc_park_size = value if op == "SIZE" else ""
                    if op == "RESET":
                        wm.cc_park_search = ""
            elif op in {"TOGGLE", "FIRST", "CLEAR"}:
                if op == "CLEAR":
                    keys = []
                elif value in keys:
                    keys.remove(value)
                    if op == "FIRST":
                        keys.insert(0, value)
                elif value in cars:
                    if len(keys) >= MAX_CARS:
                        raise ValueError("最多同时比较四辆，请先移除一辆")
                    keys.append(value)
                if mode != "PARK" and len(keys) >= 2:
                    switch(context, keys, mode, trace, full, anchor)
                else:
                    if mode != "PARK":
                        switch(context, [], "PARK")
                    sc["cc_choices"] = ",".join(keys)
            elif op == "SELECT":
                switch(context, from_selection(context), "SIDE")
            elif op == "PARK":
                switch(context, [], "PARK")
            elif op == "WEB":
                page = _ROOT().parent / "garbage-compare.html"
                if not page.is_file():
                    raise ValueError("没有找到对比页")
                bpy.ops.wm.url_open(url=page.resolve().as_uri() + "#" + ",".join(keys))
            else:
                if op == "MODE":
                    mode = value
                elif op == "ANCHOR":
                    anchor = value
                elif op == "TRACE":
                    trace = not trace
                elif op == "DETAIL":
                    full = not full
                    trace = False
                switch(
                    context,
                    keys,
                    "SIDE" if mode == "PARK" else mode,
                    trace,
                    full,
                    anchor,
                )
        except (RuntimeError, OSError, KeyError, ValueError, TypeError) as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        if context.area:
            context.area.tag_redraw()
        return {"FINISHED"}


def button(layout, action, text, value="", icon="NONE", active=False):
    op = layout.operator("cc.parking", text=text, icon=icon, depress=active)
    op.action, op.value = action, value


def bar(self, context):
    if not enabled(context):
        return
    sc = context.scene
    row = self.layout.row(align=True)
    if sc.get("cc_park_mode") == "PARK":
        if 2 <= len(from_selection(context)) <= MAX_CARS:
            button(row, "SELECT", "对比所选", icon="MOD_ARRAY")
        else:
            button(row, "MODE", "停车对比", "SIDE", icon="MOD_ARRAY")
    else:
        button(row, "PARK", "返回停车场", icon="BACK")
        for code, name in MODES:
            button(row, "MODE", name, code, active=sc.get("cc_park_mode") == code)
        button(row, "TRACE", "叠轮廓", active=bool(sc.get("cc_trace")))
        button(row, "DETAIL", "简化" if sc.get("cc_compare_full") else "看原车")


class CC_PT_park(bpy.types.Panel):
    bl_label = "停车对比"
    bl_category = "停车对比"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"

    @classmethod
    def poll(cls, context):
        return enabled(context)

    def draw(self, context):
        sc, wm = context.scene, context.window_manager
        cars = inventory(sc)
        keys = picked(sc, cars)
        mode = sc.get("cc_park_mode", "PARK")
        panel = self.layout
        if mode == "PARK":
            button(
                panel, "SELECT", "对比视口所选的 2 至 4 辆", icon="RESTRICT_SELECT_OFF"
            )
        else:
            button(panel, "PARK", "返回停车场", icon="BACK")
        controls = panel.column(align=True)
        controls.enabled = len(keys) >= 2
        row = controls.row(align=True)
        for code, name in MODES:
            button(row, "MODE", name, code, active=mode == code)
        row = controls.row(align=True)
        button(row, "TRACE", "轮廓叠加", active=bool(sc.get("cc_trace")))
        button(
            row,
            "DETAIL",
            "返回简化" if sc.get("cc_compare_full") else "加载原车",
            active=bool(sc.get("cc_compare_full")),
        )
        if mode in {"SIDE", "TOP"}:
            row = controls.row(align=True)
            for value, name in (
                ("NOSE", "齐车头"),
                ("MID", "居中"),
                ("REAR", "齐车尾"),
            ):
                button(
                    row,
                    "ANCHOR",
                    name,
                    value,
                    active=sc.get("cc_anchor", "NOSE") == value,
                )
        if (_ROOT().parent / "garbage-compare.html").is_file():
            button(panel, "WEB", "打开尺寸对比页", icon="URL")
        row = panel.row()
        row.label(text=f"已选 {len(keys)}/4    长 × 宽 × 高  mm")
        button(row, "CLEAR", "清空")
        for i, k in enumerate(keys):
            o = cars[k]
            box = panel.box().column(align=True)
            row = box.row(align=True)
            button(
                row, "FIRST", ("基准 " if i == 0 else "设基准 ") + k, k, active=not i
            )
            row.label(text=size_label(o))
            button(row, "TOGGLE", "", k, "X")
            box.label(text=o["parking_name"])
            box.label(text="  ×  ".join(map(str, dims(o))))
            if i:
                box.label(
                    text="差值    "
                    + "    ".join(
                        f"{v - b:+d}" for v, b in zip(dims(o), dims(cars[keys[0]]))
                    )
                )
        panel.separator()
        row = panel.row(align=True)
        row.prop(
            wm,
            "cc_park_search",
            text="",
            icon="VIEWZOOM",
            placeholder="车型、尺码、代码、车位",
        )
        button(row, "RESET", "", icon="FILE_REFRESH")
        grid = panel.grid_flow(columns=3, row_major=True, even_columns=True, align=True)
        button(grid, "GROUP", "全部", active=not wm.cc_park_group)
        for group in sorted({k[0] for k in cars}):
            button(
                grid,
                "GROUP",
                cars[group + "01"]["parking_type"],
                group,
                active=group == wm.cc_park_group,
            )
        if wm.cc_park_group:
            sizes = {
                cars[k]["parking_size"]: size_label(cars[k])
                for k in sorted(cars)
                if k.startswith(wm.cc_park_group)
            }
            grid = panel.grid_flow(
                columns=3, row_major=True, even_columns=True, align=True
            )
            for size in sizes:
                hit = wm.cc_park_size == size
                button(grid, "SIZE", sizes[size], "" if hit else size, active=hit)
        slots = matching(wm, cars)
        pages = max(1, math.ceil(len(slots) / PER_PAGE))
        page = min(wm.cc_park_page, pages - 1)
        row = panel.row(align=True)
        row.label(text=f"{len(slots)} 辆     {page + 1} / {pages}")
        for d, icon in ((-1, "TRIA_LEFT"), (1, "TRIA_RIGHT")):
            col = row.row()
            col.enabled = 0 <= page + d < pages
            button(col, "PAGE", "", str(page + d), icon)
        for k in slots[page * PER_PAGE : (page + 1) * PER_PAGE]:
            o = cars[k]
            col = panel.column(align=True)
            hit = k in keys
            button(
                col,
                "TOGGLE",
                k + "  " + o["parking_name"],
                k,
                "REMOVE" if hit else "ADD",
                hit,
            )
            col.label(text=size_label(o) + "    " + dim_label(o))


def reset(self, context):
    self.cc_park_page = 0


def register(read_item, root):
    global _READ, _ROOT
    _READ, _ROOT = read_item, root
    wm = bpy.types.WindowManager
    wm.cc_park_search = bpy.props.StringProperty(
        options={"SKIP_SAVE", "TEXTEDIT_UPDATE"}, update=reset
    )
    wm.cc_park_group = bpy.props.StringProperty(options={"SKIP_SAVE"})
    wm.cc_park_size = bpy.props.StringProperty(options={"SKIP_SAVE"})
    wm.cc_park_page = bpy.props.IntProperty(min=0, options={"SKIP_SAVE"})
    bpy.utils.register_class(CC_OT_park)
    bpy.utils.register_class(CC_PT_park)
    bpy.types.VIEW3D_MT_editor_menus.append(bar)


def unregister():
    bpy.types.VIEW3D_MT_editor_menus.remove(bar)
    bpy.utils.unregister_class(CC_PT_park)
    bpy.utils.unregister_class(CC_OT_park)
    for attr in ("cc_park_search", "cc_park_group", "cc_park_size", "cc_park_page"):
        delattr(bpy.types.WindowManager, attr)
