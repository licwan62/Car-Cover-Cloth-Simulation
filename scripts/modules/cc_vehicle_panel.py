"""Read-only vehicle catalog for the project's Blender sidebar."""

import hashlib
import json
import re
import runpy
import textwrap
from pathlib import Path
from typing import ClassVar

import bpy
import bpy.utils.previews
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2] / "blender/vehicle-library"
PAGE_SIZE = 4
_items = {}
_categories = []
_skipped = 0
_stamp = None
_icons = None


def normalize(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def read_item(folder):
    data = json.loads((folder / "asset.json").read_bytes())
    mesh = data["mesh"]
    if data["id"] != folder.name or folder.resolve().parent != ROOT.resolve():
        raise ValueError("目录与车辆 ID 不符")
    path = folder / mesh["file"]
    if (
        path.resolve().parent != folder.resolve()
        or path.suffix.lower() != ".blend"
        or not path.is_file()
    ):
        raise ValueError("找不到单车文件")
    if not data["label"] or mesh["name"] != data["label"] or not data["file_sha256"]:
        raise ValueError("模型清单不完整")
    names = [
        data["label"],
        data["id"],
        data["category"],
        *(o["name"] for o in data["origins"]),
    ]
    for start, end in re.findall(r"(\d{4})[-–](\d{4})", data["label"]):
        names.extend(str(y) for y in range(int(start), int(end) + 1))
    data["search"] = normalize(" ".join(names))
    data["dims"] = (
        " × ".join(str(round(mesh[k + "_mm"])) for k in ("length", "width", "height"))
        + " mm"
    )
    data["path"] = path
    return data


def catalog(force=False):
    global _stamp, _skipped
    stamp = ROOT.stat().st_mtime_ns if ROOT.is_dir() else 0
    if force or stamp != _stamp:
        _stamp = stamp
        _items.clear()
        _icons.clear()
        _skipped = 0
        for folder in ROOT.glob("m-*"):
            try:
                _items[folder.name] = read_item(folder)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print("车辆模型库", folder.name, exc)
                _skipped += 1
        _categories[:] = sorted({a["category"] for a in _items.values()})
    return _items


def matches(query, category):
    tokens = [normalize(t) for t in query.split()]
    return sorted(
        (
            a
            for a in catalog().values()
            if (not category or category == a["category"])
            and all(t in a["search"] for t in tokens)
        ),
        key=lambda a: a["label"].casefold(),
    )


def preview(item):
    key = item["id"]
    if key not in _icons:
        path = ROOT / key / "side.webp"
        if not path.is_file():
            return 0
        try:
            _icons.load(key, str(path), "IMAGE")
        except (OSError, RuntimeError):
            return 0
    return _icons[key].icon_id


def append_vehicle(context, item):
    path = item["path"]
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != item["file_sha256"]:
            raise ValueError("单车文件已变化，请核对模型并刷新")
    with bpy.data.libraries.load(str(path), link=False) as (src, dst):
        if item["label"] not in src.objects:
            raise ValueError("找不到清单中的车辆对象")
        dst.objects = [item["label"]]
    car = dst.objects[0]
    if car is None:
        raise ValueError("车辆对象加载失败")
    layer = context.view_layer
    try:
        if car.type != "MESH" or car.parent or car.get("model_asset_id") != item["id"]:
            raise ValueError("整车网格或永久 ID 不符")
        context.collection.objects.link(car)
        car.hide_viewport = car.hide_render = car.hide_select = False
        layer.update()
        car.hide_set(False)
        if (
            context.space_data
            and context.space_data.type == "VIEW_3D"
            and context.space_data.local_view
        ):
            car.local_view_set(context.space_data, True)
        if not car.visible_get():
            raise ValueError("请切换到可见的活动集合")
        points = [car.matrix_world @ Vector(p) for p in car.bound_box]
        x, y, z = zip(*points)
        car.location -= Vector(((min(x) + max(x)) / 2, (min(y) + max(y)) / 2, min(z)))
        layer.update()
        car.select_set(True)
        if not car.select_get():
            raise ValueError("请切换到可选择的活动集合")
        for obj in context.selected_objects:
            if obj != car:
                obj.select_set(False)
        layer.objects.active = car
    except Exception:
        bpy.data.objects.remove(car, do_unlink=True)
        raise


class CC_OT_vehicle_append(bpy.types.Operator):
    bl_idname = "cc.vehicle_append"
    bl_label = "追加车辆"
    bl_description = "将整车追加到活动集合，居中落地并选中"
    bl_options: ClassVar = {"UNDO"}
    asset_id: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        try:
            item = catalog()[self.asset_id]
            append_vehicle(context, item)
        except (KeyError, ValueError, RuntimeError, OSError, TypeError) as exc:
            self.report({"ERROR"}, f"追加失败 · {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, "已追加 " + item["label"])
        return {"FINISHED"}


class CC_OT_vehicle_browse(bpy.types.Operator):
    bl_idname = "cc.vehicle_browse"
    bl_label = "浏览车辆"
    bl_options: ClassVar = {"INTERNAL"}
    action: bpy.props.StringProperty()
    value: bpy.props.StringProperty()

    def execute(self, context):
        wm = context.window_manager
        if self.action == "refresh":
            catalog(True)
            if wm.cc_body not in _categories:
                wm.cc_body = ""
        elif self.action == "category":
            wm.cc_body = self.value
        elif self.action == "page":
            wm.cc_page = int(self.value)
            return {"FINISHED"}
        wm.cc_page = 0
        return {"FINISHED"}


def browse(layout, action, value="", **kwargs):
    op = layout.operator("cc.vehicle_browse", **kwargs)
    op.action = action
    op.value = str(value)


class CC_PT_vehicle_library(bpy.types.Panel):
    bl_label = "车辆模型库"
    bl_category = "车辆模型库"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"

    def draw(self, context):
        layout = self.layout
        wm = context.window_manager
        row = layout.row(align=True)
        row.prop(
            wm, "cc_query", text="", icon="VIEWZOOM", placeholder="品牌、车型、年份"
        )
        browse(row, "refresh", text="", icon="FILE_REFRESH")
        results = matches(wm.cc_query, wm.cc_body)
        if not _items:
            layout.label(text="未找到可用车辆", icon="ERROR")
            layout.label(text=str(ROOT))
            return
        grid = layout.grid_flow(
            columns=3, row_major=True, even_columns=True, align=True
        )
        for category in ["", *_categories]:
            browse(
                grid,
                "category",
                category,
                text="方正车身"
                if category == "square-body"
                else category.upper() or "全部",
                depress=category == wm.cc_body,
            )
        if _skipped:
            layout.label(text=f"已跳过 {_skipped} 个异常目录", icon="ERROR")
        if not results:
            layout.label(text="没有匹配的车辆")
            return
        pages = (len(results) + PAGE_SIZE - 1) // PAGE_SIZE
        page = min(wm.cc_page, pages - 1)
        row = layout.row(align=True)
        row.label(text=f"{len(results)} 辆   {page + 1} / {pages}")
        for delta, icon in [(-1, "TRIA_LEFT"), (1, "TRIA_RIGHT")]:
            col = row.row(align=True)
            col.enabled = 0 <= page + delta < pages
            browse(col, "page", page + delta, text="", icon=icon)
        if context.mode != "OBJECT":
            layout.label(text="请切换到物体模式追加", icon="INFO")
        width = context.region.width / context.preferences.system.ui_scale
        for item in results[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
            box = layout.box()
            for line in textwrap.wrap(item["label"], max(14, int((width - 55) / 7))):
                box.label(text=line)
            row = box.row(align=True)
            icon = preview(item)
            if icon:
                row.template_icon(
                    icon_value=icon, scale=max(3, min(7, (width - 185) / 20))
                )
            else:
                row.label(text="暂无预览", icon="IMAGE_DATA")
            col = row.column(align=True)
            col.separator(factor=1.6)
            col.label(text=item["dims"])
            col.operator(
                "cc.vehicle_append", text="追加", icon="APPEND_BLEND"
            ).asset_id = item["id"]


def reset_page(self, context):
    self.cc_page = 0


CLASSES = (CC_OT_vehicle_append, CC_OT_vehicle_browse, CC_PT_vehicle_library)


def register():
    global _icons, _stamp, _parking
    _icons = bpy.utils.previews.new()
    _stamp = None
    wm = bpy.types.WindowManager
    wm.cc_query = bpy.props.StringProperty(
        name="搜索车辆", options={"SKIP_SAVE", "TEXTEDIT_UPDATE"}, update=reset_page
    )
    wm.cc_body = bpy.props.StringProperty(options={"SKIP_SAVE"})
    wm.cc_page = bpy.props.IntProperty(min=0, options={"SKIP_SAVE"})
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _parking = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "blender/performance/parking_compare.py")
    )
    _parking["register"](read_item, lambda: ROOT)


def unregister():
    _parking["unregister"]()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    wm = bpy.types.WindowManager
    del wm.cc_page, wm.cc_body, wm.cc_query
    bpy.utils.previews.remove(_icons)
