"""Build an independent display cache from the parking intake plan and measured envelopes."""

from pathlib import Path
import json, sys, bpy, numpy as np
from mathutils import Vector

base = Path(__file__).resolve().parent
root = base.parents[2]
plan = json.loads((base.parent / "plan.json").read_bytes())
src = base.parent / "signs.blend"
dest = src.with_name("garbage-lite.blend")
bpy.ops.wm.read_factory_settings(use_empty=True)
ctx = bpy.context
scene = ctx.scene
scene.name = "模型停车场  /  轻量版"
scene.unit_settings.system = "METRIC"
scene["cc_parking"] = 1
scene["parking_size_codes"] = json.dumps(plan["size_codes"], ensure_ascii=False)
scene["车模缺口"] = sum(max(0, 2 - sum(p["size"] == size for p in plan["cars"]))
                     for size in plan["size_codes"])
scene["入库层"] = 1
scene["车辆数"] = len(plan["cars"])
scene["cc_choices"] = ",".join(plan["examples"])
scene["cc_park_mode"] = "PARK"
scene["cc_compare_full"] = False


def add(parent, name, color=None):
    c = bpy.data.collections.new(name)
    parent.children.link(c)
    if color:
        c.color_tag = color
    return c


floor = add(
    scene.collection,
    "停车场  ·  单层  ·  " + str(len(plan["cars"])) + " 辆",
    "COLOR_05",
)
floor["cc_park_floor"] = True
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


