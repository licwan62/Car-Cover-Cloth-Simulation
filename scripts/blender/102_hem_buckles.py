"""Draw three rounded buckle outlines along each settled side panel."""

import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import bpy


CONFIG_PROPERTY = "cc_buckles_config"
BUCKLES = (
    ("front", "前卡扣", dict(mode="FRONT", percent=12.0, distance_mm=750.0)),
    ("middle", "中卡扣", dict(mode="PERCENT", percent=54.0, distance_mm=0.0)),
    ("rear", "后卡扣", dict(mode="REAR", percent=87.0, distance_mm=750.0)),
)
POSITION_MODES = (
    ("PERCENT", "距车头百分比", "按当前侧片的前后跨度定位"),
    ("FRONT", "距车头", "从侧片车头端量到卡扣中心"),
    ("REAR", "距车尾", "从侧片车尾端量到卡扣中心"),
)
COLOR = (1.0, 0.015, 0.035, 1.0)

# Use the same evaluated panel, vehicle frame and local hem as reflective strips.
source = Path(__file__).with_name("101_reflective_strips.py")
if source.is_file():
    marks = SimpleNamespace(**runpy.run_path(str(source)))
else:
    # Blender text blocks can have a synthetic path inside the .blend file.
    from project_config import load_blender_script
    marks = load_blender_script(source.name)


def initial_config(cloth):
    config = marks._stored_config(cloth)
    defaults = marks._stored_config(cloth, marks.MARKS_CONFIG_PROPERTY)
    axis = config.get("front_axis", defaults.get("front_axis", "-Y"))
    settings = {"front_axis": axis}
    for key, _, position in BUCKLES:
        settings[key] = dict(position, offset_mm=0.0, width_mm=150.0, height_mm=125.0)
    saved = marks.mark_last_config(CONFIG_PROPERTY, marks._stored_config(cloth, CONFIG_PROPERTY))
    settings["front_axis"] = saved.get("front_axis", axis)
    for key, _, _ in BUCKLES:
        settings[key].update(saved.get(key, {}))
    return settings


def placements(panel, world, along, direction, config, name):
    low, high = panel["bounds"]
    length = high[along] - low[along]
    front = low[along] if direction == 1 else high[along]
    previous_end = 0.0
    for key, label, _ in BUCKLES:
        item = config[key]
        half = item["width_mm"] / 2000
        rise = item["height_mm"] / (1000 * (1 - marks.BUCKLE_BOTTOM))
        distance = item["distance_mm"] / 1000
        if item["mode"] == "PERCENT":
            distance = length * item["percent"] / 100
        elif item["mode"] == "REAR":
            distance = length - distance
        if half <= 0 or rise <= 0 or distance < half or distance + half > length:
            raise ValueError(f"{name} {label}超出侧片，请检查位置和尺寸。")
        if distance - half < previous_end - 1e-7:
            raise ValueError(f"{name} {label}与前一处重叠或顺序有误。")
        previous_end = distance + half
        center = front + direction * distance
        hem, _ = marks._hem_height(panel, world, along, center, half)
        bottom = hem + item["offset_mm"] / 1000
        if bottom + item["height_mm"] / 1000 > high.z + 1e-6:
            raise ValueError(f"{name} {label}超出侧片顶部，请减小高度或下摆距离。")
        yield center, bottom - marks.BUCKLE_BOTTOM * rise, half, rise


def apply_buckles(cloth, config=None):
    config = config or initial_config(cloth)
    axis, along = marks._front_axis(config)
    direction = 1 if axis.startswith("-") else -1
    world = marks.mark_evaluated_vertices(cloth)
    mesh = cloth.data
    values = [marks.MARK_OUTSIDE] * (2 * len(mesh.loops))
    for name in marks.SIDE_PANELS:
        panel = marks._side_panel(cloth, world, name)
        centers = list(placements(panel, world, along, direction, config, name))

        # Keep one coordinate system per face so interpolation never draws
        # extra outlines between two buckles.
        hits = set()
        for index in panel["polygons"]:
            face = mesh.polygons[index]
            points = [world[i] for i in face.vertices]
            start = min(p[along] for p in points)
            end = max(p[along] for p in points)
            for number, (center, z, half, rise) in enumerate(centers):
                if end < center - half or start > center + half:
                    continue
                if min(p.z for p in points) > z + rise:
                    continue
                if max(p.z for p in points) < z + marks.BUCKLE_BOTTOM * rise:
                    continue
                for loop, point in zip(face.loop_indices, points):
                    values[2 * loop] = (point[along] - center) / half
                    values[2 * loop + 1] = (point.z - z) / rise
                hits.add(number)
                break
        if len(hits) != len(centers):
            raise RuntimeError(f"{name} 无法定位全部下摆卡扣，请在落罩完成后运行。")

    marks.mark_write(cloth, "buckle", values, COLOR, marks.MARK_SHAPE_BUCKLE)
    marks.mark_rebuild(cloth)
    cloth[CONFIG_PROPERTY] = json.dumps(config)


