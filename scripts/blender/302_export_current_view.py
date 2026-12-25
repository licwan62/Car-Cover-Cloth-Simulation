"""Render the current view as a self-contained, physically scaled SVG."""

import base64
import runpy
from contextlib import ExitStack
import math
from pathlib import Path
import tempfile
from xml.sax.saxutils import escape

import bpy
from bpy_extras.io_utils import ExportHelper
from mathutils import Vector


def viewport_frame(context):
    if bpy.app.background or context.window is None:
        raise ValueError("请在 Blender 图形界面的 3D 视图中导出")
    obj = context.active_object
    if obj is None or obj.type != 'MESH':
        raise ValueError("请激活用于确定比例的网格物体")
    areas = [a for a in context.window.screen.areas if a.type == 'VIEW_3D']
    if not areas:
        raise ValueError("当前窗口需要有一个 3D 视图")
    area = context.area if context.area in areas else max(areas, key=lambda a: a.width * a.height)
    space = area.spaces.active
    if space.region_quadviews:
        raise ValueError("请退出四分视图后再导出")
    if not obj.visible_get(view_layer=context.view_layer, viewport=space) or obj.hide_render:
        raise ValueError("请激活当前视图中可见并启用了渲染的网格物体")
    graph = context.evaluated_depsgraph_get()
    target = obj.evaluated_get(graph)
    center = target.matrix_world @ (sum((Vector(v) for v in target.bound_box), Vector()) / 8)
    region = space.region_3d
    region.update()
    if region.view_perspective == 'CAMERA':
        camera = space.camera if space.use_local_camera else context.scene.camera
        if camera is None or camera.type != 'CAMERA':
            raise ValueError("相机视图需要有效的场景相机")
        camera = camera.evaluated_get(graph)
        if camera.data.type not in {'PERSP', 'ORTHO'}:
            raise ValueError("全景相机无法生成统一比例的正交投影")
        pose = camera.matrix_world.normalized()
        depth = -(pose.inverted() @ center).z
        corners = camera.data.view_frame(scene=context.scene)
        perspective = camera.data.type == 'PERSP'
        factor = depth / -corners[0].z if perspective else 1.0
        xs = [p.x * factor for p in corners]
        ys = [p.y * factor for p in corners]
        midpoint = Vector(((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, -depth))
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        near, far = camera.data.clip_start, camera.data.clip_end
    else:
        pose = region.view_matrix.inverted()
        depth = -(region.view_matrix @ center).z
        projection = region.window_matrix
        clip = projection @ Vector((0, 0, -depth, 1))
        midpoint = Vector((-clip.x / projection[0][0], -clip.y / projection[1][1], -depth))
        width = 2 * clip.w / projection[0][0]
        height = 2 * clip.w / projection[1][1]
        perspective = region.is_perspective
        near, far = space.clip_start, space.clip_end
        if not perspective:
            # In a free ortho view Blender also displays objects behind the view origin.
            midpoint.z += far
            far *= 2
    if perspective and depth <= 0:
        raise ValueError("活动物体中心在视点后方，请调整视角再导出")
    # Keep the original eye depth and lateral offset, including a shifted camera.
    midpoint.z += depth
    return space, pose @ midpoint, pose.to_quaternion(), width, height, near, far


def render_svg(context, destination, dpi, max_pixels, samples, frame):
    space, eye, rotation, width, height, near, far = frame
    scene = context.scene
    mm_per_unit = scene.unit_settings.scale_length * 1000
    w_mm, h_mm = width * mm_per_unit, height * mm_per_unit
    if not all(math.isfinite(n) and n > 0 for n in (w_mm, h_mm)):
        raise ValueError("当前视图尺寸无效")
    density = min(dpi / 25.4, max_pixels / max(w_mm, h_mm))
    px, py = max(4, round(w_mm * density)), max(4, round(h_mm * density))
    render = scene.render
    destination = Path(destination)
    title = escape(context.active_object.name)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        png = Path(directory) / "material.png"
        with ExitStack() as cleanup:
            def change(owner, **settings):
                for name, value in settings.items():
                    old = getattr(owner, name)
                    cleanup.callback(setattr, owner, name, old)
                    setattr(owner, name, value)

            def add_object(data, collection):
                cleanup.callback(collection.remove, data)
                obj = bpy.data.objects.new(data.name, data)
                cleanup.callback(bpy.data.objects.remove, obj, do_unlink=True)
                scene.collection.objects.link(obj)
                return obj

            lights = []
            for obj in context.view_layer.objects:
                if obj.hide_render:
                    continue
                if not obj.visible_get(view_layer=context.view_layer, viewport=space):
                    change(obj, hide_render=True)
                elif obj.type == 'LIGHT':
                    lights.append(obj)

            camera = add_object(bpy.data.cameras.new("CC_CurrentView"), bpy.data.cameras)
            camera.data.type = 'ORTHO'
            camera.data.sensor_fit = 'HORIZONTAL'
            camera.data.ortho_scale = width
            camera.data.clip_start, camera.data.clip_end = near, far
            camera.location = eye
            camera.rotation_euler = rotation.to_euler()
            if not lights:
                # A broad key light reveals fabric and roughness in unlit modeling scenes.
                target = context.active_object.evaluated_get(context.evaluated_depsgraph_get())
                center = target.matrix_world @ (sum((Vector(p) for p in target.bound_box), Vector()) / 8)
                span = max(target.dimensions.length, 0.001)
                light = add_object(bpy.data.lights.new("CC_Softbox", 'AREA'), bpy.data.lights)
                light.location = center + rotation @ (Vector((-0.6, 0.8, 1.2)) * span)
                light.rotation_euler = (center - light.location).to_track_quat('-Z', 'Y').to_euler()
                light.data.energy = 120 * span ** 2
                light.data.size = span
            change(scene, camera=camera)
            change(render, engine='CYCLES', resolution_percentage=100, resolution_x=px,
                   resolution_y=py, filepath=str(png), film_transparent=True, use_border=False,
                   use_crop_to_border=False, use_compositing=False, use_sequencer=False,
                   use_multiview=False, use_stamp=False, use_file_extension=True)
            aspect = (width / height) / (px / py)
            change(render, pixel_aspect_x=max(1, aspect), pixel_aspect_y=max(1, 1 / aspect))
            image = render.image_settings
            def restore_image_settings(file_format, mode, depth):
                image.file_format = file_format
                image.color_mode = mode
                image.color_depth = depth

            cleanup.callback(restore_image_settings, image.file_format, image.color_mode, image.color_depth)
            image.file_format = 'PNG'
            image.color_mode = 'RGBA'
            image.color_depth = '8'
            change(image, compression=15)
            change(context.view_layer, samples=0)
            change(scene.cycles, samples=samples, use_denoising=True, time_limit=0,
                   use_adaptive_sampling=True, adaptive_min_samples=min(samples, 2),
                   adaptive_threshold=0.05)
            result = bpy.ops.render.render(write_still=True, layer=context.view_layer.name)
            if 'FINISHED' not in result or not png.is_file():
                raise RuntimeError("材质渲染已取消")
        svg = Path(directory) / "current.svg"
        with svg.open('wb') as stream:
            stream.write((
                f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'width="{w_mm:.9g}mm" height="{h_mm:.9g}mm" viewBox="0 0 {w_mm:.9g} {h_mm:.9g}">'
                f'<title>{title} — 当前视图</title><image width="{w_mm:.9g}" height="{h_mm:.9g}" '
                f'preserveAspectRatio="none" xlink:href="data:image/png;base64,'
            ).encode('ascii', 'xmlcharrefreplace'))
            with png.open('rb') as source:
                while chunk := source.read(3 * 65536):
                    stream.write(base64.b64encode(chunk))
            stream.write(b'"/></svg>\n')
        svg.replace(destination)
    return px, py


def is_cover(obj):
    return obj is not None and (any(g.name.startswith('HEM_') for g in obj.vertex_groups)
                                or any(m.type == 'CLOTH' for m in obj.modifiers))


def fit_tools():
    source = Path(__file__).with_name('_fit_views.py') if '__file__' in globals() else None
    if source is None or not source.is_file():
        raise ValueError("套车检查需要同目录的 _fit_views.py，请从车衣工具菜单运行")
    return runpy.run_path(str(source))


def open_output_folder(directory):
    return bpy.ops.wm.path_open(filepath=str(directory))


class CC_OT_export_current_view(bpy.types.Operator, ExportHelper):
    bl_idname = "cc.export_current_view"
    bl_label = "导出当前视图"
    filename_ext = ".svg"
    filter_glob: bpy.props.StringProperty(default="*.svg", options={'HIDDEN'})
    dpi: bpy.props.IntProperty(name="目标 DPI", default=72, min=1, max=1200)
    max_pixels: bpy.props.IntProperty(name="最长边像素上限", default=2048, min=256, max=16384)
    samples: bpy.props.IntProperty(name="最大采样", default=8, min=1, max=1024)

    fit_check: bpy.props.BoolProperty(name="套车检查", default=True,
        description="绿近身，蓝悬空，紫折痕，橙红表示估算拉伸，橙线标出下摆。无平面参照时省略拉伸")
    open_folder: bpy.props.BoolProperty(name="导出后打开目录", default=True)

    def invoke(self, context, event):
        try:
            self._frame = viewport_frame(context)
        except (ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        name = ''.join('_' if c in '<>:"/\\|?*' or ord(c) < 32 else c
                       for c in context.active_object.name).strip().rstrip(' .') or "Object"
        if name.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
                                           *(f'LPT{i}' for i in range(1, 10))}:
            name = '_' + name
        base = Path(bpy.data.filepath).parent if bpy.data.filepath else Path.home()
        stem = name + "_CURRENT_VIEW"
        if is_cover(context.active_object):
            try:
                tools = fit_tools()
                car = tools['vehicle_for'](context, context.evaluated_depsgraph_get(),
                                           context.active_object, self._frame[0])
                stem = tools['fit_stem'](name, car.name, "CURRENT_VIEW")
            except ValueError:
                # The user can still disable the fit check in the save dialog.
                pass
        self.filepath = str(base / (stem + ".svg"))
        return ExportHelper.invoke(self, context, event)

    def draw(self, context):
        self.layout.use_property_split = True
        if is_cover(context.active_object):
            self.layout.prop(self, "fit_check")
        self.layout.label(text="正交 1:1 · 透明背景")
        if hasattr(self, "_frame"):
            scale = context.scene.unit_settings.scale_length * 1000
            w, h = (v * scale for v in self._frame[3:5])
            density = min(self.dpi / 25.4, self.max_pixels / max(w, h))
            self.layout.label(text=f"{w:.1f} × {h:.1f} mm")
            self.layout.label(text=f"{max(4, round(w*density))} × {max(4, round(h*density))} px")
        self.layout.prop(self, "dpi")
        self.layout.prop(self, "max_pixels")
        if not self.fit_check or not is_cover(context.active_object):
            self.layout.prop(self, "samples")

        self.layout.prop(self, "open_folder")

    def execute(self, context):
        path = Path(bpy.path.abspath(bpy.path.ensure_ext(self.filepath, ".svg")))
        try:
            frame = getattr(self, "_frame", None) or viewport_frame(context)
            result = None
            obj = context.active_object
            if self.fit_check and is_cover(obj):
                result = fit_tools()['export_current'](context, path, frame, self.dpi, self.max_pixels)
            px, py = result or render_svg(context, path, self.dpi, self.max_pixels, self.samples, frame)
        except (OSError, ReferenceError, RuntimeError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"已导出 {path}（{px} × {py} px）")
        if self.open_folder and not bpy.app.background:
            try:
                if 'FINISHED' not in open_output_folder(path.parent):
                    self.report({'WARNING'}, "文件已导出，无法打开输出目录")
            except (OSError, RuntimeError) as exc:
                self.report({'WARNING'}, f"文件已导出，无法打开输出目录：{exc}")
        return {'FINISHED'}


if __name__ == "__main__":
    previous = getattr(bpy.types, CC_OT_export_current_view.__name__, None)
    if previous is not None:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_export_current_view)
    bpy.ops.cc.export_current_view('INVOKE_DEFAULT')
