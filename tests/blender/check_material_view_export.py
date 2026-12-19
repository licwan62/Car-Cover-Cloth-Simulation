"""Run with blender --factory-startup --python tests/blender/check_material_view_export.py."""

import base64
import os
from pathlib import Path
import runpy
import tempfile
import traceback
from xml.etree import ElementTree as ET

import bpy


SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts' / 'blender'
OUT = Path(tempfile.mkdtemp(prefix='carcover-material-check-'))


def check():
    obj = bpy.context.active_object
    obj.name = "材质车衣"
    opened = []

    def record_folder(folder):
        assert folder.exists() and list(folder.glob("*.svg"))
        opened.append(folder)
        return {'FINISHED'}

    def register(cls):
        cls.execute.__globals__['open_output_folder'] = record_folder
        bpy.utils.register_class(cls)

    for file, kind, count in [('300_export_three_views.py', 'three_views', 3),
                              ('301_export_six_views.py', 'eight_views', 6)]:
        mod = runpy.run_path(str(SCRIPTS / file))
        register(mod['CC_OT_export_' + kind])
        op = getattr(bpy.ops.cc, 'export_' + kind)
        assert op('EXEC_DEFAULT', directory=str(OUT)) == {'FINISHED'}
        suffix = 'THREE_VIEW' if count == 3 else 'EIGHT_VIEWS'
        bundle = OUT / obj.name
        assert opened == [bundle]
        opened.clear()
        atlas = ET.parse(bundle / (obj.name + '_' + suffix + '.svg'))
        pngs = list(bundle.glob('*_' + suffix + '_*.png'))
        images = atlas.findall('.//{http://www.w3.org/2000/svg}image')
        assert len(pngs) == len(images) == count
        if count == 3:
            assert float(atlas.getroot().get("height")[:-2]) < 5000
            assert all(float(i.get("width")) == float(i.get("height")) == 2000 for i in images)
        assert {decode_image(i) for i in images} == {p.read_bytes() for p in pngs}
    assert not list(OUT.glob('*.png'))
    mod = runpy.run_path(str(SCRIPTS / '302_export_current_view.py'))
    register(mod['CC_OT_export_current_view'])
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(area=area, region=region):
        scene = bpy.context.scene
        camera = scene.camera
        camera.location = (0, 0, 10)
        camera.rotation_euler = (0, 0, 0)
        camera.data.type = 'ORTHO'
        camera.data.ortho_scale = 4
        scene.unit_settings.scale_length = 0.1
        scene.render.resolution_x, scene.render.resolution_y = 600, 450
        scene.objects['Light'].hide_set(True)
        mat = bpy.data.materials.new("Red emission")
        mat.use_nodes = True
        shader = mat.node_tree.nodes.new('ShaderNodeEmission')
        shader.inputs[0].default_value = (1, 0, 0, 1)
        mat.node_tree.links.new(shader.outputs[0], mat.node_tree.nodes.get('Material Output').inputs[0])
        obj.data.materials.clear()
        obj.data.materials.append(mat)

        def settings():
            return (len(bpy.data.objects), len(bpy.data.lights), scene.camera, scene.render.engine,
                    scene.render.pixel_aspect_y, scene.render.filepath, scene.objects['Light'].hide_render,
                    scene.render.image_settings.compression, scene.cycles.use_adaptive_sampling,
                    scene.cycles.adaptive_min_samples, scene.cycles.adaptive_threshold)

        before = settings()
        for view in ('CAMERA', 'ORTHO', 'PERSP'):
            region_3d = area.spaces.active.region_3d
            region_3d.view_perspective = view
            region_3d.update()
            svg = OUT / (view + '.svg')
            result = bpy.ops.cc.export_current_view(filepath=str(svg), max_pixels=256, samples=2,
                                                    open_folder=view != 'PERSP')
            assert opened == ([] if view == 'PERSP' else [OUT])
            opened.clear()
            assert result == {'FINISHED'} and before == settings()
            root = ET.parse(svg).getroot()
            png = OUT / (view + '.png')
            png.write_bytes(decode_image(root[1]))
            image = bpy.data.images.load(str(png))
            w, h = image.size
            assert max(w, h) == 256
            pixels = image.pixels[:]
            assert max(pixels[3::4]) > 0.9
            if view == 'CAMERA':
                assert abs(float(root.get('width')[:-2]) - 400) < 0.001
                assert abs(float(root.get('height')[:-2]) - 300) < 0.001
                row = pixels[(h // 2) * w * 4:(h // 2 + 1) * w * 4]
                # The 200 mm cube must span half the 400 mm page.
                assert abs(sum(alpha > 0.5 for alpha in row[3::4]) - w / 2) <= 1
                assert row[w // 2 * 4] > row[w // 2 * 4 + 1] + 0.3
            bpy.data.images.remove(image)

        # A cover and car on a raised platform. The height datum must follow
        # the car, even with a closer generated collision shell in the scene.
        scene.unit_settings.scale_length = 1
        obj.name = "Raised truck"
        obj.location.z = 5
        obj.scale = (2, 1, 1)
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 5.1))
        proxy = bpy.context.object
        proxy.scale = (2, 1, 1)
        proxy["car_cover_generated_collision_proxy"] = True
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 5.2))
        cover = bpy.context.object
        cover.scale = (2.1, 1.1, 1)
        hem = cover.vertex_groups.new(name="HEM_LEFT")
        hem.add([v.index for v in cover.data.vertices if v.co.y < 0 and v.co.z < 0], 1, 'REPLACE')
        # Simulate welded seams. Each pair shares a mesh edge, and the two
        # seams share a corner. Endpoint groups and unpaired IDs must be ignored.
        roof = [v.index for v in cover.data.vertices if v.co.z > 0 and v.co.y < 0]
        end = [v.index for v in cover.data.vertices if v.co.z > 0 and v.co.x < 0]
        junction = list(set(roof) & set(end))
        assert len(junction) == 1
        for name in ("S001_CENTER", "S001_UPPERGREY", "S001_CENTER_A", "S003_LEFT",
                     "S002_CENTER", "S002_LEFTEND"):
            group = cover.vertex_groups.new(name=name)
            group.add(end if name.startswith("S002") else roof, 0.5, 'REPLACE')
            group.add(junction, 1 / 3, 'REPLACE')
        bpy.context.view_layer.update()
        region_3d.view_perspective = 'CAMERA'
        camera.data.ortho_scale = 6
        region_3d.update()
        for kind, suffix, count in [('three_views', 'THREE_VIEW', 3), ('eight_views', 'EIGHT_VIEWS', 6)]:
            if count == 6:
                # Both markings cross the same faces. A Solid texture preview
                # can only display one of them, the node shader must show both.
                marks = runpy.run_path(str(SCRIPTS / '100_marks.py'))
                for key, offset, color in [('mirror', -0.4, (1, 0.08, 0.01, 1)),
                                           ('door', 0.3, (0.02, 0.9, 0.08, 1))]:
                    values = []
                    for loop in cover.data.loops:
                        co = cover.data.vertices[loop.vertex_index].co
                        values.extend(((co.x - offset) / 0.1, co.z * 0.8))
                    marks['mark_write'](cover, key, values, color)
                marks['mark_rebuild'](cover)
            def inventory():
                return tuple(len(getattr(bpy.data, name)) for name in (
                    "scenes", "objects", "meshes", "materials", "lights", "cameras", "worlds"))
            original = inventory(), settings(), tuple(cover.data.materials)
            operator = getattr(bpy.ops.cc, 'export_' + kind)
            assert operator(directory=str(OUT), folder_name="Fit") == {'FINISHED'}
            assert original == (inventory(), settings(), tuple(cover.data.materials))
            assert bpy.context.scene == scene and bpy.context.active_object == cover
            assert opened.pop() == OUT / 'Fit'
            svg, = (OUT / 'Fit').glob(f'{cover.name}_Raised truck_??????-????_{suffix}.svg')
            assert svg.read_bytes().isascii()
            atlas = ET.parse(svg)
            titles = atlas.findall('{*}text')
            assert titles[1].text == 'Raised truck' and titles[1].get('font-weight') == '700'
            assert float(titles[1].get('font-size')) > float(titles[2].get('font-size'))
            assert 'Raised truck' in ''.join(atlas.getroot().itertext())
            assert '200–200' in ''.join(atlas.getroot().itertext())
            info = atlas.find('{*}desc').text
            assert '顶侧缝 S001 CENTER ↔ UPPERGREY' in info
            assert '片内拼缝 S002 CENTER ↔ LEFTEND' in info
            assert 'S003' not in info
            assert len(atlas.findall('.//{*}image')) == count
            for group in atlas.findall('{*}g'):
                png = OUT / 'Fit' / f'{svg.stem}_{group.get("id")}.png'
                assert decode_image(group.find('{*}image')) == png.read_bytes()
                if group.get('id') == 'LEFT':
                    assert '材质' in group.find('{*}text').text
                    image = bpy.data.images.load(str(png))
                    w, h = image.size
                    row = image.pixels[(h//2)*w*4:(h//2+1)*w*4]
                    colors = list(zip(*[iter(row)] * 4))
                    assert any(r > g + 0.25 for r, g, b, a in colors) == (count == 6)
                    assert any(g > r + 0.25 for r, g, b, a in colors) == (count == 6)
                    bpy.data.images.remove(image)
        svg = OUT / 'Fit' / 'current.svg'
        assert bpy.ops.cc.export_current_view(filepath=str(svg), max_pixels=512) == {'FINISHED'}
        assert opened.pop() == svg.parent
        assert 'Raised truck' in ET.parse(svg).getroot()[0].text
        assert '顶侧缝 S001' in ET.parse(svg).getroot()[0].text
        png = OUT / 'current.png'
        png.write_bytes(decode_image(ET.parse(svg).getroot()[1]))
        image = bpy.data.images.load(str(png))
        pixels = image.pixels[:]
        assert any(r > 0.7 and g < 0.1 and 0.2 < b < 0.5
                   for r, g, b, a in zip(*[iter(pixels)] * 4))
        bpy.data.images.remove(image)


def decode_image(node):
    return base64.b64decode(node.get('{http://www.w3.org/1999/xlink}href').split(',')[1])


def run():
    try:
        check()
        print('VIEW EXPORT CHECK PASSED', OUT, flush=True)
    except Exception:
        traceback.print_exc()
        os._exit(1)
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(run, first_interval=1)
