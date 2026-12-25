"""GPU orthographic fit plates from evaluated Blender meshes, without changing the scene."""

import base64
from collections import defaultdict
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import re
import struct
import tempfile
from xml.sax.saxutils import escape
import zlib

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
import numpy as np


HEMS = {"HEM_LEFT", "HEM_RIGHT", "HEM_TOP_FRONT", "HEM_TOP_REAR"}
SEAM = re.compile(r"(?:SEAM_)?(S\d{3,})_([A-Z][A-Z0-9]*)")
LEGACY = {"SEAM_TOP_LEFT": ("L", "TOP"), "SEAM_LEFT_TOP": ("L", "LEFT"),
          "SEAM_TOP_RIGHT": ("R", "TOP"), "SEAM_RIGHT_TOP": ("R", "RIGHT")}


def panel_region(panel):
    if panel in {'LEFT', 'UPPERWHITE', 'UPPERGREY'}:
        return 'LEFT'
    if panel in {'RIGHT', 'LOWERWHITE', 'LOWERGREY'}:
        return 'RIGHT'
    if panel in {'TOP', 'CENTER'} or re.fullmatch(r'((LEFT|RIGHT)END|STRIP(UPPER|LOWER))\d*', panel):
        return 'TOP'
    return None


def seam_edges(groups, mesh, edges, loose):
    """Trace each paired panel path separately on the evaluated (possibly welded) mesh."""
    pairs = defaultdict(list)
    for group in groups:
        match = SEAM.fullmatch(group.name)
        key = match.groups() if match else LEGACY.get(group.name)
        if key:
            pairs[key[0]].append((group.index, key[1]))
    vertices = defaultdict(list)
    wanted = {index for pair in pairs.values() for index, _ in pair}
    if wanted:
        for vertex in mesh.vertices:
            # Weld averages weights at a three-panel junction down to 1/3.
            # Test combined membership before assigning the incident paths.
            weights = [g for g in vertex.groups if g.group in wanted and g.weight > 0]
            if weights and sum(g.weight for g in weights) >= 0.5:
                for g in weights:
                    vertices[g.group].append(vertex.index)
    marked = defaultdict(lambda: np.zeros(len(edges), dtype=bool))
    ties = np.zeros(len(loose), dtype=bool)
    labels = defaultdict(list)
    for name, pair in sorted(pairs.items()):
        if len(pair) != 2 or pair[0][1] == pair[1][1]:
            continue
        (i, first), (j, second) = pair
        if not vertices[i] or not vertices[j]:
            continue
        a, b = np.zeros((2, len(mesh.vertices)), dtype=bool)
        a[vertices[i]] = True
        b[vertices[j]] = True
        # A shared vertex at a panel junction does not join unrelated seams.
        u, v = edges.T
        path = (a[u] & a[v]) | (b[u] & b[v])
        if path.any():
            regions = {panel_region(first), panel_region(second)}
            kind = ('顶侧缝' if 'TOP' in regions and None not in regions and len(regions) == 2
                    else '片内拼缝' if None not in regions and len(regions) == 1 else '拼接线')
            marked[kind] |= path
            u, v = loose.T
            ties |= (a[u] & b[v]) | (b[u] & a[v])
            labels[kind].append(f"{name} {first} ↔ {second}")
    return {kind: edges[mask] for kind, mask in marked.items()}, loose[ties], labels


SEAM_COLORS = {'顶侧缝': '#d9004f', '片内拼缝': '#102c50', '拼接线': '#8e1859'}


def is_cover(obj):
    return any(g.name in HEMS for g in obj.vertex_groups) or any(m.type == 'CLOTH' for m in obj.modifiers)


def bounds(obj):
    points = np.array([obj.matrix_world @ Vector(p) for p in obj.bound_box])
    return points.min(0), points.max(0)


def vehicle_candidates(context, graph, cover, space):
    lo, hi = bounds(cover.evaluated_get(graph))
    size = hi - lo
    linked = cover.get("cloth_placement_vehicle")
    vehicle = cover.get("cc_vehicle")
    if vehicle:
        linked = (vehicle.get("cc_source_vehicle") or vehicle).name
    candidates = []
    for obj in context.view_layer.objects:
        if obj == cover or obj.type != 'MESH' or obj.get("car_cover_generated_collision_proxy"):
            continue
        if is_cover(obj) or not obj.visible_get(view_layer=context.view_layer, viewport=space):
            continue
        a, b = bounds(obj.evaluated_get(graph))
        span = b - a
        if min(span) <= 0 or np.any(np.minimum(hi, b) <= np.maximum(lo, a)):
            continue
        # Reject flat patterns, wheels, small markers and cars on other levels.
        if np.any(span < size * (0.45, 0.45, 0.30)) or np.any(span > size * (1.8, 1.8, 3.0)):
            continue
        offset = np.abs((lo + hi - a - b) / (2 * span))
        if max(offset[:2]) > 0.35:
            continue
        score = (obj.name != linked, not obj.select_get(), obj.hide_render,
                 float(offset.sum()), obj.name)
        candidates.append((score, obj))
    return candidates


