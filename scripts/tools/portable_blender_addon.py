"""Blender entry point installed at the root of the portable package."""

bl_info = {
    "name": "车衣工具 · 性能优化 · 车辆模型库",
    "author": "Car Cover Cloth Simulation",
    "version": (1, 1, 0),
    "blender": (5, 2, 0),
    "location": "3D 视图 > 车衣工具 / 性能优化 / N 侧栏",
    "description": "车衣制作、车辆追加、视图导出与场景优化",
    "category": "3D View",
}

from pathlib import Path

import bpy

from . import updater
from .scripts.startup import car_cover_tools as menu

DEFAULT_LIBRARY = Path(__file__).resolve().parent / "blender/vehicle-library"


def set_library(self, context):
    panel = menu.vehicle_panel
    panel.ROOT = (
        Path(bpy.path.abspath(self.library)).resolve()
        if self.library
        else DEFAULT_LIBRARY
    )
    panel.catalog(force=True)


class CC_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    library: bpy.props.StringProperty(
        name="单车库目录",
        subtype="DIR_PATH",
        update=set_library,
        description="选择包含 library.json 和 m- 开头子目录的 vehicle-library 文件夹，留空使用随包模型",
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "library")
        if updater.CC_OT_update_suite.is_registered:
            updater.draw(self, context)
        layout.label(
            text="请选择包含 library.json 的 vehicle-library 目录，留空使用随包模型。"
        )
        layout.label(text="安装更新或卸载会移除随包模型，请将自建模型保存在外部目录。")
        layout.label(text=str(menu.vehicle_panel.ROOT))


def register():
    if hasattr(bpy.types, "CC_PT_vehicle_library"):
        raise RuntimeError("车衣工具已由启动脚本加载，请勿重复启用插件")
    bpy.utils.register_class(CC_AddonPreferences)
    menu.register()
    if not DEFAULT_LIBRARY.exists():
        bpy.utils.register_class(updater.CC_OT_update_suite)
        menu.CC_MT_project_scripts.append(updater.draw)
    prefs = bpy.context.preferences.addons.get(__package__)
    if prefs and prefs.preferences.library:
        set_library(prefs.preferences, bpy.context)


def unregister():
    if updater.CC_OT_update_suite.is_registered:
        menu.CC_MT_project_scripts.remove(updater.draw)
        bpy.utils.unregister_class(updater.CC_OT_update_suite)
    menu.unregister()
    bpy.utils.unregister_class(CC_AddonPreferences)
