"""Apply the current sibling 003 preset once to all compatible scene cloths."""

from pathlib import Path
import runpy

import bpy


def collect_steps(context, preset):
    targets, skipped = [], []
    for obj in context.scene.objects:
        if obj.type != 'MESH':
            continue
        cloths = [m for m in obj.modifiers if m.type == 'CLOTH']
        if not cloths:
            continue
        yield
        reason = preset['collision_proxy_reason'](obj)
        if not reason:
            if len(cloths) != 1:
                reason = "多个布料修改器"
            elif not obj.is_editable or not obj.data.is_editable:
                reason = "只读对象或网格"
            elif cloths[0].point_cache.is_baked:
                reason = "已烘焙"
            else:
                try:
                    preset['prepare_hem_shrink'](obj)
                except (RuntimeError, ValueError) as exc:
                    reason = str(exc)
        if reason:
            skipped.append(f"{obj.name}（{reason}）")
        else:
            targets.append(obj)
    return targets, skipped


class CC_OT_apply_scene_cloth(bpy.types.Operator):
    """更新当前场景的布料，包括局部视图外的对象。将重置模拟时间范围，请重新播放"""

    bl_idname = "cc.apply_scene_cloth"
    bl_label = "批量应用最新布料预设"
    bl_options = {'UNDO', 'BLOCKING'}

    def execute(self, context):
        preset = runpy.run_path(str(Path(__file__).with_name("003_cloth_setup.py")))
        try:
            self._job = preset['ClothJob'](context, self._steps(preset))
            return self._job.start(self, context)
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}

    def modal(self, context, event):
        return self._job.tick(self, context, event)

    def cancel(self, context):
        if hasattr(self, "_job"):
            self._job.close()

    def _steps(self, preset):
        context = bpy.context
        targets, skipped = yield from collect_steps(context, preset)
        for message in skipped:
            print("[CC Cloth] 跳过", message)
        if not targets:
            return skipped[0] if skipped else "当前场景没有布料物体"

        layer = context.view_layer
        members = set(targets)
        selected = []
        for obj in layer.objects:
            if obj in members and not obj.hide_select and not obj.hide_get():
                obj.select_set(True)
                if obj.select_get():
                    selected.append(obj)
            elif obj.select_get():
                obj.select_set(False)
        if selected and layer.objects.active not in selected:
            layer.objects.active = next((o for o in selected if o.visible_get()), selected[0])

        # Match the interactive preset's defaults without copying one cover's
        # custom options to the others. Keep local view and visibility intact.
        for obj in targets:
            for option in ("cc_fast", "cc_vehicle_only", "cc_level"):
                if option not in obj:
                    obj[option] = True
        yield from preset['setup_steps'](candidates=targets)

        message = (f"{preset['PRESET_NAME']} 已应用 {len(targets)} 件，"
                   f"选中 {len(selected)} 件。请从起始帧重新播放")
        if skipped:
            message += f"。跳过 {len(skipped)} 件，首个为 {skipped[0]}"
        return message


if __name__ == "__main__":
    if bpy.app.driver_namespace.get("_cc_cloth_modal_job"):
        raise RuntimeError("已有车衣任务运行中")
    previous = getattr(bpy.types, CC_OT_apply_scene_cloth.__name__, None)
    if previous:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_apply_scene_cloth)
    bpy.ops.cc.apply_scene_cloth()