def vehicle_for(context, graph, cover, space):
    candidates = vehicle_candidates(context, graph, cover, space)
    if not candidates:
        raise ValueError("未找到与车衣重叠的可见车身，请显示整车模型，或取消「套车检查」")
    return min(candidates)[1]


def array_of(items, attr, n=3, dtype=np.float32):
    data = np.empty(len(items) * n, dtype=dtype)
    items.foreach_get(attr, data)
    return data.reshape(-1, n)


def geometry(obj):
    mesh = obj.data
    if not mesh.polygons:
        raise ValueError(f"{obj.name} 没有可显示的面")
    matrix = np.asarray(obj.matrix_world, dtype=np.float32)
    xyz = array_of(mesh.vertices, "co") @ matrix[:3, :3].T + matrix[:3, 3]
    return xyz, array_of(mesh.loop_triangles, "vertices", 3, np.int32)


def png_bytes(rgba):
    def chunk(kind, raw):
        return struct.pack(">I", len(raw)) + kind + raw + struct.pack(">I", zlib.crc32(kind + raw))

    h, w, _ = rgba.shape
    rows = np.zeros((h, 1 + 4 * w), np.uint8)
    rows[:, 1:] = rgba[::-1].reshape(h, -1)
    header = struct.pack(">2I5B", w, h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows, 2)) + chunk(b"IEND", b""))


def pattern_scale(obj, mm):
    """Recover drawing units from the undeformed mesh, never from the fitted cloth."""
    mesh = obj.data
    attr = mesh.attributes.get("cc_pattern_xy")
    if not attr or attr.domain != 'POINT' or attr.data_type != 'FLOAT_VECTOR':
        return None
    if "cc_flat_mm_per_unit" in mesh:
        return mesh["cc_flat_mm_per_unit"] or None
    xy = array_of(attr.data, 'vector')
    xyz = geometry(obj)[0]
    a, b = array_of(mesh.edges, 'vertices', 2, np.int32).T
    flat = np.linalg.norm(xy[a] - xy[b], axis=1)
    ratios = np.linalg.norm(xyz[a] - xyz[b], axis=1) * mm / np.maximum(flat, 1e-8)
    ratios = ratios[(flat > 1e-6) & np.isfinite(ratios) & (ratios > 0)]
    if len(ratios) < 12:
        return None
    scale = np.median(ratios)
    if np.median(abs(ratios / scale - 1)) < .005:
        return float(scale)


def flat_mm(obj, mesh, mm):
    scale = pattern_scale(obj, mm)
    attr = mesh.attributes.get("cc_pattern_xy")
    if scale and attr and attr.domain == 'POINT' and attr.data_type == 'FLOAT_VECTOR':
        return array_of(attr.data, 'vector') * scale
    key = obj.data.shape_keys and obj.data.shape_keys.key_blocks.get("Flat pattern (1:1)")
    if key and len(key.data) == len(mesh.vertices):
        return array_of(key.data, 'co') @ np.asarray(obj.matrix_world)[:3, :3].T * mm


def fit_fields(xyz, edges, normals, flat, seam):
    """xyz and flat in mm. Local normal variation and tensile edge strain."""
    n = len(xyz)
    a, b = edges.T
    src, dst = np.r_[a, b], np.r_[b, a]
    degree = np.bincount(src, minlength=n)

    def blur(values):
        accum = np.zeros_like(values)
        np.add.at(accum, src, values[dst])
        return (accum + values * 2) / (degree.reshape((-1,) + (1,) * (values.ndim - 1)) + 2)

    # High-pass normals emphasize repeated ridges without coloring a smooth roof arc.
    soft = blur(blur(normals))
    soft /= np.maximum(np.linalg.norm(soft, axis=1, keepdims=True), 1e-8)
    detail = normals - soft
    bend = np.linalg.norm(detail, axis=1)
    bend[(degree < 3) | seam] = 0
    fold = .65 * bend + .35 * blur(bend)
    stretch = None
    if flat is not None:
        rest = np.linalg.norm(flat[a] - flat[b], axis=1)
        length = np.linalg.norm(xyz[a] - xyz[b], axis=1)
        # Welded panel borders can have averaged UVs from unrelated panels.
        valid = ~(seam[a] | seam[b]) & (rest > 1e-4)
        strain = length / np.maximum(rest, 1e-5) - 1
        valid &= np.isfinite(strain) & (abs(strain) < .50)
        if np.count_nonzero(valid) > len(edges) * .35:
            indices = edges[valid].ravel()
            counts = np.bincount(indices, minlength=n)
            pos = np.maximum(strain[valid], 0)
            rms = np.sqrt(np.bincount(indices, np.repeat(pos ** 2, 2), minlength=n)
                          / np.maximum(counts, 1))
            rms[counts < 2] = 0
            stretch = blur(rms)
            stretch[seam] = 0
    # Opposite flanks of a fold need different luminance even at equal curvature.
    relief = np.clip(detail @ [-.55, -.36, .75] * 1.6, -.40, .40)
    return fold, stretch, relief