def rgb(s):
    return tuple(
        ((int(s[i : i + 2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (0, 2, 4)
    ) + (1.0,)


groups = {}
for letter, code, label, en, parts in plan["rows"]:
    i = "ABCDEFGH".index(letter) if letter != "J" else 3
    items = [p for p in plan["cars"] if p["row"] == letter]
    row = add(
        floor,
        f"{letter}  {code}  ·  {label}  ({len(items)})",
        "COLOR_0" + str([4, 5, 1, 3, 6, 4, 5, 2][i]),
    )
    for size in parts.split():
        members = [p for p in items if p["size"] == size]
        if not members:
            continue
        c = add(row, size)
        c["车位"] = ", ".join(p["slot"] for p in members)
        c["车辆数"] = len(members)
        c["缺少车模"] = max(0, 2-len(members))
        c["尺码代码"] = plan["size_codes"].get(size, "待确认")
        groups[size] = c
    for p in items:
        name = p["name"]
        with np.load(base / "shells" / (p["id"] + ".npz")) as data:
            v = data["verts"]
            f = data["faces"]
            err = data["err"]
            assert str(data["sha"]) == p["sha"]
        h = p["dims"][2] / 1000
        if err[2] < -16:
            with np.load(base / "profiles" / (p["slot"] + ".npz")) as extra:
                cap = extra["verts"].copy()
                cap[:, 2] = np.minimum(cap[:, 2], h)
                v[:, 2] *= (h + err[2] / 1000) / h
                f = np.concatenate([f, extra["faces"] + len(v)])
                v = np.concatenate([v, cap])
        # Preserve the measured extents across the entire vehicle, including roof accessories.
        dims = np.array(p["dims"], np.float32)[[1, 0, 2]] / 1000
        v = (v - v.min(0)) * (dims / np.ptp(v, axis=0)) - dims * np.array(
            [0.5, 0.5, 0], np.float32
        )
        mesh = bpy.data.meshes.new("LITE " + p["slot"])
        mesh.vertices.add(len(v))
        mesh.vertices.foreach_set(
            "co", np.ascontiguousarray(v, dtype=np.float32).ravel()
        )
        mesh.loops.add(f.size)
        mesh.loops.foreach_set(
            "vertex_index", np.ascontiguousarray(f, dtype=np.int32).ravel()
        )
        mesh.polygons.add(len(f))
        mesh.polygons.foreach_set("loop_start", np.arange(0, f.size, 3, dtype=np.int32))
        mesh.polygons.foreach_set("use_smooth", np.ones(len(f), dtype=bool))
        mesh.update(calc_edges=True)
        obj = bpy.data.objects.new(name, mesh)
        groups[p["size"]].objects.link(obj)
        obj.location = (p["x"], p["y"], 0)
        obj.color = tuple(
            0.46 * a + 0.54 * b for a, b in zip(rgb(colors[i]), rgb("CEDAE7"))
        )
        obj["parking_id"] = p["id"]
        obj["parking_slot"] = p["slot"]
        obj["parking_size"] = p["size"]
        obj["parking_size_code"] = p["size_code"]
        obj["parking_type"] = label
        obj["parking_dimensions_mm"] = p["dims"]
        obj["parking_source"] = "//" + str(
            Path(p["file"]).relative_to("blender").as_posix()
        )
        obj["parking_sha"] = p["sha"]
        obj["parking_name"] = name
        obj["停车场分组依据"] = p["method"]
        obj["模型用途"] = "简化外形，只用于浏览与对比"
        obj["parking_profile"] = (base / "profiles" / (p["slot"] + ".json")).read_text()
        obj["parking_portrait"] = code
        obj["parking_review"] = p["review"]
        obj["parking_basis"] = p["method"]
        obj["parking_market"] = p["market"]
with bpy.data.libraries.load(str(src), link=False) as (source, target):
    target.collections = ["Z  场地与导视", "视角"]
    target.texts = ["01  车辆索引.tsv", "02  尺码缺口.tsv"]
    target.worlds = ["深灰背景"]
for text in target.texts:
    text.use_fake_user = True
floor.children.link(target.collections[0])
scene.collection.children.link(target.collections[1])
scene.camera = next(iter(target.collections[1].objects))
scene.world = target.worlds[0]
ctx.view_layer.update()
scene.camera.hide_set(True)
scene.render.engine = "BLENDER_WORKBENCH"
scene.view_settings.view_transform = "Standard"
scene.display.render_aa = "8"
scene.render.resolution_x = 2520
scene.render.resolution_y = round(1744 * 98 / scene.camera.data.ortho_scale)
scene.render.resolution_percentage = 100


def look(s):
    s.type = "SOLID"
    s.light = "STUDIO"
    s.studio_light = "paint.sl"
    s.color_type = "OBJECT"
    s.show_object_outline = False
    s.show_shadows = False
    s.show_cavity = False
    s.show_specular_highlight = True


look(scene.display.shading)
view = scene.camera.rotation_euler.to_quaternion()
center = scene.camera.location - view @ Vector((0, 0, 140))
for screen in bpy.data.screens:
    for area in screen.areas:
        sp = area.spaces.active
        if area.type == "OUTLINER" and hasattr(sp, "use_sort_alpha"):
            sp.use_sort_alpha = False
        if area.type != "VIEW_3D":
            continue
        sp.clip_start = 0.02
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
        sp.region_3d.view_distance = max(84.3, scene.camera.data.ortho_scale * 0.79)
ctx.view_layer.update()
ctx.view_layer.objects.active = None
for o in ctx.selected_objects:
    o.select_set(False)
note = bpy.data.texts.new("00  轻量停车场使用说明")
note.write("""所有车辆在同一平面，按车型分排、按车长递增。保留原尺码分组，简化了车身小结构与内饰。
正常启动本机 Blender，打开轻量版后，按 N 打开“停车对比”。
可在视口 Shift 多选 2 至 4 辆后点“对比所选”，也可以从侧栏按名称、尺码、车位搜索并添加。
第一辆作为基准车。侧视、正视与俯视可切换并排或轮廓叠加。尺寸来自原网格，单位为毫米。
原车轮廓由原始网格以约 4 mm 采样投影生成。宽高可能包含后视镜、天线或其他附件。
只在需要细节时加载所选原车。点击“返回停车场”清理对比副本。保留 vehicle-library 的相对位置。
轻量模型只用于浏览和尺寸比较，做碰撞、套车或制作版型时请使用单车原件。
""")
assert len(groups) == len({p["size"] for p in plan["cars"]}) and len(
    [o for o in scene.objects if o.get("parking_id")]
) == len(plan["cars"])
print("Libraries", list(bpy.data.libraries))
assert all(not item.library for item in scene.objects)
bpy.data.orphans_purge(do_recursive=True)
print("LIBS POST", list(bpy.data.libraries))
assert not dest.exists() or "--refresh" in sys.argv
ctx.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(dest), compress=True)
print("SAVED", dest, dest.stat().st_size)
scene.render.filepath = str(base / "lite.png")
bpy.ops.render.render(write_still=True)
