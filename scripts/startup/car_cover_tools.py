"""Blender's per-installation menu for running the project's on-disk scripts."""

from pathlib import Path
import importlib.util
import sys
import traceback
from types import ModuleType

import bpy


SCRIPT_DIR = Path(__file__).resolve().parents[1] / "blender"
WORKFLOW = ("000_svg_to_cloth.py", "SVG 一键生成车衣…")
# Imported by the workflow, with no standalone entry point.
INTERNAL = {"004_reconstructed_cloth.py"}


def run_script(relative_path):
    if bpy.app.driver_namespace.get("_cc_cloth_modal_job"):
        raise RuntimeError("已有车衣任务运行中，请等待完成或按 Esc 停止")
    path = (SCRIPT_DIR / relative_path).resolve()
    if SCRIPT_DIR not in path.parents or path.suffix != ".py":
        raise ValueError("请选择项目脚本目录中的 Python 文件")
    namespace = {"__name__": "__main__", "__file__": str(path),
                 "__package__": None, "_cc_source_directory": SCRIPT_DIR}
    # These wrappers import shared project modules by name. Scope their fresh
    # versions to this run so other Blender tools retain their own imports.
    previous = {}
    try:
        if path.parent == SCRIPT_DIR / "config_driven":
            for name in ("project_config", "seam_naming"):
                source = SCRIPT_DIR.parent / "modules" / (name + ".py")
                module = ModuleType(name)
                module.__file__ = str(source)
                previous[name] = sys.modules.get(name)
                sys.modules[name] = module
                exec(compile(source.read_bytes(), str(source), "exec"), vars(module))
        exec(compile(path.read_bytes(), str(path), "exec"), namespace)
    finally:
        for name, original in previous.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


class CC_OT_run_project_script(bpy.types.Operator):
    bl_idname = "cc.run_project_script"
    bl_label = "运行车衣项目脚本"
    bl_options = {'INTERNAL'}

    relative_path: bpy.props.StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return f"运行 {properties.relative_path}" if properties.relative_path else cls.bl_label

    def execute(self, context):
        try:
            run_script(self.relative_path)
        except Exception as error:
            traceback.print_exc()
            self.report({'ERROR'}, f"{self.relative_path} — {error}")
            return {'CANCELLED'}
        return {'FINISHED'}


def draw_entry(layout, path, title, icon='NONE'):
    entry = layout.operator(CC_OT_run_project_script.bl_idname, text=title, icon=icon)
    entry.relative_path = path


class ScriptGroup:
    def draw(self, context):
        for path, title in self.entries:
            if (SCRIPT_DIR / path).is_file():
                draw_entry(self.layout, path, title)


class CC_MT_dimensions(ScriptGroup, bpy.types.Menu):
    bl_label = "尺寸修改"
    icon = 'FULLSCREEN_ENTER'
    entries = (
        ("resize_vehicle.py", "合并车身并按真实车长缩放…"),
    )


class CC_MT_colliders(ScriptGroup, bpy.types.Menu):
    bl_label = "碰撞体"
    icon = 'MOD_PHYSICS'
    entries = (
        ("200_collision_exterior.py", "生成车身外包络碰撞体"),
    )


class CC_MT_sewing(ScriptGroup, bpy.types.Menu):
    bl_label = "裁片与缝合"
    icon = 'MESH_GRID'
    entries = (
        ("config_driven/000_repair_boundary.py", "修复裁片边界 · 配置版"),
        ("001_remesh.py", "重新划分网格"),
        ("config_driven/001_remesh.py", "重新划分网格 · 配置版"),
        ("002_sew_from_svg.py", "从 SVG 生成缝线…"),
        ("config_driven/002_sew_from_groups.py", "从顶点组生成缝线 · 配置版"),
    )


class CC_MT_cloth_settings(ScriptGroup, bpy.types.Menu):
    bl_label = "布料配置"
    icon = 'MOD_CLOTH'
    entries = (
        ("003_cloth_setup.py", "设置布料与车顶固定…"),
        ("bake_selected_covers.py", "烘焙选中车衣（跳过已烘焙）"),
        ("apply_scene_cloth.py", "选中全场景布料并应用最新预设"),
        ("config_driven/003_cloth_setup.py", "应用布料预设 · 配置版"),
    )