def fit_colors(gap, fold, stretch, relief):
    # Distance is unsigned. Keep a gap visible even when the fabric bridges a recess.
    near = np.clip((50 - gap) / 40, 0, 1)
    far = np.clip((gap - 65) / 85, 0, 1)
    ridge = np.clip((fold - .045) / .16, 0, 1)
    pull = np.zeros_like(fold) if stretch is None else np.clip((stretch - .005) / .022, 0, 1)
    rgb = np.tile([.34, .46, .52], (len(gap), 1))
    for weight, color in [(near, [0, .51, .39]), (far, [.025, .31, .94]),
                          (ridge, [.65, .025, .83]), (pull, [.98, .19, .025])]:
        rgb += weight[:, None] * (color - rgb)
    light = (relief * ridge)[:, None]
    rgb += np.where(light > 0, 1 - rgb, rgb) * light
    intensity = np.maximum(ridge, pull)
    alpha = .08 + .11 * near + .28 * far + .55 * intensity
    return (np.column_stack((rgb * .82, np.ones(len(gap)))),
            np.column_stack((rgb, np.minimum(.76, alpha))))


class Fit:
    def __init__(self, context, space, *, car=None, cloth_only=False):
        graph = context.evaluated_depsgraph_get()
        obj = context.active_object
        if not cloth_only and car is None:
            car = vehicle_for(context, graph, obj, space)
        self.vehicle = car.name if car else None
        self.mm = context.scene.unit_settings.scale_length * 1000
        cloth = obj.evaluated_get(graph)
        self.xyz, triangles = geometry(cloth)
        if car:
            body = car.evaluated_get(graph)
            car_xyz, faces = geometry(body)
            self.floor = car_xyz[:, 2].min()
            self.points = np.vstack((car_xyz, self.xyz))
            # The distance is unsigned. Include the real wheel and bumper surfaces.
            tree = BVHTree.FromPolygons(car_xyz, faces, all_triangles=True)
            gap = np.fromiter((tree.find_nearest(p)[3] for p in self.xyz), np.float32) * self.mm
            del tree
        else:
            self.points = self.xyz
            colors = np.tile([0.10, 0.24, 0.36, 1], (len(self.xyz), 1))
        self.center = (self.points.min(0) + self.points.max(0)) / 2
        self.span = np.ptp(self.points, axis=0)
        if not np.isfinite(self.span).all() or max(self.span) <= 0:
            raise ValueError("网格尺寸无效，请检查当前帧模拟")
        mesh = cloth.data
        edges = array_of(mesh.edges, "vertices", 2, np.int32)
        # Only face edges belong to the cloth topology. Exclude loose sewing springs.
        used = np.zeros(len(edges), dtype=bool)
        used[array_of(mesh.loops, "edge_index", 1, np.int32)] = True
        edges, loose = edges[used], edges[~used]
        seams, ties, self.pairs = seam_edges(obj.vertex_groups, mesh, edges, loose)
        groups = {g.index for g in obj.vertex_groups if g.name in HEMS}
        mask = np.array([any(g.group in groups and g.weight >= 0.5 for g in v.groups)
                         for v in mesh.vertices])
        hem = edges[mask[edges].all(axis=1)]
        self.sections = {}
        section_edges = {}
        for key, label in [('HEM_LEFT', '左侧'), ('HEM_RIGHT', '右侧'),
                           ('HEM_TOP_FRONT', '车头'), ('HEM_TOP_REAR', '车尾')]:
            group = obj.vertex_groups.get(key)
            if group is None or not len(hem):
                continue
            indices = [int(i) for i in np.unique(hem)
                       if any(g.group == group.index and g.weight >= 0.5
                              for g in mesh.vertices[int(i)].groups)]
            if indices:
                self.sections[label] = self.xyz[indices]
                section_edges[label] = hem[np.isin(hem, indices).all(axis=1)]
        self.solid = gpu.shader.from_builtin("SMOOTH_COLOR")
        self.line = gpu.shader.from_builtin("POLYLINE_SMOOTH_COLOR")

        def batch(shader, kind, pos, color, indices):
            return batch_for_shader(shader, kind, {"pos": pos, "color": color.astype('f')}, indices=indices)

        self.car = None
        self.has_strain = False
        if car:
            seam = np.zeros(len(self.xyz), dtype=bool)
            for path in seams.values():
                seam[path.ravel()] = True
            normals = array_of(mesh.vertices, "normal") @ np.asarray(cloth.matrix_world.to_3x3().inverted())
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-8)
            fold, stretch, relief = fit_fields(self.xyz * self.mm, edges, normals,
                                               flat_mm(obj, mesh, self.mm), seam)
            self.has_strain = stretch is not None
            colors, tint = fit_colors(gap, fold, stretch, relief)
            normals = array_of(body.data.vertices, "normal") @ np.asarray(body.matrix_world.to_3x3().inverted())
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-8)
            shade = np.clip(0.63 + normals @ [-0.11, -0.12, 0.30], 0.32, 0.96)
            body_color = np.column_stack((shade * 0.91, shade * 0.96, shade, np.ones(len(shade))))
            self.car = batch(self.solid, 'TRIS', car_xyz, body_color, faces)
        self.surface = batch(self.solid, 'TRIS', self.xyz, tint if car else colors, triangles)
        self.wires = batch(self.line, 'LINES', self.xyz, colors, edges)
        def stroke(lines, rgb):
            if len(lines):
                indices, inverse = np.unique(lines, return_inverse=True)
                rgba = np.tile((*rgb, 1), (len(indices), 1))
                return batch(self.line, 'LINES', self.xyz[indices], rgba, inverse.reshape(-1, 2).astype('i'))

        self.seam_layers = []
        if seams:
            self.seam_layers.append((stroke(ties, (0.40, 0.0, 0.15)), 1.6, 5))
            self.seam_layers.append((stroke(np.vstack(list(seams.values())), (1, 1, 1)), 6.2, 9))
            for kind, lines in seams.items():
                rgb = tuple(c / 255 for c in bytes.fromhex(SEAM_COLORS[kind][1:]))
                self.seam_layers.append((stroke(lines, rgb), 3.6, 9))
        self.pair_info = ' / '.join(f"{kind} {'、'.join(names)}" for kind, names in self.pairs.items())
        self.trim = {}
        if len(hem):
            orange = np.tile([1.0, 0.30, 0.015, 1], (len(mask), 1))
            for label, lines in {None: hem, **section_edges}.items():
                if len(lines):
                    self.trim[label] = batch(self.line, 'LINES', self.xyz, orange, lines)

    def draw(self, axes, center, w, h, px, py, scale, clip=None, section=None, *, body_only=False):
        # Depth-only cloth pass hides far-side wires. Keep the vehicle depth
        # so the opposite hem cannot show through a wheel or a bumper.
        scale = min(scale, max(1, int((12000000 / (px * py)) ** 0.5)))
        x, y = px * scale, py * scale
        if x * y > 32000000:
            raise ValueError("套车检查请将图像限制在 3200 万像素内")
        offscreen = gpu.types.GPUOffScreen(x, y)
        state = gpu.state
        old = state.blend_get(), state.depth_test_get(), state.depth_mask_get()
        try:
            with offscreen.bind(), gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                fb = state.active_framebuffer_get()
                state.depth_mask_set(True)
                fb.clear(color=(0, 0, 0, 0) if clip else (0.965, 0.976, 0.984, 1), depth=1)
                state.depth_test_set('LESS_EQUAL')
                state.blend_set('NONE')
                gpu.matrix.load_matrix(Matrix(axes.tolist()).to_4x4() @ Matrix.Translation(-Vector(center)))
                depth = float(np.linalg.norm(self.span))
                near, far = clip or (-depth, depth)

                def project(bias_mm):
                    proj = Matrix.Diagonal((2 / w, 2 / h, -2 / (far - near), 1))
                    proj[2][3] = -(far + near + 2 * bias_mm / self.mm) / (far - near)
                    gpu.matrix.load_projection_matrix(proj)

                project(0)
                if self.car is not None:
                    self.car.draw(self.solid)
                if body_only:
                    depth_data = fb.read_depth(0, 0, x, y)
                    depths = np.frombuffer(depth_data, np.float32).reshape(y, x).copy()
                else:
                    state.color_mask_set(False, False, False, False)
                    try:
                        self.surface.draw(self.solid)
                    finally:
                        state.color_mask_set(True, True, True, True)
                    state.depth_mask_set(False)
                    state.blend_set('ALPHA')
                    if self.car is not None:
                        self.surface.draw(self.solid)
                    trim = self.trim.get(section, self.trim.get(None))
                    for group, thickness, bias in [(self.wires, 0.95, 4), *self.seam_layers,
                                                   (trim, 3.6, 14)]:
                        if group is None:
                            continue
                        project(bias)
                        self.line.bind()
                        self.line.uniform_float("viewportSize", (x, y))
                        self.line.uniform_float("lineWidth", thickness * scale)
                        group.draw(self.line)
                raw = fb.read_color(0, 0, x, y, 4, 0, 'UBYTE')
                pixels = np.frombuffer(raw, np.uint8).reshape(y, x, 4).copy()
        finally:
            state.blend_set(old[0])
            state.depth_test_set(old[1])
            state.depth_mask_set(old[2])
            offscreen.free()
        if body_only:
            # Depth discontinuities locate the actual mirror housing, wheel
            # arches and other visible edges, without drawing triangulation.
            step = 18 / (self.mm * (far - near))
            contours = np.zeros((y, x), bool)
            for axis in (0, 1):
                delta = np.diff(depths, axis=axis)
                a, b = (contours[:-1], contours[1:]) if axis == 0 else (contours[:, :-1], contours[:, 1:])
                a |= delta > step
                b |= delta < -step
            # Widen the near edge by one supersample so the mirror stays
            # distinct inside a colored ear patch even at atlas scale.
            if scale > 1:
                expanded = contours.copy()
                expanded[1:] |= contours[:-1]
                expanded[:-1] |= contours[1:]
                expanded[:, 1:] |= contours[:, :-1]
                expanded[:, :-1] |= contours[:, 1:]
                contours = expanded
            pixels[contours, :3] = (18, 30, 44)
            pixels[depths == 1] = 0
        if scale > 1:
            pixels = pixels.reshape(py, scale, px, scale, 4).mean(axis=(1, 3), dtype=np.float32).astype('B')
        if clip or body_only:
            # PNG stores straight alpha, including antialiased wire edges.
            partial = (pixels[:, :, 3] > 0) & (pixels[:, :, 3] < 255)
            rgba = pixels[partial].astype('f')
            pixels[partial, :3] = np.minimum(255, rgba[:, :3] * 255 / rgba[:, 3:])
        return pixels if body_only else png_bytes(pixels)



