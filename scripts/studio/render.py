"""Blender background script: studio lighting and fabric on an existing baked scene."""

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from surface import binding, plain_seam, reflectors, surface


def material(name, color, rough=0.5, spec=0.25, metal=0, sheen=0, grain=0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.diffuse_color = (*color, 1.0)
    tree = mat.node_tree
    p = tree.nodes.get("Principled BSDF")
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = rough
    p.inputs["Specular IOR Level"].default_value = spec
    p.inputs["Metallic"].default_value = metal
    p.inputs["Sheen Weight"].default_value = sheen
    p.inputs["Sheen Roughness"].default_value = 0.6
    if grain:
        uv = tree.nodes.new("ShaderNodeTexCoord")
        uv.location = (-820, 120)
        noise = tree.nodes.new("ShaderNodeTexNoise")
        noise.location = (-550, 120)
        noise.inputs["Scale"].default_value = grain
        noise.inputs["Detail"].default_value = 2
        bump = tree.nodes.new("ShaderNodeBump")
        bump.location = (-250, 50)
        bump.inputs["Strength"].default_value = 0.24
        bump.inputs["Distance"].default_value = 0.00031
        tree.links.new(uv.outputs["Object"], noise.inputs["Vector"])
        tree.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        tree.links.new(bump.outputs[0], p.inputs["Normal"])
    return mat


def textile_finish(mat, tint, roughness, spread, scale):
    """Diffuse fibre variation independent of the narrow specular lobe."""
    tree = mat.node_tree
    shader = tree.nodes.get("Principled BSDF")
    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.label = "Yarn · mottling"
    noise.location = (-865, 550)
    noise.inputs["Scale"].default_value = scale
    noise.inputs["Detail"].default_value = 1.75
    noise.inputs["Roughness"].default_value = 0.62
    tree.links.new(
        tree.nodes.get("Texture Coordinate").outputs["Object"], noise.inputs["Vector"]
    )
    # Larger, slightly directional regions between yarns should survive filtering
    # of the sub-pixel basket weave at the product camera distance.
    if "Oxford" in mat.name:
        stretch = tree.nodes.new("ShaderNodeVectorMath")
        stretch.operation = "MULTIPLY"
        stretch.location = (-1110, 560)
        stretch.inputs[1].default_value = (0.74, 0.74, 1.45)
        tree.links.new(
            tree.nodes.get("Texture Coordinate").outputs["Object"], stretch.inputs[0]
        )
        tree.links.new(stretch.outputs[0], noise.inputs["Vector"])
    ramp = tree.nodes.new("ShaderNodeValToRGB")
    ramp.label = "Dyed fibres"
    ramp.location = (-560, 580)
    for pt, stop, factor in zip(
        ramp.color_ramp.elements, (0.23, 0.77), (1 - spread, 1 + spread)
    ):
        pt.position = stop
        pt.color = tuple(v * factor for v in tint) + (1.0,)
    tree.links.new(noise.outputs["Fac"], ramp.inputs[0])
    tree.links.new(ramp.outputs[0], shader.inputs["Base Color"])
    variation = tree.nodes.new("ShaderNodeMapRange")
    variation.location = (-260, 500)
    variation.inputs["To Min"].default_value = roughness - 0.09
    variation.inputs["To Max"].default_value = roughness + 0.09
    tree.links.new(noise.outputs["Fac"], variation.inputs[0])
    tree.links.new(variation.outputs[0], shader.inputs["Roughness"])
    mat.diffuse_color = (*tint, 1.0)


def oxford(mat, silver=False):
    """A packed, tileable two-by-two basket weave relief for macro shots."""
    side = 256
    y, x = np.indices((side, side), dtype=float) * 16 / side
    # 2 warp strands rise over 2 weft strands, then exchange places.
    st = np.cos(math.pi * (x - 0.5)) * np.cos(math.pi * (y - 0.5))
    warp = 0.5 + 0.5 * np.tanh(st * 6)
    relief = (
        warp * abs(np.sin(math.pi * 2 * x)) ** 0.65
        + (1 - warp) * abs(np.sin(math.pi * 2 * y)) ** 0.65
    )
    relief = (
        0.13 + 0.54 * relief + 0.24 * abs(st) + 0.035 * np.cos(32 * math.pi * (x + y))
    )
    pic = bpy.data.images.new(
        "Oxford | 2x2 thread relief", width=side, height=side, alpha=False
    )
    pic.colorspace_settings.name = "Non-Color"
    pic.pixels.foreach_set(
        np.stack([relief, relief, relief, np.ones_like(x)], axis=-1).astype("f").ravel()
    )
    pic.update()
    pic.pack()
    tree = mat.node_tree
    uv = tree.nodes.get("Texture Coordinate")
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.location = (-590, -280)
    tex.image = pic
    tex.projection = "BOX"
    tex.projection_blend = 0.32
    scale = tree.nodes.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    scale.inputs["Scale"].default_value = 1 / 0.016
    scale.location = (-830, -230)
    stitch = tree.nodes.new("ShaderNodeBump")
    stitch.location = (-210, -270)
    stitch.inputs["Distance"].default_value = 0.000095
    stitch.inputs["Strength"].default_value = 0.38
    tree.links.new(uv.outputs["Object"], scale.inputs[0])
    tree.links.new(scale.outputs["Vector"], tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"], stitch.inputs["Height"])
    tree.links.new(stitch.outputs[0], tree.nodes.get("Bump").inputs["Normal"])
    if silver:
        # Fine, alternating yarn highlights that average out at a distance.
        scale.inputs["Scale"].default_value = 1 / 0.018
        stitch.inputs["Strength"].default_value = 0.62
        stitch.inputs["Distance"].default_value = 0.00015
        shader = tree.nodes.get("Principled BSDF")
        albedo = shader.inputs["Base Color"].links[0].from_socket
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.label = "Silver yarn / interstices"
        mix.blend_type = "MULTIPLY"
        mix.inputs[0].default_value = 1
        mix.location = (-260, 720)
        weave = tree.nodes.new("ShaderNodeMapRange")
        weave.location = (-530, 800)
        weave.inputs["To Min"].default_value = 0.28
        weave.inputs["To Max"].default_value = 1.49
        tree.links.new(tex.outputs["Color"], weave.inputs[0])
        tree.links.new(albedo, mix.inputs[1])
        tree.links.new(weave.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], shader.inputs["Base Color"])


def area(name, pos, target, watts, shape, color=(1, 1, 1)):
    lamp = bpy.data.lights.new(name, "AREA")
    lamp.energy = watts * 0.38
    lamp.shape = "RECTANGLE"
    lamp.size, lamp.size_y = shape
    lamp.color = color
    o = bpy.data.objects.new(name, lamp)
    bpy.context.collection.objects.link(o)
    o.location = pos
    o.rotation_euler = (Vector(target) - o.location).to_track_quat("-Z", "Y").to_euler()


def setup(scene, args, mixed=False):
    scene.render.engine = "CYCLES"
    if args.device != "CPU":
        devices = bpy.context.preferences.addons["cycles"].preferences
        devices.compute_device_type = args.device
        devices.refresh_devices()
        for d in devices.devices:
            d.use = d.type == args.device
        if any(d.use for d in devices.devices):
            scene.cycles.device = "GPU"
    scene.cycles.samples = args.samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.sample_clamp_indirect = 2
    scene.render.resolution_x = args.width
    scene.render.resolution_y = round(args.width * 0.55)
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    world = bpy.data.worlds.new("Soft daylight")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.46, 0.46, 0.48, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.24
    scene.world = world
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -0.001))
    stage = bpy.context.object
    stage.name = "Studio | matte white sweep"
    stage.data.materials.append(
        material("Seamless white", (0.16, 0.16, 0.16), 0.78, 0.12)
    )
    stage.is_shadow_catcher = True
    scene.render.film_transparent = True
    group = bpy.data.node_groups.new("Studio | white seamless", "CompositorNodeTree")
    scene.compositing_node_group = group
    group.interface.new_socket(
        name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
    )
    out = group.nodes.new("NodeGroupOutput")
    out.location = (240, 0)
    layer = group.nodes.new("CompositorNodeRLayers")
    layer.location = (-310, -90)
    over = group.nodes.new("CompositorNodeAlphaOver")

    bg, fg = [i for i in over.inputs if i.type == "RGBA"]
    bg.default_value = (1, 1, 1, 1) if args.white else (0.177, 0.18, 0.185, 1)
    if mixed and not args.white:
        bg.default_value = (0.28, 0.296, 0.324, 1)
    group.links.new(layer.outputs[0], fg)
    group.links.new(over.outputs[0], out.inputs[0])
    area("Key strip", (2, -2, 6), (0, 0, 0.9), 466 if mixed else 360, (6.5, 4.1))
    area(
        "Fill card",
        (5, 1, 2.5),
        (0, 0, 0.9),
        245 if mixed else 325,
        (4.6, 3),
        (0.93, 0.96, 1),
    )
    area("Back strip", (-3, 2.5, 4), (0, 0.6, 1), 123, (5, 2.4), (0.88, 0.94, 1))
    area(
        "Grazing strip",
        (1.5, 4.8, 2.05),
        (0.8, 0, 0.56),
        90,
        (0.72, 3.15),
        (0.90, 0.94, 1),
    )
    area(
        "Wheel fill", (3, -0.5, 0.31), (0.8, 0, 0.25), 34 if mixed else 61, (3.8, 0.24)
    )
    if mixed:
        area("Softbox | rear rim", (-3, 1.6, 5), (0, 0, 1), 104, (5, 2.2))
        area(
            "Softbox | grazing fabric",
            (3.1, 5.5, 1.3),
            (0.85, 0, 0.54),
            130,
            (1.55, 3.6),
        )
    else:
        area("Side streak", (4, 4.8, 1.5), (0.75, -0.5, 0.58), 70, (0.46, 2.4))
        area("Nose streak", (-4.3, -4.3, 1.4), (0, -2, 0.45), 120, (0.55, 3.8))
    area("Front card", (-1, -5, 2.5), (0, -1, 0.55), 265, (3.2, 2.5))


