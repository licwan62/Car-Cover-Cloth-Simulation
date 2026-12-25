"""Blender --background --factory-startup -P tests/blender/check_svg_batch.py [-- --simulate]"""
from pathlib import Path
import math
import runpy
import sys

import bpy
import numpy as np


root = Path(__file__).resolve().parents[2]
scripts = root / "scripts/blender"
patterns = root / "SVG/缝纫版型"
three = patterns / "三厢/3XXL_0915_sewing.svg"
multi = next(patterns.rglob("PKL_HAIL-拼片_sewing.svg"))


def body(name, x, angle, length=5):
    bpy.ops.mesh.primitive_cube_add(location=(x, 3, 1))
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = (2, length, 1.8)
    obj.rotation_euler.z = angle
    return obj


def check(svg, external, simulate):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    workflow = runpy.run_path(str(scripts / "000_svg_to_cloth.py"),
                              init_globals={"_cc_source_directory": scripts} if external else {})
    other = body("Unselected", 0, 0)
    other.modifiers.new("Other collision", "COLLISION")
    car = body("Source", -10, .35)
    shell = body("Renamed shell", -10, .35)
    shell["car_cover_generated_collision_proxy"] = True
    shell["cc_source_vehicle"] = car
    shell.modifiers.new("Existing collision", "COLLISION")
    second = body("Second", 12, -.7, 5.5)
    second.location.z += 1
    invalid = body("Too small", 7, 0)
    invalid.dimensions = (.1, .1, .1)
    bpy.context.view_layer.update()

    before = set(bpy.context.scene.objects)
    try:
        workflow["run_workflow"](svg, batch=True, hem_pull=False)
    except ValueError as exc:
        assert "没有与版型尺寸匹配" in str(exc), exc
    else:
        raise AssertionError("Batch fell back to an unselected car")
    assert before == set(bpy.context.scene.objects)
    assert bpy.context.selected_objects == [invalid]
    for obj in (car, shell, second):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = car

    frames = []
    def track(scene, graph):
        frames.append(scene.frame_current)

    # Exercise the same registered operator as the file dialog.
    operator = workflow["CC_OT_svg_cloth_workflow"]
    bpy.utils.register_class(operator)
    bpy.app.handlers.frame_change_post.append(track)
    try:
        result = bpy.ops.cc.svg_cloth_workflow(filepath=str(svg), hem_pull=simulate)
        assert result == {"FINISHED"}, result
    finally:
        bpy.app.handlers.frame_change_post.remove(track)
        bpy.utils.unregister_class(operator)

    covers = bpy.context.selected_objects
    assert len(covers) == 2 and {c["cc_vehicle"] for c in covers} == {shell, second}
    assert bpy.context.active_object["cc_vehicle"] == shell
    assert covers[0].data != covers[1].data
    assert not any(obj.modifiers for obj in (car, invalid))
    assert len(other.modifiers) == len(shell.modifiers) == len(second.modifiers) == 1
    assert len({c["semantic_sewing_edges"] for c in covers}) == 1
    for cover in covers:
        target = cover["cc_vehicle"]
        angle = target.rotation_euler.z
        assert np.allclose(cover["cc_longitudinal"], (-math.sin(angle), math.cos(angle), 0), atol=1e-6)
        assert np.linalg.norm(np.array(cover.location) - np.array(target.location)) < 1
        cloth, = [m for m in cover.modifiers if m.type == "CLOTH"]
        assert list(cloth.collision_settings.collection.all_objects) == [target]
        assert cloth.settings.quality == 34
        assert cover["semantic_sewing_edges"] == sum(e.is_loose for e in cover.data.edges) > 0
        if simulate:
            assert cover["cloth_hem_level_vertex_count"] > 0
            assert "CC_HEM_LIVE_LEVEL_PULL" in cover.data.shape_keys.key_blocks
        else:
            assert cover["cloth_hem_pull_status"] == "disabled"
    if simulate:
        sample = 12 if svg == three else 10
        assert [f for f in frames if f > 1] == list(range(2, sample + 1)), frames
        assert bpy.context.scene.frame_current == 1
        assert abs(covers[0]["cloth_hem_target_z_world"] - covers[1]["cloth_hem_target_z_world"]) > .5
    print("PASS batch", svg.name, "external", external, "frames", frames, flush=True)


def check_cab_direction():
    orient = runpy.run_path(str(scripts / "004_reconstructed_cloth.py"))["_cab_axis"]
    for angle in (0, math.pi, math.pi / 2, .57):
        rearward = np.array([-math.sin(angle), math.cos(angle)])
        samples = (np.arange(30) + .5) / 30
        xy = ((samples - .5) * 5.14)[:, None] * rearward + [18, 10]
        heights = np.where((samples > .26) & (samples < .50), 1.73, 1.15)
        points = np.vstack((np.column_stack((xy, heights)), np.column_stack((xy, np.zeros(30)))))
        for sign in (-1, 1):
            assert np.allclose(orient(points, sign * rearward), rearward)
        points[:30, 2] = 1.5
        assert np.allclose(orient(points, -rearward), -rearward)


check_cab_direction()
check(three, False, "--simulate" in sys.argv)
check(multi, True, "--simulate" in sys.argv)