def prepare(context, space=None):
    if not is_cover(context.active_object):
        return None
    if space is None:
        areas = [a for a in context.screen.areas if a.type == 'VIEW_3D']
        if areas:
            area = context.area if context.area in areas else max(areas, key=lambda a: a.width * a.height)
            space = area.spaces.active
    return Fit(context, space)


def fit_stem(sewing, vehicle, suffix):
    vehicle = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', vehicle).strip().rstrip(' .') or 'CAR'
    return f'{sewing}_{vehicle}_{datetime.now():%y%m%d-%H%M}_{suffix}'


FONT = "Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif"


def svg_head(width, height, title):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{width:.5f}mm" height="{height:.5f}mm" viewBox="0 0 {width:.5f} {height:.5f}" '
            f'font-family="{FONT}" fill="#162f40">'
            f'<title>{escape(title)}</title>')


def image(x, y, w, h, png):
    return (f'<image x="{x:.5f}" y="{y:.5f}" width="{w:.5f}" height="{h:.5f}" '
            f'preserveAspectRatio="none" xlink:href="data:image/png;base64,'
            + base64.b64encode(png).decode('ascii') + '"/>')


def studio_fabric(material, own):
    """Preserve mark masks and use the viewport dye on legacy CC cloth copies."""
    if not material or not material.node_tree or not material.name.startswith("CC Cloth Base"):
        return material
    copy = own(bpy.data.materials, material.copy())
    nodes = copy.node_tree.nodes
    shader = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if shader is None:
        return copy
    color = shader.inputs['Base Color']
    # Generated overlays feed a stack of Mix Color nodes with the fabric RGB
    # at its base. Do not replace a custom texture or change any mask inputs.
    source = color
    while source.is_linked:
        node = source.links[0].from_node
        if node.type == 'RGB':
            source = node.outputs[0]
            break
        if node.type != 'MIX' or node.data_type != 'RGBA':
            return copy
        source = node.inputs[6]
    if all(abs(v - 0.8) < 1e-5 for v in source.default_value[:3]):
        source.default_value = copy.diffuse_color
        shader.inputs['Roughness'].default_value = 0.62
    # A small fill follows the same mask so the door line stays legible in folds.
    emission = shader.inputs.get('Emission Color')
    if emission and not emission.is_linked and shader.inputs['Emission Strength'].default_value <= 0.13:
        if color.is_linked:
            copy.node_tree.links.new(color.links[0].from_socket, emission)
        else:
            emission.default_value = color.default_value
        shader.inputs['Emission Strength'].default_value = 0.14
    return copy


