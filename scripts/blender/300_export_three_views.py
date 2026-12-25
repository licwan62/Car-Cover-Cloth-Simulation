"""按实际毫米尺寸导出活动网格的侧、前、顶视图及独立 PNG。"""

import base64
import runpy
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
from xml.sax.saxutils import escape

import bpy
from mathutils import Matrix, Vector


RASTER_PX_PER_MM = 0.125
LEFT_SIGN = -1
FRONT_SIGN = -1
WORKBENCH_COLOR_TYPE = 'TEXTURE'
TRANSPARENT_PNG = True
PNG_COMPRESSION = 15
WORKBENCH_AA = '32'
OUTPUT_FOLDER = "MEASURE_VIEWS"


def safe_object_name(name):
    name = ''.join('_' if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name)
    name = name.strip().rstrip(' .') or 'CAR'
    reserved = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
                *(f'LPT{i}' for i in range(1, 10))}
    return '_' + name if name.split('.')[0].upper() in reserved else name


def write_atlas(path, name, views):
    length, height = views[0][2:4]
    width = views[1][2]
    # Scale annotations and whitespace only. All image coordinates remain in mm.
    unit = min(length / 5000, width / 1600, height / 1000)
    margin, gap = 205 * unit, 225 * unit
    upper = 490 * unit
    lower = upper + height + 310 * unit
    sheet_w = 2 * margin + length + gap + width
    sheet_h = lower + width + margin
    positions = [(margin, upper), (margin + length + gap, upper), (margin, lower)]
    with path.open('wb') as stream:
        def emit(line):
            stream.write((line + '\n').encode('ascii', 'xmlcharrefreplace'))

        def dimension(x, y, span, label, angle=0):
            tick = 16 * unit
            emit(f'<g transform="translate({x} {y}) rotate({angle})">'
                 f'<path d="M0 0H{span} M0 {-tick}V{tick} M{span} {-tick}V{tick}" '
                 f'stroke="#52758c" stroke-width="{2 * unit}"/>'
                 f'<text x="{span / 2}" y="{-25 * unit}" text-anchor="middle" '
                 f'fill="#245977">{label} = {span:.0f} mm</text></g>')

        emit(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
             f'width="{sheet_w}mm" height="{sheet_h}mm" viewBox="0 0 {sheet_w} {sheet_h}" '
             f'font-family="Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif" fill="#192f40">'
             f'<rect id="BACKGROUND" width="100%" height="100%" fill="white"/>')
        title_size = min(155 * unit, (sheet_w - 2 * margin) / max(1, len(name)))
        emit(f'<g id="TITLE_ROW"><text id="TITLE_TEXT" x="{margin}" y="{200 * unit}" '
             f'font-size="{title_size}" font-weight="bold">{escape(name)}</text>'
             f'<path id="TITLE_DIVIDER" stroke="#8fa5b6" stroke-width="{3 * unit}" '
             f'd="M{margin} {280 * unit}H{sheet_w - margin}"/></g>')
        for (key, label, w, h, png, *_), (x, y) in zip(views, positions):
            emit(f'<g id="{key}_VIEW" transform="translate({x} {y})">'
                 f'<text id="{key}_VIEW_LABEL" y="{-58 * unit}" font-size="{64 * unit}" '
                 f'font-weight="bold">{label} / {key}</text>')
            stream.write((f'<image id="{key}_VIEW_IMAGE" width="{w}" height="{h}" '
                          f'preserveAspectRatio="none" xlink:href="data:image/png;base64,').encode())
            with png.open('rb') as source:
                while chunk := source.read(3 * 65536):
                    stream.write(base64.b64encode(chunk))
            emit(f'"/><rect id="{key}_VIEW_BOX" width="{w}" height="{h}" '
                 f'fill="none" stroke="#bfccd5" stroke-width="{2 * unit}"/></g>')
        emit(f'<g id="DIMENSIONS" font-size="{52 * unit}">')
        for (key, _, w, h, *_), (x, y) in zip(views, positions):
            dimension(x, y + h + 130 * unit, w, 'W' if key == 'FRONT' else 'L')
            edge = x + w + 125 * unit if key == 'FRONT' else x - 80 * unit
            dimension(edge, y + h, h, 'W' if key == 'TOP' else 'H', -90)
        emit('</g></svg>')