def camera(scene, pts, angle, elevation, scale=1):
    data = bpy.data.cameras.new("85 mm | Product")
    data.lens = 85
    cam = bpy.data.objects.new("Hero", data)
    bpy.context.collection.objects.link(cam)
    scene.camera = cam
    a = math.radians(angle)
    d = Vector(
        (math.cos(a), -math.sin(a), math.tan(math.radians(elevation)))
    ).normalized()
    cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    mat = cam.rotation_euler.to_matrix()
    v = np.vstack([pts, pts * np.array([1, 1, 0])]) @ np.asarray(mat)
    r = scene.render
    ratio = r.resolution_x / r.resolution_y
    distance = 18.0
    shift = np.zeros(2)
    for i in range(9):
        xy = (v[:, :2] - shift) / (distance - v[:, 2:])
        shift += distance * (xy.max(0) + xy.min(0)) * 0.5
        distance *= (
            max(np.ptp(xy[:, 0]), np.ptp(xy[:, 1]) * ratio)
            * data.lens
            / (data.sensor_width * 0.89)
            * scale
        )
    cam.location = mat @ Vector((*shift, distance))
    return cam


def main(args):
    scene = bpy.context.scene
    (cloth,) = [
        o
        for o in scene.objects
        if any(m.type == "CLOTH" and m.point_cache.is_baked for m in o.modifiers)
    ]
    shell = cloth["cc_vehicle"]
    car = shell["cc_source_vehicle"]
    for obj in scene.objects:
        obj.hide_render = True
        obj.select_set(False)
    car.hide_render = False
    car.hide_viewport = False
    car.hide_set(False)
    # Only the exposed underbody and wheels need to render under the opaque textile.
    # Leave the original vehicle and physics objects in the source bake untouched.
    mask = car.vertex_groups.new(name="Studio | lower body")
    raw = np.empty(len(car.data.vertices) * 3, dtype="f")
    car.data.vertices.foreach_get("co", raw)
    z = (
        raw.reshape(-1, 3) @ np.asarray(car.matrix_world)[2, :3]
        + car.matrix_world.translation.z
    )
    mask.add(np.where(z < 0.50 * car.dimensions.z)[0].tolist(), 1, "REPLACE")
    mod = car.modifiers.new("Studio | exposed wheels", "MASK")
    mod.vertex_group = mask.name
    for m in car.data.materials:
        if m and m.node_tree:
            for p in m.node_tree.nodes:
                if p.type == "BSDF_PRINCIPLED":
                    p.inputs["Roughness"].default_value = max(
                        0.24, p.inputs["Roughness"].default_value
                    )
                    if p.inputs["Metallic"].default_value > 0.5:
                        p.inputs["Base Color"].default_value = tuple(
                            min(0.42, k)
                            for k in p.inputs["Base Color"].default_value[:3]
                        ) + (1.0,)
    fabrics = json.loads(cloth.get("studio_panels", "{}"))
    mixed = bool(fabrics)
    silver = args.oxford == "silver"
    graphite = args.oxford == "graphite"
    yarn = (0.425, 0.418, 0.411) if silver else (0.009, 0.0097, 0.0105)
    fabric = (
        material("Silver | Oxford weave", yarn, 0.34, 0.43, 0.28, 0.07, 590)
        if silver
        else material("Black | Oxford weave", yarn, 0.375, 0.155, 0, 0.016, 590)
    )
    if graphite:
        yarn = (0.048, 0.047, 0.046)
        fabric = material("Graphite | Oxford weave", yarn, 0.34, 0.32, 0.12, 0.025, 590)
    eva = None
    if mixed:
        eva = material(
            "EVA | dense matte foam",
            (0.017, 0.017, 0.0175),
            0.69,
            0.085,
            0,
            0.0007,
            850,
        )
        eva.node_tree.nodes.get("Bump").inputs["Strength"].default_value = 0.12
        textile_finish(
            eva,
            (0.026, 0.029, 0.043) if silver else (0.061, 0.061, 0.073),
            0.72,
            0.14,
            115,
        )
    textile_finish(
        fabric, yarn, 0.265 if silver else 0.34, 0.10 if silver else 0.28, 132
    )
    p = fabric.node_tree.nodes.get("Principled BSDF")
    p.inputs["Sheen Tint"].default_value = (
        (0.9, 0.89, 0.88, 1) if silver else (0.18, 0.19, 0.21, 1)
    )
    p.inputs["Sheen Roughness"].default_value = 0.7
    fabric.node_tree.nodes.get("Bump").inputs["Strength"].default_value = (
        0.16 if silver else 0.35
    )
    oxford(fabric, silver)
    fabric["crisp"] = silver
    fabric["silver"] = silver
    trim = material(
        "Blue | binding tape",
        (0.014, 0.149, 0.46) if silver else (0.009, 0.085, 0.63),
        0.38,
        0.25,
        0,
        0.004,
        600,
    )
    dark = material("Binding | rolled edges", (0.002, 0.005, 0.012), 0.58, 0.20)
    cover, v, bvh, seams, hems, stats = surface(
        cloth, fabric, args.smooth, eva, args.creases, args.gathers, args.triangles
    )
    print("STUDIO", stats, flush=True)
    thread = material("Blue | topstitch", (0.045, 0.46, 0.77), 0.55, 0.28)
    quiet = set(stats["plain_seams"])
    if not mixed:
        quiet = set(seams)
    stats["plain_seams"] = sorted(quiet)
    stats["black_seams"] = [] if silver else sorted(quiet)
    stats["oxford"] = args.oxford
    stats["blue_binding"] = sorted(set(seams) - quiet)
    stats["gathers"] = args.gathers
    if mixed:
        stats["eva_bend"] = cloth.get("studio_eva_bend", 1.35)
        stats["creases"] = args.creases
    sew = material(
        "Oxford | sewing thread",
        (0.27, 0.26, 0.25) if silver else (0.006, 0.006, 0.006),
        0.52,
        0.14,
    )
    for key, lines in seams.items():
        for route in lines:
            if key in quiet:
                plain_seam(
                    "02 | Plain stitch " + key, route, v, bvh, sew, double=silver
                )
                continue
            binding(
                "02 | Blue binding " + key,
                route,
                v,
                bvh,
                [trim, dark],
                args.tape_mm * 0.001,
                thread=thread,
            )
    for route in hems:
        binding(
            "03 | Turned hem",
            route,
            v,
            bvh,
            [fabric if silver else dark],
            0.012,
            hem=True,
        )
    for o in list(scene.objects):
        if o.hide_render:
            bpy.data.objects.remove(o, do_unlink=True)
    if args.reflectors:
        reflectors(
            v,
            bvh,
            material("Reflective print", (0.70, 0.77, 0.89), 0.42, 0.27, 0.18),
            solid=mixed,
            hem=hems,
        )
    setup(scene, args, mixed)
    camera(scene, v, args.angle, args.elevation)
    scene.render.filepath = "//" + args.output.name if args.save else str(args.output)
    scene["Source SVG"] = stats["svg"] = str(args.source)
    scene["Vehicle"] = stats["car"] = car.name
    stats["fabric"] = fabrics or "Oxford / 2x2"
    if mixed:
        stats["finish"] = "Firm matte EVA / woven Oxford, soft satin reflection"
    stats["attribution"] = {
        "author": car.get("attribution"),
        "url": car.get("source_url"),
        "license": car.get("license_url"),
    }
    args.output.with_suffix(".json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf8"
    )
    # Open the deliverable in camera view. Keep all light rigs editable.
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = cover
    if bpy.context.screen:
        for area3d in bpy.context.screen.areas:
            if area3d.type == "VIEW_3D":
                space = area3d.spaces.active
                space.region_3d.view_perspective = "CAMERA"
                space.shading.color_type = "MATERIAL"
                space.overlay.show_overlays = False
    if args.save:
        bpy.ops.wm.save_as_mainfile(
            filepath=str(args.output.with_suffix(".blend")), compress=True
        )
    scene.render.filepath = str(args.output)
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--width", type=int, default=1000)
    p.add_argument("--samples", type=int, default=8)
    p.add_argument("--device", default="OPTIX")
    p.add_argument("--smooth", type=int, default=0)
    p.add_argument("--tape-mm", type=float, default=22)
    p.add_argument("--angle", type=float, default=38)
    p.add_argument("--elevation", type=float, default=9)
    p.add_argument("--reflectors", action="store_true")
    p.add_argument("--creases", type=float, default=0)
    p.add_argument("--gathers", type=float, default=0)
    p.add_argument("--triangles", type=float)
    p.add_argument(
        "--oxford", choices=("graphite", "silver", "black"), default="graphite"
    )
    p.add_argument("--white", action="store_true")
    p.add_argument("--save", action="store_true")
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    if args.triangles is None:
        args.triangles = 0 if args.smooth or args.gathers or args.creases else 1
    if args.triangles and (args.smooth or args.gathers or args.creases):
        p.error("Triangle folds require the unrelaxed simulation surface")
    args.source = next(
        o.get("semantic_sewing_svg")
        for o in bpy.context.scene.objects
        if o.get("semantic_sewing_svg")
    )
    args.output = args.output.resolve()
    main(args)