def render_material_side(context, fit, axes, center, w, h, px, py, quality, visibility):
    """Render a frozen copy of the viewport mesh with its actual material nodes."""
    graph = context.evaluated_depsgraph_get()
    cover = context.active_object
    body = fit.draw(axes, center, w, h, px, py, 2, body_only=True) if fit.vehicle else None
    rotation = Matrix(axes.tolist()).transposed()
    origin = Vector(center)
    span = max(w, h)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as cleanup:
        def own(collection, data):
            cleanup.callback(collection.remove, data, do_unlink=True)
            return data

        scene = own(bpy.data.scenes, bpy.data.scenes.new("CC_MaterialSide"))

        def link(data):
            obj = own(bpy.data.objects, bpy.data.objects.new(data.name, data))
            scene.collection.objects.link(obj)
            return obj

        evaluated = cover.evaluated_get(graph)
        pose = evaluated.matrix_world.copy()
        mesh = own(bpy.data.meshes, bpy.data.meshes.new_from_object(
            evaluated, preserve_all_data_layers=True, depsgraph=graph))
        cloth = link(mesh)
        cloth.matrix_world = pose
        # Object-linked slots can override the mesh's materials.
        for index, slot in enumerate(cover.material_slots):
            if slot.link == 'OBJECT' and index < len(cloth.material_slots):
                cloth.material_slots[index].material = slot.material
        for slot in cloth.material_slots:
            if slot.material:
                slot.material = studio_fabric(slot.material, own)
        if not any(cloth.data.materials):
            cloth.data.materials.clear()
            fabric = own(bpy.data.materials, bpy.data.materials.new("CC_PlainFabric"))
            fabric.diffuse_color = (0.065, 0.095, 0.14, 1)
            cloth.data.materials.append(fabric)
        camera = link(own(bpy.data.cameras, bpy.data.cameras.new("CC_SideCamera")))
        camera.data.type = 'ORTHO'
        camera.data.sensor_fit = 'HORIZONTAL'
        camera.data.ortho_scale = w
        camera.data.clip_start, camera.data.clip_end = span * 0.001, span * 8
        camera.location = origin + rotation @ Vector((0, 0, 3 * span))
        camera.rotation_euler = rotation.to_euler()
        scene.camera = camera
        world = own(bpy.data.worlds, bpy.data.worlds.new("CC_Studio"))
        world.color = (0.18, 0.20, 0.23)
        scene.world = world
        for offset, power, size in [((-0.55, 0.85, 0.75), 9.0, 1.15),
                                    ((0.75, 0.35, 0.5), 3.4, 0.8)]:
            light = link(own(bpy.data.lights, bpy.data.lights.new("CC_Softbox", 'AREA')))
            light.location = origin + rotation @ (Vector(offset) * span)
            light.rotation_euler = (origin - light.location).to_track_quat('-Z', 'Y').to_euler()
            light.data.energy = power * span ** 2
            light.data.size = size * span

        render = scene.render
        render.engine = 'CYCLES'
        scene.cycles.samples = 12 if quality == '32' else 4
        scene.cycles.max_bounces = 2
        scene.cycles.use_denoising = True
        scene.view_settings.view_transform = 'Standard'
        render.film_transparent = True
        render.resolution_x, render.resolution_y, render.resolution_percentage = px, py, 100
        aspect = (w / h) * (py / px)
        render.pixel_aspect_x, render.pixel_aspect_y = max(1, aspect), max(1, 1 / aspect)
        render.image_settings.file_format = 'PNG'
        render.image_settings.color_mode = 'RGBA'
        render.image_settings.color_depth = '8'
        render.image_settings.compression = 15
        png = Path(tmp) / 'left.png'
        render.filepath = str(png)
        result = bpy.ops.render.render(scene=scene.name, write_still=True)
        if 'FINISHED' not in result or not png.is_file():
            raise RuntimeError("左侧材质渲染已取消")
        # Read straight display RGB, bottom-up like the GPU framebuffer.
        layer = own(bpy.data.images, bpy.data.images.load(str(png), check_existing=False))
        layer.alpha_mode = 'CHANNEL_PACKED'
        layer.colorspace_settings.name = 'Non-Color'
        rgba = np.empty(px * py * 4, dtype='f')
        layer.pixels.foreach_get(rgba)
        rgba = rgba.reshape(py, px, 4)
        if body is None:
            return png_bytes(np.clip(rgba * 255 + 0.5, 0, 255).astype('B'))
        return composite_side(rgba, body, visibility)