def export_views(output_dir=None, folder_name=None, *, fit_check=True, body_visibility=60, aa=WORKBENCH_AA):
    obj = bpy.context.active_object
    if obj is None or obj.type != 'MESH':
        raise RuntimeError("请先激活需要导出的 Mesh")
    name = safe_object_name(obj.name)
    base = Path(bpy.path.abspath('//')) if bpy.data.filepath else Path.home() / 'Desktop'
    parent = Path(output_dir) if output_dir is not None else base / OUTPUT_FOLDER
    output = parent / safe_object_name(folder_name or obj.name)
    output.mkdir(parents=True, exist_ok=True)
    prefix = name + "_THREE_VIEW" if output_dir is not None else name
    if fit_check and not bpy.app.background and is_cover(obj):
        atlas = fit_tools()['export_atlas'](bpy.context, output, name, 'THREE_VIEW', 3, aa, LEFT_SIGN, FRONT_SIGN,
                                            body_visibility / 100)
        if atlas:
            return atlas
    scene = bpy.context.scene
    target = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    corners = [target.matrix_world @ Vector(p) for p in target.bound_box]
    low = Vector(tuple(min(p[i] for p in corners) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in corners) for i in range(3)))
    size, center = high - low, (low + high) / 2
    if min(size) <= 0:
        raise ValueError("模型包围盒必须具有非零长、宽、高")
    mm = (scene.unit_settings.scale_length or 1) * 1000
    length, width, height = max(size.x, size.y) * mm, min(size.x, size.y) * mm, size.z * mm
    along, across = Vector((1, 0, 0)), Vector((0, 1, 0))
    if size.y > size.x:
        along, across = across, along
    up = Vector((0, 0, 1))
    views = [
        ('LEFT', '侧视', length, height, output / f'{prefix}_LEFT.png', across * LEFT_SIGN, up),
        ('FRONT', '前视', width, height, output / f'{prefix}_FRONT.png', along * FRONT_SIGN, up),
        ('TOP', '顶视', length, width, output / f'{prefix}_TOP.png', up, across),
    ]
    render = scene.render
    with ExitStack() as cleanup:
        def change(owner, **settings):
            for key, value in settings.items():
                old = getattr(owner, key)
                if old != value:
                    cleanup.callback(setattr, owner, key, old)
                    setattr(owner, key, value)

        data = bpy.data.cameras.new("__MEASURE_CAMERA")
        cleanup.callback(bpy.data.cameras.remove, data)
        camera = bpy.data.objects.new(data.name, data)
        cleanup.callback(bpy.data.objects.remove, camera, do_unlink=True)
        scene.collection.objects.link(camera)
        data.type = 'ORTHO'
        data.sensor_fit = 'HORIZONTAL'
        data.clip_start, data.clip_end = max(size) * 0.0001, max(size) * 10
        change(scene, camera=camera)
        change(render, engine='BLENDER_WORKBENCH', film_transparent=TRANSPARENT_PNG,
               resolution_percentage=100, use_border=False, use_crop_to_border=False,
               use_compositing=False, use_sequencer=False, use_multiview=False,
               use_stamp=False, use_file_extension=True)
        change(scene.display, render_aa=aa)
        change(scene.display.shading, light='STUDIO', color_type=WORKBENCH_COLOR_TYPE,
               background_type='VIEWPORT', show_shadows=True, show_cavity=True)
        image = render.image_settings
        # Restore the format first, since it determines allowed depths and modes.
        for prop in ('compression', 'color_depth', 'color_mode', 'file_format'):
            cleanup.callback(setattr, image, prop, getattr(image, prop))
        image.file_format = 'PNG'
        image.color_depth = '8'
        image.color_mode = 'RGBA' if TRANSPARENT_PNG else 'RGB'
        image.compression = PNG_COMPRESSION
        for other in scene.objects:
            if other != camera:
                change(other, hide_render=other != obj)
        for prop in ('resolution_x', 'resolution_y', 'pixel_aspect_x', 'pixel_aspect_y', 'filepath'):
            cleanup.callback(setattr, render, prop, getattr(render, prop))
        for _, _, w, h, png, outward, vertical in views:
            camera.location = center + outward * (max(size) * 4)
            camera.rotation_euler = Matrix((vertical.cross(outward), vertical, outward)).transposed().to_euler()
            data.ortho_scale = w / mm
            render.resolution_x = max(4, round(w * RASTER_PX_PER_MM))
            render.resolution_y = max(4, round(h * RASTER_PX_PER_MM))
            aspect = (w / h) * (render.resolution_y / render.resolution_x)
            render.pixel_aspect_x, render.pixel_aspect_y = max(1, aspect), max(1, 1 / aspect)
            render.filepath = str(png)
            result = bpy.ops.render.render(write_still=True, layer=bpy.context.view_layer.name)
            if 'FINISHED' not in result or not png.is_file():
                raise RuntimeError(f"渲染已取消：{png}")
    path = output / f'{name}_THREE_VIEW.svg'
    write_atlas(path, obj.name, views)
    return path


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


