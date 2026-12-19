"""Run inside Blender with the project's scripts directory enabled."""

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

import bpy
import car_cover_tools


def check_menu():
    menus, entries = [], []
    icons = bpy.types.UILayout.bl_rna.functions['menu'].parameters['icon'].enum_items.keys()

    class Layout:
        def menu(self, name, icon):
            assert icon in icons, icon
            menus.append(getattr(bpy.types, name))

        def operator(self, operator, text, icon):
            assert icon in icons and text and operator == 'cc.run_project_script'
            entry = SimpleNamespace()
            entries.append(entry)
            return entry

        def separator(self):
            pass

    menu = SimpleNamespace(layout=Layout())
    car_cover_tools.CC_MT_project_scripts.draw(menu, bpy.context)
    assert entries[0].relative_path == "000_svg_to_cloth.py"
    assert [m.bl_label for m in menus if m != car_cover_tools.CC_MT_other_scripts] == [
        "尺寸修改", "碰撞体", "裁片与缝合", "布料配置", "车衣标记", "导出视图", "场景管理"]
    for group in menus:
        menu.entries = getattr(group, 'entries', ())
        group.draw(menu, bpy.context)
    paths = [item.relative_path for item in entries]
    root = car_cover_tools.SCRIPT_DIR
    expected = {p.relative_to(root).as_posix() for d in (root, root / 'config_driven')
                for p in d.glob('*.py') if not p.name.startswith('_') and p.name != '004_reconstructed_cloth.py'}
    assert len(paths) == len(set(paths)) and set(paths) == expected, paths


def check():
    assert getattr(bpy.types, "CC_MT_project_scripts", None)
    check_menu()
    source_dir = car_cover_tools.SCRIPT_DIR
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        scene_paths = [root / "one.blend", root / "two.blend"]
        for path in scene_paths:
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
        car_cover_tools.SCRIPT_DIR = root
        try:
            source = root / "probe.py"
            source.touch()
            (root / "_helper.py").touch()
            assert list(car_cover_tools.other_scripts()) == [("probe.py", "probe")]
            for path, value in zip(scene_paths, [1, 2]):
                bpy.ops.wm.open_mainfile(filepath=str(path))
                texts = set(bpy.data.texts.keys())
                source.write_text(
                    "import bpy\nassert __name__ == '__main__'\n"
                    f"bpy.context.scene['revision'] = {value}\n", encoding="utf-8"
                )
                os.utime(source, (1000000000, 1000000000))
                assert bpy.ops.cc.run_project_script(relative_path=source.name) == {'FINISHED'}
                assert bpy.context.scene["revision"] == value
                assert set(bpy.data.texts.keys()) == texts

            workflow = source_dir / "000_svg_to_cloth.py"
            namespace = {"__name__": "workflow_test", "_cc_source_directory": root}
            exec(compile(workflow.read_bytes(), str(workflow), "exec"), namespace)
            child = root / "001_remesh.py"
            child.write_text("revision = 3\n", encoding="utf-8")
            assert namespace["_load_script"](child.name, "remesh_test")["revision"] == 3
        finally:
            car_cover_tools.SCRIPT_DIR = source_dir
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=10)
        result = bpy.ops.cc.run_project_script(relative_path="config_driven/003_cloth_setup.py")
        assert result == {'FINISHED'}
        assert any(m.type == 'CLOTH' for m in bpy.context.object.modifiers)
        bpy.ops.wm.read_factory_settings(use_empty=True)
    print("External script menu checks passed")


check()