def composite_side(cloth, body, visibility):
    """Mix the same orthographic pixels. Keep saturated placement marks readable."""
    body = body.astype('f') / 255
    rgb = cloth[:, :, :3]
    strength = np.clip((np.ptp(rgb, axis=2, keepdims=True) - 0.16) / 0.30, 0, 1)
    detail = np.clip((0.42 - body[:, :, 1:2]) / 0.30, 0, 1)
    through = np.clip(visibility, 0, 1) * (1 - 0.46 * strength * (1 - detail))
    opacity = cloth[:, :, 3:] * (1 - through * body[:, :, 3:])
    behind = body[:, :, 3:] * (1 - opacity)
    alpha = opacity + behind
    rgb = (rgb * opacity + body[:, :, :3] * behind) / np.maximum(alpha, 1e-6)
    pixels = np.concatenate((rgb, alpha), axis=2)
    return png_bytes(np.clip(pixels * 255 + 0.5, 0, 255).astype('B'))


def export_current(context, path, frame, dpi, max_pixels):
    space, eye, rotation, width, height, near, far = frame
    fit = prepare(context, space)
    if fit is None:
        return None
    w, h = width * fit.mm, height * fit.mm
    density = min(dpi / 25.4, max_pixels / max(w, h))
    px, py = max(4, round(w * density)), max(4, round(h * density))
    axes = np.asarray(rotation.to_matrix()).T
    png = fit.draw(axes, eye, width, height, px, py, 2, (near, far))
    title = f'{context.active_object.name} / {fit.vehicle} · 绿近身 · 蓝悬空 · 紫折痕 · 橙线下摆'
    if fit.has_strain:
        title += ' · 橙红局部拉伸'
    if fit.pairs:
        title += ' · ' + fit.pair_info
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        svg = Path(tmp) / "fit.svg"
        svg.write_text(svg_head(w, h, title) + image(0, 0, w, h, png) + '</svg>', encoding='ascii', errors='xmlcharrefreplace')
        svg.replace(path)
    return px, py


