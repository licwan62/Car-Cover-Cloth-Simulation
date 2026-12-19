"""车衣工具 → 导出视图 → 303 批量六视图。"""

import runpy
import time
from pathlib import Path

import bpy
import gpu
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

HERE = Path(__file__).resolve().with_name("batch_views")
SNAP = runpy.run_path(str(HERE / "snapshot.py"))
JOB = runpy.run_path(str(HERE / "job.py"))
INTERNAL = {'INTERNAL'}


class CC_PG_batch_item(bpy.types.PropertyGroup):
    checked: BoolProperty(name="导出")
    row: IntProperty()


class CC_PG_batch_selection(bpy.types.PropertyGroup):
    items: CollectionProperty(type=CC_PG_batch_item)
    index: IntProperty()
    scope: EnumProperty(name="扫描范围", items=[
        ("SCENE", "当前场景", "仅列出当前场景中的布料"),
        ("FILE", "整个工程", "列出此 .blend 全部场景中的布料")])
    query: StringProperty(name="布料名称", options={'TEXTEDIT_UPDATE'}, description="包含该文字，不区分大小写")

    def in_scope(self, row):
        return self.scope == "FILE" or row["current"]

    def matches(self, row):
        return self.in_scope(row) and self.query.strip().casefold() in row["cloth"].casefold()

    def selected(self):
        return [dict(row) for item, row in zip(self.items, CC_OT_batch_pick.rows)
                if item.checked and self.in_scope(row)]