def targets(context):
    if context.mode != "OBJECT":
        raise RuntimeError("请切换到物体模式并选中车衣。")
    return marks.target_cloths(context, tool="下摆卡扣")


class CC_OT_hem_buckles(bpy.types.Operator):
    """分别设置左右侧片上的前、中、后三处下摆卡扣"""

    bl_idname = "cc.hem_buckles"
    bl_label = "下摆卡扣标记"
    bl_options = {"REGISTER", "UNDO"}

    front_axis: bpy.props.EnumProperty(name="车头方向", items=marks.ENUM_ITEMS["front_axis"])

    def invoke(self, context, event):
        try:
            cloths = targets(context)
        except RuntimeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        config = initial_config(cloths[0])
        self.front_axis = config["front_axis"]
        for key, _, _ in BUCKLES:
            for field in FIELDS:
                setattr(self, key + "_" + field, config[key][field])
        return context.window_manager.invoke_props_dialog(self, width=500)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "front_axis")
        layout.label(text="左右侧片同步绘制。水平距离量到标记中心，垂直距离量到标记底边。")
        for key, label, _ in BUCKLES:
            prefix = key + "_"
            box = layout.box()
            box.label(text=label)
            row = box.row(align=True)
            row.prop(self, prefix + "mode", text="")
            percent = getattr(self, prefix + "mode") == "PERCENT"
            row.prop(self, prefix + ("percent" if percent else "distance_mm"))
            box.prop(self, prefix + "offset_mm")
            row = box.row(align=True)
            row.prop(self, prefix + "width_mm")
            row.prop(self, prefix + "height_mm")

    def execute(self, context):
        try:
            cloths = targets(context)
        except RuntimeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        config = {"front_axis": self.front_axis}
        for key, _, _ in BUCKLES:
            config[key] = {field: getattr(self, key + "_" + field) for field in FIELDS}
        done = 0
        for cloth in cloths:
            try:
                apply_buckles(cloth, config)
                done += 1
            except (RuntimeError, ValueError) as error:
                self.report({"WARNING"}, f"{cloth.name}：{error}")
        if not done:
            return {"CANCELLED"}
        marks.mark_remember_config(self, CONFIG_PROPERTY, config)
        marks.mark_show_solid_texture(context)
        self.report({"INFO"}, f"已更新 {done} 件车衣的下摆卡扣")
        return {"FINISHED"}


FIELDS = ("mode", "percent", "distance_mm", "offset_mm", "width_mm", "height_mm")
for key, _, position in BUCKLES:
    props = bpy.props
    fields = {
        "mode": props.EnumProperty(name="定位方式", items=POSITION_MODES, default=position["mode"]),
        "percent": props.FloatProperty(name="位置 (%)", default=position["percent"], min=0, max=100),
        "distance_mm": props.FloatProperty(name="距离 (mm)", default=position["distance_mm"], min=0),
        "offset_mm": props.FloatProperty(name="底边距下摆 (mm)", min=0),
        "width_mm": props.FloatProperty(name="宽 (mm)", min=1, default=150),
        "height_mm": props.FloatProperty(name="高 (mm)", min=1, default=125),
    }
    for field, prop in fields.items():
        CC_OT_hem_buckles.__annotations__[key + "_" + field] = prop


def launch_buckle_dialog():
    previous = getattr(bpy.types, CC_OT_hem_buckles.__name__, None)
    if previous is not None:
        bpy.utils.unregister_class(previous)
    bpy.utils.register_class(CC_OT_hem_buckles)
    if bpy.app.background:
        for cloth in targets(bpy.context):
            apply_buckles(cloth)
        return
    return bpy.ops.cc.hem_buckles("INVOKE_DEFAULT")


if __name__ == "__main__":
    launch_buckle_dialog()