def export_atlas(context, output, sewing, suffix, count, quality, left_sign, front_sign, visibility=0.6,
                 *, fit=None, progress=None, prefix=None):
    if fit is None:
        fit = prepare(context)
    if fit is None:
        return None
    mm = fit.mm
    along, across, up = np.eye(3)
    obj = context.active_object
    if "cc_longitudinal" in obj:
        along = np.asarray(obj.matrix_world.to_3x3()) @ np.asarray(obj["cc_longitudinal"])
        along[2] = 0
        along /= np.linalg.norm(along)
        across = np.cross(along, up)
    elif fit.span[1] > fit.span[0]:
        along, across = across, along
    left, front = across * left_sign, along * front_sign
    for axis, first, second in [(left, '左侧', '右侧'), (front, '车头', '车尾')]:
        if first in fit.sections and second in fit.sections:
            delta = fit.sections[first].mean(0) - fit.sections[second].mean(0)
            if delta @ axis < 0:
                axis *= -1
    side = f'左侧 · 车衣材质 / 车身透显 {visibility:.0%}' if fit.vehicle else '左侧 · 车衣材质'
    rows = [[('LEFT', side, left)], [('FRONT', '车头', front), ('REAR', '车尾', -front)]]
    if count == 6:
        rows = [[rows[0][0], rows[1][0]], [('RIGHT', '右侧', -left), rows[1][1]],
                [('LEFT_FRONT_HIGH', '左前俯视', left + front * 1.5 + up * 0.95),
                 ('RIGHT_REAR_LOW', '右后仰视', -left - front * 1.5 - up * 0.55)]]
    unit = max(fit.span) * mm / 5200
    pad = 65 * unit
    plates = []
    for row in rows:
        panels = []
        for key, label, outward in row:
            z = outward / np.linalg.norm(outward)
            x = np.cross(up, z)
            x /= np.linalg.norm(x)
            axes = np.array([x, np.cross(z, x), z])
            local = (fit.points - fit.center) @ axes.T
            lo, hi = local.min(0), local.max(0)
            center = fit.center + ((lo + hi) / 2) @ axes
            w, h = (hi - lo)[:2] * mm + 2 * pad
            baseline = None if z[2] or not fit.vehicle else h / 2 + (center[2] - fit.floor) * mm
            panels.append((key, label, axes, center, w, h, baseline))
        plates.append(panels)
    return write_plates(context, fit, output, sewing, suffix, plates, unit, quality, visibility,
                        progress=progress, prefix=prefix)


