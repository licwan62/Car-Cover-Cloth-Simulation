"""Run with blender --background --factory-startup --python this_file."""
import importlib.util
from pathlib import Path

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


path = Path(__file__).resolve().parents[2] / "scripts/blender/200_collision_exterior.py"
spec = importlib.util.spec_from_file_location("exterior", path)
exterior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exterior)


def check_mirrors():
    body = np.zeros((62, 130, 50), dtype=bool)
    body[6:56, 4:126, 2:48] = True
    # Paired low steps and a one-sided detail must survive.
    body[1:61, 30:75, 8:12] = True
    body[2:6, 65:70, 30:36] = True
    for grid in (body, body.swapaxes(0, 1)):
        assert exterior.remove_mirror_pair(grid, 40) == 0
    single = body.copy()
    single[1:6, 42:47, 30:36] = True
    unchanged = single.copy()
    assert exterior.remove_mirror_pair(single, 40) == 0
    assert np.array_equal(single, unchanged)
    pair = single.copy()
    pair[56:61, 42:47, 30:36] = True
    ambiguous = pair.copy()
    ambiguous[1:61, 85:90, 30:36] = True
    assert exterior.remove_mirror_pair(ambiguous, 40) == 0
    for source in (body, single, ambiguous):
        result = source.copy()
        assert exterior.fold_mirror_pair(result, 40) == 0
        assert np.array_equal(result, source)
    for axis in (0, 1):
        result = pair.copy()
        assert exterior.remove_mirror_pair(result.swapaxes(0, axis), 40) == 300
        assert np.array_equal(result, body)
        result = pair.copy()
        count = exterior.fold_mirror_pair(result.swapaxes(0, axis), 40)
        assert 0 < count < 300 and count == (pair != result).sum()
        assert np.all(result >= body) and np.all(result <= pair)
        assert result[5, 44, 32] and result[56, 44, 32], "Flush doors lost mirror support"

    # Independent arch widths. A wide central running board and isolated
    # fender details must not set the folded width. The thin stalk stays.
    arches = body.copy()
    arches[1:61, 50:80, 12:15] = True
    for start in (20, 95):
        arches[3:58, start:start+16, 10:22] = True
    arches[1:61, 21, 16] = True
    extended = arches.copy()
    extended[1:61, 42:47, 30:36] = True
    extended[5:57, 43:46, 28:30] = True
    folded = arches.copy()
    folded[3:58, 42:47, 30:36] = True
    folded[5:57, 43:46, 28:30] = True
    for axis in (0, 1):
        result = extended.copy()
        assert exterior.fold_mirror_pair(result.swapaxes(0, axis), 40) > 0
        assert np.array_equal(result, folded), "Fold must follow each wheel arch"
    assert exterior.fold_mirror_pair(extended, 90) == 0

    # Sloping window, thin stalk, and a cap above the paired detection
    # zone where the forward reference has already left the windscreen.
    window = body.copy()
    window[:, :, 35:39] = False
    window[8:54, 4:126, 35:39] = True
    window[:, :40, 36:39] = False
    mirrors = window.copy()
    mirrors[1:61, 42:47, 30:36] = True
    mirrors[5:57, 43:46, 28:30] = True
    mirrors[2:60, 43:48, 36:38] = True
    mirrors[3:8, 44:47, 38] = True
    for axis in (0, 1):
        result = mirrors.copy()
        assert exterior.remove_mirror_pair(result.swapaxes(0, axis), 40) > 0
        assert np.array_equal(result, window), "Mirror cap or stalk remains"


check_mirrors()


def cube(name, dimensions, location=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.scale = dimensions
    return obj


def select(objects):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
outer = cube("Body", (2, 4, 1.5))
inner = cube("Hidden interior", (1.8, 3.8, 1.3))
subdivision = inner.modifiers.new("High detail interior", "SUBSURF")
subdivision.levels = 4
bpy.context.view_layer.update()
trees, low, high = exterior.source_trees([outer])
baseline, origin = exterior.sample_envelope(trees, low, high, 0.08)
trees, low, high = exterior.source_trees([outer, inner])
with_interior, _ = exterior.sample_envelope(trees, low, high, 0.08)
assert np.array_equal(baseline, with_interior), "Hidden high-poly parts changed exterior"

# A single-sided roof is sampled without needing Solidify or reliable normals.
bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 1.5))
roof = bpy.context.object
roof.scale = (1.8, 3.8, 1)
bpy.context.view_layer.update()
trees, low, high = exterior.source_trees([outer, inner, roof])
grid, origin = exterior.sample_envelope(trees, low, high, 0.08)
assert origin.z + (np.argwhere(grid)[:, 2].max() + 1) * 0.08 >= 1.5