class CC_UL_batch_cloths(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        flags = [self.bitflag_filter_item if data.matches(row) else 0 for row in CC_OT_batch_pick.rows]
        return flags, []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = CC_OT_batch_pick.rows[item.row]
        split = layout.split(factor=0.65)
        split.prop(item, "checked", text=row["cloth"], toggle=False, translate=False)
        split.label(text=f"{row['scene']}   ·   第 {row['frame']} 帧", translate=False)

    def draw_filter(self, context, layout):
        pass  # The name filter above the list is always visible.


class CC_OT_batch_mark(bpy.types.Operator):
    bl_idname = "cc.batch_mark"
    bl_label = "批量勾选布料"
    bl_options = INTERNAL
    action: StringProperty()

    def execute(self, context):
        settings = context.window_manager.cc_six
        for item, row in zip(settings.items, CC_OT_batch_pick.rows):
            match = settings.matches(row)
            if self.action == "ONLY":
                item.checked = match
            elif self.action == "CLEAR":
                item.checked = False
            elif match:
                item.checked = self.action == "ADD"
        return {'FINISHED'}


class CC_OT_batch_pick(bpy.types.Operator):
    bl_idname = "cc.batch_pick"
    bl_label = "批量六视图 · 选择布料"
    rows = ()
    job = None

    def invoke(self, context, event):
        if running():
            return bpy.ops.cc.batch_progress('INVOKE_DEFAULT')
        if context.mode != 'OBJECT' or context.screen.is_animation_playing:
            self.report({'WARNING'}, "请暂停播放并切换到物体模式")
            return {'CANCELLED'}
        settings = context.window_manager.cc_six
        CC_OT_batch_pick.rows = SNAP["discover"](context)
        if not self.rows:
            self.report({'WARNING'}, "工程内未找到带 Cloth 修改器或标准 HEM 顶点组的布料网格")
            return {'CANCELLED'}
        settings.items.clear()
        settings.index = 0
        settings.query = ""
        settings.scope = "SCENE" if self.rows[0]["current"] else "FILE"
        for index in range(len(self.rows)):
            settings.items.add().row = index
        return context.window_manager.invoke_props_dialog(self, width=680, confirm_text="导出…")

    def draw(self, context):
        layout = self.layout
        settings = context.window_manager.cc_six
        layout.prop(settings, "scope", expand=True)
        layout.prop(settings, "query", icon='VIEWZOOM', placeholder="输入布料名，例如 HAIL")
        selected = settings.selected()
        matches = sum(map(settings.matches, self.rows))
        hidden = sum(not settings.matches(row) for row in selected)
        buttons = layout.row(align=True)
        for action, label in [("ONLY", "仅选匹配项" if settings.query.strip() else "全选"),
                              ("ADD", "加选匹配项"), ("REMOVE", "取消匹配项"), ("CLEAR", "清空勾选")]:
            buttons.operator("cc.batch_mark", text=label).action = action
        layout.template_list("CC_UL_batch_cloths", "", settings, "items", settings, "index",
                             rows=min(10, max(4, len(self.rows))), maxrows=12)
        line = layout.row()
        line.alert = bool(hidden)
        line.label(text=f"匹配 {matches} 件    已勾选 {len(selected)} 件    其中筛选外 {hidden} 件")
        layout.label(text="列表显示当前帧。下一步可选择动画末帧、布料末帧或指定帧。", icon='INFO')

    def execute(self, context):
        if not context.window_manager.cc_six.selected():
            self.report({'WARNING'}, "请先勾选要导出的布料")
            return {'CANCELLED'}
        bpy.ops.cc.batch_destination('INVOKE_DEFAULT')
        return {'FINISHED'}


class CC_OT_batch_destination(bpy.types.Operator):
    bl_idname = "cc.batch_destination"
    bl_label = "批量六视图 · 输出设置"
    bl_options = INTERNAL
    directory: StringProperty(name="父目录", subtype='DIR_PATH')
    frame_mode: EnumProperty(name="导出帧", items=[
        ("CURRENT", "各场景当前帧", "使用列表显示的帧和当前布料形态"),
        ("END", "各场景动画末帧", "分别使用各场景的动画结束帧"),
        ("CACHE", "各布料模拟末帧", "使用布料缓存结束帧，无 Cloth 修改器时使用动画末帧"),
        ("CUSTOM", "指定帧", "所有勾选的布料使用同一个绝对帧号")], default="END", options={'SKIP_SAVE'})
    frame_number: IntProperty(name="指定帧号", min=-1048574, max=1048574, default=15)
    zip_output: BoolProperty(name="每件压缩为 ZIP", default=True, options={'SKIP_SAVE'})
    mode: EnumProperty(name="已有同名输出", options={'SKIP_SAVE'}, items=[
        ("SKIP", "跳过已有", "跳过同一布料、车体、帧号和格式的已有输出"),
        ("REPLACE", "替换已有", "整套校验通过后替换，旧版移至批次记录的 previous 下")])
    quality: EnumProperty(name="画质", items=[
        ('8', "快速", "日常检查"), ('32', "精细", "提高分辨率与材质采样")])
    visibility: IntProperty(name="左侧车身透显", subtype='PERCENTAGE', min=0, max=100, default=60)
    timeout: IntProperty(name="单件后台超时（分钟）", min=1, max=720, default=15)

    def invoke(self, context, event):
        if not self.directory:
            base = Path(bpy.data.filepath).parent if bpy.data.filepath else Path.home()
            self.directory = str(base / "SIX_VIEWS")
        return context.window_manager.invoke_props_dialog(self, width=540, confirm_text="开始后台导出")

    def draw(self, context):
        layout = self.layout
        items = context.window_manager.cc_six.selected()
        SNAP["plan_frames"](items, self.frame_mode, self.frame_number)
        frames = sorted({item["frame"] for item in items})
        values = "、".join(map(str, frames[:6])) + ("…" if len(frames) > 6 else "")
        layout.label(text=f"{len(items)} 件布料   ·   每件 1 份 SVG 和 6 张 PNG")
        layout.prop(self, "frame_mode")
        if self.frame_mode == 'CUSTOM':
            layout.prop(self, "frame_number")
        layout.label(text=f"将导出第 {values} 帧，主窗口时间轴保持不变。")
        if any(item["seek"] for item in items):
            layout.label(text="跨帧时临时保存一份工程副本，未烘焙的布料在后台逐帧模拟。", icon='INFO')
        layout.prop(self, "directory")
        layout.prop(self, "zip_output")
        layout.label(text="按 布料名_车体名_第N帧 命名，无法唯一匹配时仅导出布料。")
        layout.prop(self, "mode", expand=True)
        if self.mode == 'REPLACE':
            layout.label(text="校验通过后替换同名输出，旧版保存在批次记录下。", icon='INFO')
        layout.prop(self, "quality")
        layout.prop(self, "visibility", slider=True)
        layout.prop(self, "timeout")
        layout.label(text="逐件后台渲染。可在 3D 视图顶部或再次打开 303 查看进度和取消。")

    def execute(self, context):
        if running() or context.mode != 'OBJECT' or context.screen.is_animation_playing:
            self.report({'WARNING'}, "请等待已有任务结束，暂停播放并切换到物体模式")
            return {'CANCELLED'}
        if not self.directory.strip() or not hasattr(gpu, "init"):
            self.report({'ERROR'}, "请选择输出父目录并使用支持 gpu.init 的 Blender 5.2")
            return {'CANCELLED'}
        try:
            root = Path(bpy.path.abspath(self.directory)).resolve()
            options = {"mode": self.mode, "timeout": self.timeout, "quality": self.quality,
                       "visibility": self.visibility, "project": bpy.data.filepath, "frame_mode": self.frame_mode,
                       "zip_output": self.zip_output}
            items = context.window_manager.cc_six.selected()
            SNAP["plan_frames"](items, self.frame_mode, self.frame_number)
            job = JOB["Batch"](root, items, options, bpy.app.binary_path, SNAP["resolve"])
        except (OSError, ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        CC_OT_batch_pick.job = job
        bpy.types.VIEW3D_MT_editor_menus.append(draw_status)
        bpy.app.handlers.load_pre.append(stop_on_load)
        bpy.app.timers.register(advance, first_interval=0.1)
        self.report({'INFO'}, f"已提交 {len(items)} 件布料，详见 3D 视图顶部")
        return {'FINISHED'}


class CC_OT_batch_cancel(bpy.types.Operator):
    bl_idname = "cc.batch_cancel"
    bl_label = "取消剩余导出"
    bl_description = "终止当前后台渲染并取消未开始的项目，保留已完成的目录"
    bl_options = INTERNAL

    def execute(self, context):
        if running():
            CC_OT_batch_pick.job.cancelled = True
        return {'FINISHED'}


def running():
    job = CC_OT_batch_pick.job
    return job is not None and not job.finished


def summary(layout, job):
    counts = job.counts
    elapsed = int(time.monotonic() - job.started)
    layout.label(text=f"共 {len(job.items)} 件    成功 {counts['success']}    跳过 {counts['skipped']}    "
                      f"失败 {counts['failed']}    用时 {elapsed // 60} 分 {elapsed % 60} 秒")
    if counts["cancelled"] or counts["interrupted"]:
        layout.label(text=f"未完成 {counts['cancelled'] + counts['interrupted']} 件，选择「跳过已有」可继续。")
    if running():
        current = job.items[job.index]
        layout.label(text=f"{current['scene']}  /  {current['cloth']}  ·  第 {current['frame']} 帧")
        layout.progress(factor=job.factor, text=job.status)
        layout.operator("cc.batch_cancel", icon='CANCEL')
    if job.error:
        layout.label(text=job.error, icon='ERROR')
    failures = [item for item in job.items if item["state"] == "failed"]
    for item in failures[:3]:
        layout.label(text=f"{item['cloth']} · {item['error']}", icon='ERROR')
    alone = sum(item["state"] == "success" and not item["vehicle"] for item in job.items)
    if alone:
        layout.label(text=f"其中 {alone} 件仅导出布料，匹配原因见 progress.json", icon='INFO')
    layout.operator("wm.path_open", text="打开输出目录", icon='FILE_FOLDER').filepath = str(job.root)
    layout.operator("wm.path_open", text="查看进度报告和日志", icon='TEXT').filepath = str(job.report)


class CC_OT_batch_progress(bpy.types.Operator):
    bl_idname = "cc.batch_progress"
    bl_label = "批量六视图进度"
    bl_options = INTERNAL

    def invoke(self, context, event):
        job = CC_OT_batch_pick.job
        context.window_manager.popup_menu(lambda menu, ctx: summary(menu.layout, job),
                                          title="批量六视图进度")
        return {'FINISHED'}


def draw_status(self, context):
    job = CC_OT_batch_pick.job
    if running():
        row = self.layout.row(align=True)
        row.operator_context = 'INVOKE_DEFAULT'
        item = job.items[job.index]
        row.operator("cc.batch_progress", text=f"六视图 {job.index + 1}/{len(job.items)}")
        bar = row.row()
        wide = context.area.width > 1150 * context.preferences.system.ui_scale
        bar.ui_units_x = 13 if wide else 6
        stage = " ".join(job.status.split(" · ")[:2]).replace("启动后台 Blender", "启动后台")
        bar.progress(factor=job.factor, text=f"{item['cloth'][:12]} · {stage}" if wide else stage)
        row.operator("cc.batch_cancel", text="", icon='CANCEL')


def detach():
    bpy.types.VIEW3D_MT_editor_menus.remove(draw_status)
    bpy.app.handlers.load_pre.remove(stop_on_load)


def stop_on_load(_):
    if running():
        job = CC_OT_batch_pick.job
        job.cancelled = True
        job.finish()
        detach()


def advance():
    job = CC_OT_batch_pick.job
    job.tick()
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                for region in area.regions:
                    if region.type == 'HEADER':
                        region.tag_redraw()
    if running():
        return 0.4 if job.process else 0.1
    detach()
    print(f"[303] {job.status} {job.report / 'progress.json'}", flush=True)
    if not bpy.app.background:
        bpy.context.window_manager.popup_menu(lambda menu, ctx: summary(menu.layout, job),
                                              title=f"批量六视图 · {job.status}")
    return None


CLASSES = (CC_PG_batch_item, CC_PG_batch_selection, CC_UL_batch_cloths, CC_OT_batch_mark,
           CC_OT_batch_pick, CC_OT_batch_destination, CC_OT_batch_cancel, CC_OT_batch_progress)


def register():
    if hasattr(bpy.types.WindowManager, "cc_six"):
        del bpy.types.WindowManager.cc_six
    for cls in reversed(CLASSES):
        previous = cls.__bases__[0].bl_rna_get_subclass_py(cls.__name__)
        if previous:
            bpy.utils.unregister_class(previous)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.cc_six = PointerProperty(type=CC_PG_batch_selection)


def main():
    previous = getattr(bpy.types, "CC_OT_batch_pick", None)
    if previous and previous.job and not previous.job.finished:
        bpy.ops.cc.batch_progress('INVOKE_DEFAULT')
    else:
        register()
        bpy.ops.cc.batch_pick('INVOKE_DEFAULT')


if __name__ == "__main__":
    main()
