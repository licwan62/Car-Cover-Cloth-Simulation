"""Build a Blender library-override parking scene from the audited intake plan.
Run in Blender background with -- preview, -- build or -- verify.
"""

from pathlib import Path
import json, math, collections, os, csv
import bpy
import numpy as np
from mathutils import Vector, Euler

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]


plan = json.loads((OUT / "plan.json").read_bytes())
rows = plan["rows"]
cars = plan["cars"]
codes = plan["size_codes"]

sizes = collections.Counter(p["size"] for p in cars)
groups = {r[0]: [p for p in cars if p["row"] == r[0]] for r in rows}
tilt = math.radians(25)
view = Euler((tilt, 0, 0), "XYZ").to_quaternion()
pitch = 3.5
left = -12.5
panel_x = max(36.4, max(p["x"] for p in cars if p["row"] in ("D", "E")) + 7)
right = max(max(p["x"] for p in cars) + 2.95, panel_x + 49)
bottom = min(p["y"] - p["dims"][0] / 2000 for p in cars) - 2.35
top = max(p["y"] for p in cars) + 9.1
center = Vector(((left + right) / 2, (top + bottom) / 2, 0.35))
span = right - left + 2.1
width = 3300
height = round(width * (top - bottom + 2.5) * math.cos(tilt) / span / 2) * 2
colors = [
    "46D5C0",
    "79B8FF",
    "FF9870",
    "E3BC79",
    "B9AAF8",
    "87D49E",
    "5BC4E9",
    "FFBF58",
]
palette = dict(zip("ABCDEFGHJ", [*colors, "E3BC79"]))