source_state = [(o, len(o.data.vertices), o.matrix_world.copy(), len(o.modifiers)) for o in (outer, inner, roof)]
exterior.VOXEL_SIZE_MM = 80
exterior.TARGET_TRIANGLES = 3000
select([outer, inner, roof])
proxy = exterior.main()
assert proxy["mirror_mode"] == "KEEP" and not proxy["ignore_mirrors"] and proxy["mirror_cells_removed"] == 0
exterior.retain_exterior_and_validate(proxy.data)
assert proxy.collision and proxy.get(exterior.GENERATED_TAG)
assert max(v.co.z for v in proxy.data.vertices) >= 1.4, "Thin roof lost"
for obj, count, matrix, modifiers in source_state:
    assert len(obj.data.vertices) == count and obj.matrix_world == matrix
    assert len(obj.modifiers) == modifiers, "Source modifiers changed"

# Check the final decimated surface against independent curved body vertices,
# including positions between the six-direction sampling rays.
bpy.ops.mesh.primitive_uv_sphere_add(segments=192, ring_count=96, location=(1.02, -1, 1.4))
body = bpy.context.object
body.scale = (0.93, 2.35, 0.75)
body.rotation_euler.z = 0.35
bpy.context.view_layer.update()
exterior.VOXEL_SIZE_MM = 40
exterior.TARGET_TRIANGLES = 12000
shell = exterior.main()
assert shell["surface_samples"] > 0 and shell["surface_outside_samples"] == 0
tree = BVHTree.FromPolygons([v.co for v in shell.data.vertices],
                            [p.vertices[:] for p in shell.data.polygons])
gaps = []
for vertex in body.data.vertices:
    point = body.matrix_world @ vertex.co
    near, normal, _, distance = tree.find_nearest(point)
    gaps.append(distance if (near - point).dot(normal) >= 0 else -distance)
assert min(gaps) > 0.003, min(gaps)

# Exercise the batch flag and interactive modes on actual decimated shells.
door = cube("Cabin", (1.68, 4.4, 1.5), (0, 0, .75))
wheels = [cube("Arch", (1.92, .72, .62), (0, y, .36)) for y in (-1.3, 1.3)]
mirrors = [cube("Mirror", (.30, .20, .16), (x, -.60, 1.04)) for x in (-.97, .97)]
parts = [door, *wheels, *mirrors]
bpy.context.view_layer.update()
select(parts)
folded = exterior.main(ignore_mirrors=True)
assert folded["mirror_mode"] == "FOLD" and folded["ignore_mirrors"]
assert folded["mirror_cells_removed"] > 0
exterior.retain_exterior_and_validate(folded.data)


def extent(obj, low, high):
    return max(v.co.x for v in obj.data.vertices if low < v.co.z < high)


assert abs(extent(folded, .96, 1.12) - extent(folded, .2, .6)) < .05
bpy.utils.register_class(exterior.CC_OT_exterior_collision)
try:
    for mode in ("REMOVE", "KEEP", "FOLD"):
        select(parts)
        assert bpy.ops.cc.exterior_collision(mirror_mode=mode) == {"FINISHED"}
        shell = bpy.context.object
        assert shell["mirror_mode"] == mode
        delta = extent(shell, .96, 1.12) - extent(folded, .96, 1.12)
        assert {"KEEP": delta > .08, "REMOVE": delta < -.06, "FOLD": abs(delta) < .005}[mode]
    select(parts)
    assert bpy.ops.cc.exterior_collision(ignore_mirrors=True) == {"FINISHED"}
    assert bpy.context.object["mirror_mode"] == "FOLD"
finally:
    bpy.utils.unregister_class(exterior.CC_OT_exterior_collision)
assert all(abs(abs(m.location.x) - .97) < 1e-6 and not m.modifiers for m in mirrors)
exterior.VOXEL_SIZE_MM = 80
exterior.TARGET_TRIANGLES = 3000

# Physical units produce the same envelope for metre and centimetre scenes.
bpy.context.scene.unit_settings.scale_length = 0.01
outer.scale *= 100
bpy.context.view_layer.update()
select([outer])
centimetre_proxy = exterior.main()
assert abs(centimetre_proxy.dimensions.x * 0.01 - 2) < 0.2
shared = proxy.users_collection
assert len(shared) == 1 and shared[0].get(exterior.GENERATED_TAG)
assert list(centimetre_proxy.users_collection) == list(shared), "Colliders not grouped"
other_scene = bpy.data.scenes.new("Other vehicle")
assert exterior.collision_collection(other_scene) != shared[0], "Collider collection leaks across scenes"
bpy.data.scenes.remove(other_scene)

# Reject oversized grids and leave source selection/data untouched.
exterior.MAX_GRID_CELLS = 1000
select([outer])
before_objects = len(bpy.data.objects)
try:
    exterior.main()
except RuntimeError as error:
    assert "Grid" in str(error)
else:
    raise AssertionError("Missing grid allocation guard")
assert len(bpy.data.objects) == before_objects
assert bpy.context.view_layer.objects.active == outer and outer.select_get()
print("EXTERIOR_CHECKS_PASSED", flush=True)