def write_plates(context, fit, output, sewing, suffix, plates, unit, quality, visibility,
                 *, progress=None, prefix=None):
    prefix = prefix or fit_stem(sewing, fit.vehicle, suffix)
    path = output / f"{prefix}.svg"
    mm = fit.mm
    gutter, margin = 95 * unit, 105 * unit
    widths = [sum(p[4] for p in row) + (len(row) - 1) * gutter for row in plates]
    heights = [max(p[5] for p in row) for row in plates]
    sw = max(widths) + 2 * margin
    wide = max(widths) >= 7700 * unit
    header = (730 if wide else 850) * unit
    row_gap = 215 * unit
    sh = header + sum(heights) + len(plates) * row_gap + margin
    name = context.active_object.name
    with path.open('w', encoding='ascii', errors='xmlcharrefreplace') as stream:
        emit = stream.write
        subject = fit.vehicle or '仅布料'
        emit(svg_head(sw, sh, name + ' / ' + subject + (' · 套车检查' if fit.vehicle else '')))
        if fit.pairs:
            emit('<desc>' + escape(fit.pair_info) + '</desc>')
        emit('<rect width="100%" height="100%" fill="white"/>')

        def text(x, y, s, value, color="#162f40", weight=400, limit=None):
            font = min(s * unit, (limit or sw - 2 * margin) / max(len(value), 1))
            emit(f'<text x="{x:.3f}" y="{y:.3f}" fill="{color}" font-weight="{weight}" '
                 f'font-family="{FONT}" font-size="{font:.3f}">{escape(value)}</text>')

        limit = 4850 * unit if wide else sw - 2 * margin
        text(margin, 205 * unit, 180 if wide else 155, name, weight=700, limit=limit)
        text(margin, 415 * unit, 175 if wide else 150, subject, '#155579', 700, limit * 0.64)
        text(margin + limit * 0.66, 410 * unit, 98,
             f'第 {context.scene.frame_current} 帧  /  正交 1:1', limit=limit * 0.34)
        legend_y = (635 if wide else 555) * unit
        legend = [('#008263', '近身 ≤10 mm'), ('#064fef', '悬空 ≥150 mm'), ('#a606d4', '局部折痕')]
        if fit.has_strain:
            legend.append(('#cf3105', '拉伸 0.5–2.7%+'))
        legend.append(('#e64500', '下摆'))
        if not fit.vehicle:
            legend = [('#193d5c', '布料网格'), ('#e64500', '下摆')]
        for kind, color in SEAM_COLORS.items():
            if kind in fit.pairs:
                legend.append((color, f'{kind} {len(fit.pairs[kind])} 对'))
        # Reserve room for each swatch even when all three seam types are present.
        label_unit = min(100 * unit, (limit - 220 * unit * len(legend)) / sum(len(v) for _, v in legend))
        start = margin
        for color, label in legend:
            emit(f'<path d="M{start} {legend_y - 30*unit}h{135*unit}" stroke="{color}" stroke-width="{20*unit}"/>')
            text(start + 170 * unit, legend_y, label_unit / unit, label, color, 700)
            start += 220 * unit + len(label) * label_unit
        rx = margin + 5050 * unit if wide else margin
        available = sw - margin - rx
        note = '下摆高度范围（mm）  /  虚线为车辆最低点所在平面' if fit.vehicle else '无车体参照，不计算距离和下摆高度'
        text(rx, (200 if wide else 685) * unit, 112 if wide else 94, note, limit=available)
        ranges = []
        for label, xyz in (fit.sections.items() if fit.vehicle else ()):
            heights_mm = (xyz[:, 2] - fit.floor) * mm
            ranges.append(f'{label}  {heights_mm.min():.0f}–{heights_mm.max():.0f}')
        if wide and ranges:
            for i, label in enumerate(ranges):
                text(rx + (i % 2) * available / 2, (415 + (i // 2) * 220) * unit,
                     140, label, '#b43b00', 700, available * 0.48)
        elif fit.vehicle:
            text(rx, (415 if wide else 805) * unit, 108, '   ·   '.join(ranges) or '未找到 HEM 下摆边',
                 '#b43b00', 700, available)
        emit(f'<path d="M{margin} {header}H{sw-margin}" stroke="#b2c6cf" stroke-width="{4*unit}"/>')
        y = header
        index = 0
        for row, rw, rh in zip(plates, widths, heights):
            x = (sw - rw) / 2
            for key, label, axes, center, w, h, baseline in row:
                index += 1
                if progress:
                    progress(index, label)
                density = (0.42 if quality == '32' else 0.28) / unit
                px, py = round(w * density), round(h * density)
                if key == 'LEFT':
                    png = render_material_side(context, fit, axes, center, w / mm, h / mm, px, py, quality, visibility)
                else:
                    png = fit.draw(axes, center, w / mm, h / mm, px, py, 2, section=label)
                (output / f"{prefix}_{key}.png").write_bytes(png)
                top = y + 175 * unit + (rh - h) / 2
                emit(f'<g id="{key}">')
                text(x, top - 35 * unit, 110 if wide else 95, label, weight=700, limit=w)
                emit(f'<rect x="{x}" y="{top}" width="{w}" height="{h}" fill="#f6f9fb"/>')
                emit(image(x, top, w, h, png))
                if baseline is not None:
                    emit(f'<path d="M{x} {top + baseline}h{w}" stroke="#516b7e" '
                         f'stroke-width="{4*unit}" stroke-dasharray="{22*unit} {12*unit}"/>')
                emit('</g>')
                x += w + gutter
            y += rh + row_gap
        emit('</svg>')
    return path

