"""Entry point for 性能优化 → 合并重复车身网格并另存."""

import json
from pathlib import Path
import subprocess
import tempfile

import bpy
from bpy_extras.io_utils import ExportHelper


def suggest_path():
    source = Path(bpy.data.filepath) if bpy.data.filepath else Path.home() / "未命名工程.blend"
    base = source.stem + "_共享车身"
    path = source.with_name(base + ".blend")
    number = 2
    while path.exists():
        path = source.with_name(f"{base}_{number}.blend")
        number += 1
    return path


def start_job(output, selection):
    if output.exists() or (bpy.data.filepath and Path(bpy.data.filepath).resolve() == output):
        raise ValueError("请选择新的副本文件名，目标已存在")
    worker = Path(__file__).with_name("share_worker.py").resolve()
    temp = tempfile.TemporaryDirectory(prefix=".cc-mesh-", dir=output.parent)
    job = Path(temp.name)
    snapshot = job / "snapshot.blend"
    try:
        (job / "selection.json").write_text(json.dumps(selection), encoding="utf-8")
        # Blender normally omits unused materials on save. Retain them in the
        # snapshot, then immediately restore their user flags in the live session.
        unused = [m for m in bpy.data.materials if not m.library and m.users == 0]
        try:
            for material in unused:
                material.use_fake_user = True
            result = bpy.ops.wm.save_as_mainfile(filepath=str(snapshot), copy=True,
                                                 compress=False, relative_remap=True)
        finally:
            for material in unused:
                material.use_fake_user = False
        if result != {'FINISHED'}:
            raise RuntimeError("无法创建当前工程的临时快照")
        with (job / "worker.log").open("wb") as log:
            process = subprocess.Popen(
                [bpy.app.binary_path, "--background", "--factory-startup", "--disable-autoexec",
                 "-t", "2", str(snapshot), "--python-exit-code", "1", "--python", str(worker),
                 "--", str(job), str(output)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        temp.cleanup()
        raise
    return temp, process


class CC_OT_save_shared_meshes(bpy.types.Operator, ExportHelper):
    bl_idname = "cc.save_shared_meshes"
    bl_label = "合并重复车身网格并另存"
    filename_ext = ".blend"
    filter_glob: bpy.props.StringProperty(default="*.blend", options={'HIDDEN'})
    only_selected: bpy.props.BoolProperty(name="仅处理选中的车身", default=False,
                                          description="默认检查工程内所有场景的同名网格副本")

    def invoke(self, context, event):
        self.filepath = str(suggest_path())
        return ExportHelper.invoke(self, context, event)

    def draw(self, context):
        self.layout.prop(self, "only_selected")
        self.layout.label(text="确认后保存当前状态，并在后台生成独立副本。")

    def execute(self, context):
        if context.mode != 'OBJECT':
            self.report({'ERROR'}, "请先退出编辑或雕刻模式，再生成工程副本")
            return {'CANCELLED'}
        selection = [o.name for o in context.selected_objects if o.type == 'MESH'] if self.only_selected else None
        if selection == []:
            self.report({'ERROR'}, "请先选择要检查的车身网格")
            return {'CANCELLED'}
        output = Path(bpy.path.abspath(bpy.path.ensure_ext(self.filepath, ".blend"))).resolve()
        try:
            temp, process = start_job(output, selection)
        except (OSError, RuntimeError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

        def finish():
            if process.poll() is None:
                return 1.0
            job = Path(temp.name)
            try:
                info = json.loads((job / "result.json").read_text(encoding="utf-8"))
                if process.returncode or "error" in info:
                    raise ValueError(info.get("error", "后台进程未正常退出"))
                title = f"已合并 {info['merged']} 份重复网格"
                message = str(output)
            except (OSError, ValueError, KeyError) as exc:
                title = "共享车身副本导出失败"
                message = str(exc)
                if (job / "worker.log").is_file():
                    print((job / "worker.log").read_bytes()[-5000:].decode(errors="replace"))
            finally:
                temp.cleanup()
            print(f"{title}：{message}", flush=True)
            if not bpy.app.background:
                bpy.context.window_manager.popup_menu(
                    lambda menu, ctx: menu.layout.label(text=message), title=title)
            return None

        bpy.app.timers.register(finish, first_interval=1.0, persistent=True)
        self.report({'INFO'}, "正在后台比对车身网格，完成后会显示另存结果")
        return {'FINISHED'}


if __name__ == "__main__":
    previous = getattr(bpy.types, CC_OT_save_shared_meshes.__name__, None)
    if previous is not None:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_save_shared_meshes)
    bpy.ops.cc.save_shared_meshes('INVOKE_DEFAULT')