class CC_MT_marks(ScriptGroup, bpy.types.Menu):
    bl_label = "车衣标记"
    icon = 'GREASEPENCIL'
    entries = (
        ("100_marks.py", "后视镜、充电口、车门线与车牌…"),
        ("101_reflective_strips.py", "设置反光条…"),
        ("102_hem_buckles.py", "设置下摆卡扣…"),
        ("103_triangle_marks.py", "设置三角标记…"),
        ("104_pattern_marks.py", "从缝纫 SVG 读取图纸标记…"),
        ("config_driven/100_mirror_marks.py", "后视镜标记 · 配置版"),
    )


class CC_MT_export_views(ScriptGroup, bpy.types.Menu):
    bl_label = "导出视图"
    icon = 'EXPORT'
    entries = (
        ("300_export_three_views.py", "300  三视图…"),
        ("301_export_six_views.py", "301  六视图…"),
        ("302_export_current_view.py", "302  当前视图…"),
        ("303_batch_six_views.py", "303  批量六视图…"),
    )


class CC_MT_scene_tools(ScriptGroup, bpy.types.Menu):
    bl_label = "场景管理"
    icon = 'SCENE_DATA'
    entries = (
        ("line_up.py", "按尺寸排序并排列…"),
        ("collections_to_scenes.py", "将集合拆分为场景"),
    )


GROUPS = (CC_MT_dimensions, CC_MT_colliders, CC_MT_sewing, CC_MT_cloth_settings,
          CC_MT_marks, CC_MT_export_views, CC_MT_scene_tools)
KNOWN = INTERNAL | {WORKFLOW[0]} | {path for group in GROUPS for path, _ in group.entries}


def other_scripts():
    # Keep new scripts discoverable without exposing helpers or background workers.
    for directory in (SCRIPT_DIR, SCRIPT_DIR / "config_driven"):
        for path in sorted(directory.glob("*.py")):
            relative = path.relative_to(SCRIPT_DIR).as_posix()
            if not path.name.startswith("_") and relative not in KNOWN and path.is_file():
                yield relative, path.stem + (" · 配置版" if directory != SCRIPT_DIR else "")


class CC_MT_other_scripts(bpy.types.Menu):
    bl_label = "其他脚本"

    def draw(self, context):
        for path, title in other_scripts():
            draw_entry(self.layout, path, title)


class CC_MT_project_scripts(bpy.types.Menu):
    bl_label = "车衣工具"

    def draw(self, context):
        if (SCRIPT_DIR / WORKFLOW[0]).is_file():
            draw_entry(self.layout, *WORKFLOW, icon='IMPORT')
            self.layout.separator()
        for group in GROUPS:
            if any((SCRIPT_DIR / path).is_file() for path, _ in group.entries):
                self.layout.menu(group.__name__, icon=group.icon)
        if any(other_scripts()):
            self.layout.menu("CC_MT_other_scripts", icon='FILE_SCRIPT')


class CC_MT_performance(bpy.types.Menu):
    bl_label = "性能优化"

    def draw(self, context):
        draw_entry(self.layout, "performance/light_view.py", "轻量视口 / 恢复原视口", 'VIEW3D')
        self.layout.separator()
        op = self.layout.operator(CC_OT_run_project_script.bl_idname, text="合并重复车身网格并另存…")
        op.relative_path = "performance/share_vehicle_meshes.py"


def draw_project_menu(self, context):
    self.layout.menu("CC_MT_project_scripts")
    self.layout.menu("CC_MT_performance")


CLASSES = (CC_OT_run_project_script, *GROUPS, CC_MT_other_scripts, CC_MT_project_scripts, CC_MT_performance)


def register():
    global vehicle_panel
    spec = importlib.util.spec_from_file_location(
        "cc_vehicle_panel", SCRIPT_DIR.parent / "modules/cc_vehicle_panel.py"
    )
    vehicle_panel = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vehicle_panel)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_editor_menus.append(draw_project_menu)
    vehicle_panel.register()


def unregister():
    vehicle_panel.unregister()
    bpy.types.VIEW3D_MT_editor_menus.remove(draw_project_menu)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