class CC_OT_export_three_views(bpy.types.Operator):
    bl_idname = "cc.export_three_views"
    bl_label = "导出三视图"
    directory: bpy.props.StringProperty(name="输出目录", subtype='DIR_PATH')

    aa: bpy.props.EnumProperty(name="画质", items=[
        ('8', "快速", "日常检查"), ('32', "精细", "细线和轮廓")], default='8')
    folder_name: bpy.props.StringProperty(name="子目录名", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == 'MESH'

    body_visibility: bpy.props.IntProperty(
        name="左侧车身透显", subtype='PERCENTAGE', min=0, max=100, default=60,
        description="调整车衣下方的车身可见程度，彩色标记保留更高的不透明度")
    fit_check: bpy.props.BoolProperty(name="套车检查", default=True,
        description="绿近身，蓝悬空，紫折痕，橙红表示估算拉伸，橙线标出下摆。无平面参照时省略拉伸")
    open_folder: bpy.props.BoolProperty(name="导出后打开目录", default=True)

    def invoke(self, context, event):
        base = Path(bpy.path.abspath('//')) if bpy.data.filepath else Path.home()
        self.folder_name = safe_object_name(context.active_object.name)
        self.directory = str(base) + os.sep
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        self.layout.prop(self, "folder_name")
        if is_cover(context.active_object):
            self.layout.prop(self, "fit_check")
            if self.fit_check:
                self.layout.prop(self, "body_visibility", slider=True)
        self.layout.prop(self, "aa")
        self.layout.label(text="SVG 和 PNG 将一起写入这个子目录。")

        self.layout.prop(self, "open_folder")

    def execute(self, context):
        if not self.directory:
            self.report({'ERROR'}, "请选择输出目录")
            return {'CANCELLED'}
        folder = Path(bpy.path.abspath(self.directory)).resolve()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".views-", dir=folder) as tmp:
                svg = export_views(Path(tmp), self.folder_name, aa=self.aa, fit_check=self.fit_check,
                                   body_visibility=self.body_visibility)
                bundle = folder / svg.parent.name
                if bundle.exists():
                    for png in svg.parent.glob("*.png"):
                        png.replace(bundle / png.name)
                    svg.replace(bundle / svg.name)
                else:
                    svg.parent.rename(bundle)
        except (OSError, RuntimeError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"已导出 {bundle / svg.name}")
        if self.open_folder and not bpy.app.background:
            try:
                if 'FINISHED' not in open_output_folder(bundle):
                    self.report({'WARNING'}, "文件已导出，无法打开输出目录")
            except (OSError, RuntimeError) as exc:
                self.report({'WARNING'}, f"文件已导出，无法打开输出目录：{exc}")
        return {'FINISHED'}


def choose_export_folder():
    previous = getattr(bpy.types, "CC_OT_export_three_views", None)
    if previous is not None:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_export_three_views)
    return bpy.ops.cc.export_three_views('INVOKE_DEFAULT')


if __name__ == '__main__':
    if bpy.app.background:
        export_views()
    else:
        choose_export_folder()
