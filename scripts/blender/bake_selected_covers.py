"""Bake selected cloth caches using the same frame loop as SVG import."""
from pathlib import Path
import runpy

import bpy


class CC_OT_bake_selected_covers(bpy.types.Operator):
    bl_idname = "cc.bake_selected_covers"
    bl_label = "烘焙选中车衣"
    bl_options = {"UNDO", "BLOCKING"}

    rebuild: bpy.props.BoolProperty(
        name="为高面数原车建立碰撞壳并重设对应布料", default=True,
        description="重新应用对应的 10 或 15 帧预设，覆盖这些车衣的手动布料参数。取消勾选则沿用原车碰撞")

    def invoke(self, context, event):
        if bpy.app.background:
            return self.execute(context)
        setup = runpy.run_path(str(Path(__file__).with_name("003_cloth_setup.py")))
        if any(setup["dense_vehicle"](obj) and obj.get("cc_auto_proxy", True)
               for obj in context.selected_objects
               if any(m.type == "CLOTH" and not m.point_cache.is_baked for m in obj.modifiers)):
            return context.window_manager.invoke_props_dialog(self, width=450)
        return self.execute(context)

    def draw(self, context):
        self.layout.label(text="直接与高面数原车碰撞可能导致单帧长时间无响应", icon="ERROR")
        self.layout.prop(self, "rebuild")
        if self.rebuild:
            self.layout.label(text="仅重设对应车衣的预设和下拉，手动布料参数将被替换")

    def execute(self, context):
        folder = Path(__file__).parent
        setup = runpy.run_path(str(folder / "003_cloth_setup.py"))
        workflow = runpy.run_path(str(folder / "000_svg_to_cloth.py"))
        covers = []
        for obj in context.selected_objects:
            cloths = [m for m in obj.modifiers if m.type == "CLOTH"]
            if not cloths:
                continue
            if len(cloths) != 1 or not obj.is_editable:
                self.report({"WARNING"}, f"{obj.name} 只读或包含多个布料修改器")
                return {"CANCELLED"}
            if not cloths[0].point_cache.is_baked:
                covers.append(obj)
        if not covers:
            self.report({"WARNING"}, "请选中未烘焙的车衣")
            return {"CANCELLED"}

        dense = [obj for obj in covers if self.rebuild and obj.get("cc_auto_proxy", True)
                 and setup["dense_vehicle"](obj)]
        if dense:
            caches = [next(m for m in obj.modifiers if m.type == "CLOTH").point_cache for obj in covers]
            ranges = {(cache.frame_start, cache.frame_end) for cache in caches}
            start, end = caches[0].frame_start, caches[0].frame_end
            if len(ranges) != 1 or start != context.scene.frame_start or end - start not in {9, 14}:
                self.report({"WARNING"}, "重设预设需要统一的 10 或 15 帧范围，请按帧范围分别选择")
                return {"CANCELLED"}
            # runpy returns a copy of the module namespace.
            setup = setup["main"].__globals__
            if end - start == 9:
                setup.update(setup["SVG_QUICK_PREVIEW"])

        def steps():
            with setup["cloth_progress"]() as progress:
                if dense:
                    yield from setup["setup_steps"](lambda pct, text: progress(pct / 2, text), dense)
                yield from workflow["_bake_steps"](
                    covers, progress if dense else lambda pct, text: progress((pct - 50) * 2, text))
            return f"已烘焙 {len(covers)} 件车衣"

        try:
            self._job = setup["ClothJob"](context, steps())
            return self._job.start(self, context)
        except Exception as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

    def modal(self, context, event):
        return self._job.tick(self, context, event)

    def cancel(self, context):
        if hasattr(self, "_job"):
            self._job.close()


if __name__ == "__main__":
    if bpy.app.driver_namespace.get("_cc_cloth_modal_job"):
        raise RuntimeError("已有车衣任务运行中")
    previous = getattr(bpy.types, CC_OT_bake_selected_covers.__name__, None)
    if previous:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_bake_selected_covers)
    bpy.ops.cc.bake_selected_covers("INVOKE_DEFAULT")