def rgb(s):
    return tuple(
        ((int(s[i : i + 2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (0, 2, 4)
    ) + (1.0,)


def coll(parent, name, tag=None, locked=False):
    c = bpy.data.collections.new(name)
    parent.children.link(c)
    if tag:
        c.color_tag = tag
    c.hide_select = locked
    return c


def obj(c, name, data, x=0, y=0, z=0, color="FFFFFF"):
    o = bpy.data.objects.new(name, data)
    o.location = (x, y, z)
    o.color = rgb(color)
    c.objects.link(o)
    return o


bpy.ops.wm.read_factory_settings(use_empty=True)
ctx = bpy.context
sc = ctx.scene
sc.name = "车辆停车场  /  01"
sc.unit_settings.system = "METRIC"
sc.unit_settings.scale_length = 1
sc.unit_settings.length_unit = "METERS"
level = coll(sc.collection, "停车场")
decor = coll(level, "Z  场地与导视", "COLOR_08", True)
ground = coll(decor, "地坪与车位线", locked=True)
details = coll(decor, "车位号、车型与尺码", locked=True)
signs = coll(decor, "分区与图例", locked=True)
cams = coll(sc.collection, "视角", locked=True)
camera = obj(cams, "全场 · 正交", bpy.data.cameras.new("总览"))
sc.camera = camera
camera.data.type = "ORTHO"
camera.data.ortho_scale = span
camera.data.clip_end = 500
camera.rotation_euler = view.to_euler()
camera.location = center + view @ Vector((0, 0, 140))
camera.hide_set(True)


def look(sh):
    sh.type = "SOLID"
    sh.light = "STUDIO"
    sh.studio_light = "paint.sl"
    sh.color_type = "OBJECT"
    sh.show_object_outline = False
    sh.show_specular_highlight = True
    sh.show_shadows = False
    sh.show_cavity = True
    sh.cavity_type = "SCREEN"
    sh.curvature_ridge_factor = 1.1
    sh.curvature_valley_factor = 1.4


sc.render.engine = "BLENDER_WORKBENCH"
sc.world = bpy.data.worlds.new("深灰背景")
sc.world.color = rgb("121B27")[:3]
sc.view_settings.view_transform = "Standard"
sc.render.resolution_x = width
sc.render.resolution_y = height
sc.render.resolution_percentage = 100
sc.render.image_settings.file_format = "PNG"
sc.render.image_settings.color_mode = "RGB"
sc.display.render_aa = "8"
look(sc.display.shading)
for screen in bpy.data.screens:
    for area in screen.areas:
        sp = area.spaces.active
        if area.type == "OUTLINER":
            if hasattr(sp, "use_sort_alpha"):
                sp.use_sort_alpha = False
        if area.type != "VIEW_3D":
            continue
        sp.clip_start = 0.03
        sp.clip_end = 1000
        sp.lens = 50
        look(sp.shading)
        sp.shading.background_type = "WORLD"
        sp.overlay.show_floor = False
        sp.overlay.show_ortho_grid = False
        sp.overlay.show_axis_x = sp.overlay.show_axis_y = False
        sp.overlay.show_cursor = False
        sp.overlay.show_relationship_lines = False
        sp.overlay.show_extras = False
        sp.overlay.show_object_origins = False
        sp.region_3d.view_perspective = "ORTHO"
        sp.region_3d.view_location = center
        sp.region_3d.view_rotation = view
        sp.region_3d.view_distance = span * 0.83
# Bake sign text into flat, joined mesh groups. No fonts are required on the target machine.
fontdir = Path(os.environ["WINDIR"]) / "Fonts"
fonts = {
    k: bpy.data.fonts.load(str(fontdir / p))
    for k, p in dict(
        zh="msyhbd.ttc", body="msyh.ttc", bold="arialbd.ttf", num="ARIALNB.TTF"
    ).items()
}
layers = collections.defaultdict(lambda: ([], []))


def poly(c, color, points, z):
    vv, ff = layers[c.name, color]
    j = len(vv)
    vv.extend((x, y, z) for x, y in points)
    ff.append(tuple(range(j, j + len(points))))


def rect(c, color, x, y, w, h, z):
    a, b = w / 2, h / 2
    poly(c, color, [(x - a, y - b), (x + a, y - b), (x + a, y + b), (x - a, y + b)], z)


def disk(c, color, x, y, r, z):
    poly(
        c,
        color,
        [
            (x + r * math.cos(t * math.pi / 12), y + r * math.sin(t * math.pi / 12))
            for t in range(24)
        ],
        z,
    )


labels = []


def label(c, color, s, x, y, h, w, font="bold", align="CENTER", z=-0.009):
    f = bpy.data.curves.new("Temp", "FONT")
    f.font = fonts[font]
    f.body = s
    f.align_x = "LEFT"
    f.size = 1
    f.resolution_u = 2
    f.fill_mode = "BOTH"
    o = obj(signs, "Temp", f)
    labels.append((o, c, color, x, y, z, h, w, align))


def bake():
    ctx.view_layer.update()
    dg = ctx.evaluated_depsgraph_get()
    for o, c, color, x, y, z, h, w, align in labels:
        e = o.evaluated_get(dg)
        m = e.to_mesh()
        assert m.vertices and m.polygons, o.data.body
        box = np.array(e.bound_box)
        a, b = box.min(axis=0), box.max(axis=0)
        scale = min(h / (b[1] - a[1]), w / (b[0] - a[0]))
        dx = (
            x
            - {"LEFT": a[0], "RIGHT": b[0], "CENTER": (a[0] + b[0]) / 2}[align] * scale
        )
        dy = y - (a[1] + b[1]) * 0.5 * scale
        vv, ff = layers[c.name, color]
        j = len(vv)
        v = np.empty((len(m.vertices), 3), np.float32)
        m.vertices.foreach_get("co", v.ravel())
        v *= scale
        v += [dx, dy, z]
        vv.extend(v.tolist())
        tri = np.empty((len(m.loop_triangles), 3), np.int32)
        m.loop_triangles.foreach_get("vertices", tri.ravel())
        ff.extend((tri + j).tolist())
        e.to_mesh_clear()
    bpy.data.batch_remove(
        ids=[o for o, *_ in labels]
        + [o.data for o, *_ in labels]
        + list(fonts.values())
    )
    for k, ((cname, color), (v, f)) in enumerate(layers.items()):
        name = f"{cname} {k + 1:02}"
        m = bpy.data.meshes.new(name)
        m.from_pydata(v, [], f)
        m.update()
        o = obj(bpy.data.collections[cname], name, m, color=color)
        o.hide_select = True
    labels.clear()
    layers.clear()


base = "1F2C39"
panel = "2B3B4A"
line = "627E90"
white = "F3F8FC"
muted = "A9BDCC"
sand = "FFD071"
mark = {"单车清单": "60E3BB", "车型候选": "A6B6C7", "按模型车长暂分": "FFB643"}
rect(ground, base, center.x, center.y, right - left, top - bottom, -0.09)
header = top - 2.55
rect(ground, "152433", center.x, header, right - left, 5.1, -0.075)
rect(signs, "68E8C0", left + 1.2, header, 0.18, 2.45, -0.035)
label(signs, white, "模型停车场", left + 2.05, header + 0.37, 1.5, 10, "zh", "LEFT")
label(
    signs, muted, "VEHICLE LIBRARY", left + 2.1, header - 1.05, 0.39, 8, "bold", "LEFT"
)
label(signs, "6DE4C0", "01", left + 13.05, header, 2.3, 3.25, "bold")
label(signs, white, "第一层" if plan.get("date") else "单层", left + 15.65, header + 0.52, 0.83, 4, "zh", "LEFT")
label(
    signs, muted, plan.get("date", "SINGLE LEVEL"), left + 15.65, header - 0.78, 0.52, 5, "bold", "LEFT"
)
for j, (number, unit) in enumerate(
    [(len(cars), "辆车"), (len(sizes), "个尺码"), (len(rows), "排")]
):
    x = left + 26 + j * 7.2
    label(signs, white, str(number), x, header + 0.4, 1.52, 5.4, "bold", "LEFT")
    label(signs, muted, unit, x, header - 1.13, 0.60, 4.5, "zh", "LEFT")
for j, (title, color) in enumerate(mark.items()):
    x = right - 33 + j * 9.2
    disk(signs, color, x, header, 0.34, -0.025)
    label(signs, white, title, x + 0.86, header, 0.77, 7.25, "zh", "LEFT")
x = left + 48
label(signs, white, "模型车长递增", x, header + 0.55, 0.79, 8.6, "zh", "LEFT")
rect(signs, muted, x + 4.75, header - 0.83, 9.5, 0.1, -0.04)
poly(
    signs,
    muted,
    [(x + 9.5, header - 1.21), (x + 10.7, header - 0.83), (x + 9.5, header - 0.45)],
    -0.03,
)
for i, (letter, code, cn, en, parts) in enumerate(rows):
    ps = groups[letter]
    last = ps[-1]["x"] + 1.72
    y = ps[0]["y"]
    color = palette[letter]
    # Keep a clear strip in front of each row, even on the longest pickup.
    low = y - (3.57 if letter == "H" else max(2.66, ps[-1]["dims"][0] / 2000 + 0.17))
    high = y + 3.52
    mid = (high + low) / 2
    rect(ground, panel, (last - 1.72) * 0.5, mid, last + 1.72, high - low, -0.069)
    rect(signs, "192736", -7.05, y, 9.48, 6.6, -0.06)
    rect(signs, color, -11.7, y, 0.18, 6.6, -0.044)
    label(signs, color, letter, -9.69, y + 0.86, 2.2, 2.29)
    label(signs, white, cn, -8.06, y + 0.99, 0.96, 5.2, "zh", "LEFT")
    label(signs, muted, en, -8.02, y - 0.36, 0.37, 5.05, "bold", "LEFT")
    label(signs, color, code, -10.85, y - 2.0, 0.84, 4.75, "bold", "LEFT")
    label(signs, white, str(len(ps)) + " 辆", -3.0, y - 2.0, 0.62, 2.55, "zh", "RIGHT")
    for j in range(len(ps) + 1):
        x = j * pitch - 1.75
        rect(ground, line, x, mid, 0.048, high - low, -0.051)
        rect(ground, line, x, high, 0.27, 0.085, -0.047)
    for j, p in enumerate(ps):
        x = p["x"]
        rect(ground, color, x, low, 2.98, 0.07, -0.045)
        rect(ground, "182634", x, low - 0.775, 3.36, 1.36, -0.057)
        label(
            details, muted, p["slot"], x - 1.48, low - 0.39, 0.25, 0.65, "num", "LEFT"
        )
        label(details, color, codes.get(p["size"], "?"), x - 0.42, low - 0.39, 0.34, 0.59)
        label(details, white, p["size"], x + 0.55, low - 0.39, 0.34, 1.22, "num")
        disk(details, mark[p["method"]], x + 1.34, low - 0.39, 0.12, -0.021)
        label(details, "D5E5EF", p["name"], x, low - 0.896, 0.20, 3.10, "body")
        label(
            details, muted, str(p["dims"][0]) + " mm", x, low - 1.247, 0.175, 2, "bold"
        )
    if last < right - 5:
        label(
            signs,
            line,
            f"{ps[0]['dims'][0] / 1000:.2f} – {ps[-1]['dims'][0] / 1000:.2f} m",
            last + 0.65,
            y - 0.55,
            0.38,
            3.6,
            "num",
            "LEFT",
        )
        rect(signs, line, last + 2.02, y + 0.45, 2.9, 0.08, -0.043)
        poly(
            signs,
            line,
            [(last + 3.43, y + 0.17), (last + 4.2, y + 0.45), (last + 3.43, y + 0.73)],
            -0.03,
        )
# The two short rows leave enough room for an eight-line, in-scene size directory.

panel_right = right - 2
panel_width = panel_right - panel_x
panel_mid = (panel_x + panel_right) * 0.5
rect(signs, "172636", panel_mid, 30.1, panel_width, 16.95, -0.066)
label(signs, white, "尺码索引", panel_x + 1, 37.24, 0.95, 6, "zh", "LEFT")
label(signs, muted, "CODE  /  SIZE  /  COUNT", panel_x + 7.1, 37.19, 0.46, 8, "bold", "LEFT")
label(signs, sand, "不足 2 辆", panel_right - 1, 37.2, 0.57, 5, "zh", "RIGHT")
label(signs, sand if sizes["JP-S"] < 2 else white, f"J0   JP-S   ×{sizes['JP-S']}", panel_x + 17, 37.2, 0.55, 6, "num", "LEFT")
label(signs, muted, "?  代码待确认", panel_right - 8, 37.2, 0.47, 6, "zh", "RIGHT")
rect(signs, line, panel_mid, 36.05, panel_width - 1.95, 0.045, -0.05)
for n, (letter, code, cn, en, parts) in enumerate(r for r in rows if r[0] != "J"):
    y = 35 - n * 1.744
    color = palette[letter]
    if n % 2 == 0:
        rect(signs, "203140", panel_mid, y, panel_width - 1, 1.54, -0.054)
    label(signs, color, letter, panel_x + 1.6, y, 0.83, 1.2)
    label(signs, color, code, panel_x + 3.1, y, 0.61, 3.85, "bold", "LEFT")
    for j, key in enumerate(parts.split()):
        step = (panel_width - 7.5) / 6
        x = panel_x + 6.9 + j * step
        label(signs, color, codes.get(key, "?"), x, y, 0.58, 1.0, "bold", "LEFT")
        label(signs, white, key, x + 1.23, y, 0.55, step - 2.92, "num", "LEFT")
        label(signs, sand if sizes[key] < 2 else muted, "×" + str(sizes[key]),
              x + step - 0.62, y, 0.49, 1.0, "num", "RIGHT")
bake()
print("BAKED", len(sc.objects), "sign objects", flush=True)
# Original object names remain available to Blender's Outliner search.
index = bpy.data.texts.new("01  车辆索引.tsv")
index.use_fake_user = True
with (OUT / "garbage-车位表.csv").open(encoding="utf-8-sig", newline="") as stream:
    for record in csv.reader(stream):
        index.write("\t".join(x.replace("\n", " ") for x in record) + "\n")

summary = bpy.data.texts.new("02  尺码缺口.tsv")
summary.use_fake_user = True
summary.write("尺码代码\t新通用尺码\t车模数\t缺少\n")
for key, value in codes.items():
    summary.write(f"{value}\t{key}\t{sizes[key]}\t{max(0, 2-sizes[key])}\n")
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "signs.blend"), compress=True)
