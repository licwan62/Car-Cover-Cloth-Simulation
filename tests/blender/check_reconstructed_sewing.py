"""Background Blender integration check. Pass a reconstructed sewing SVG after --."""
from pathlib import Path
import math
import runpy
import sys
import xml.etree.ElementTree as ET

import bpy
from mathutils.bvhtree import BVHTree

root = Path(__file__).resolve().parents[2]
svg = Path(sys.argv[sys.argv.index("--")+1])
layers = {g.get("id"): g for g in ET.parse(svg).getroot()}
vehicle = None
if "--vehicle" in sys.argv:
    with bpy.data.libraries.load(str(root/"blender/cars/tesla.blend")) as (_, loaded):
        loaded.objects = ["Tesla Model 3"]
    vehicle, = loaded.objects
    bpy.context.collection.objects.link(vehicle)
    vehicle.location = (6, -3, 0.4)
    vehicle.rotation_euler.z += 0.45
    bpy.ops.object.select_all(action="DESELECT")
    vehicle.select_set(True)
    bpy.context.view_layer.objects.active = vehicle
obj = runpy.run_path(str(root/"scripts/blender/000_svg_to_cloth.py"))["run_workflow"](svg)
cloth = next(m for m in obj.modifiers if m.type == "CLOTH")
assert cloth.settings.use_sewing_springs
assert cloth.settings.rest_shape_key.name == "Flat pattern (1:1)"
assert cloth.settings.rest_shape_key.value == 0
mesh = obj.data
owners = {obj.vertex_groups[p.get("id")].index for p in layers["PANEL"]}
owner = []
for v in mesh.vertices:
    found = owners.intersection(g.group for g in v.groups)
    assert len(found) == 1
    owner.append(found.pop())
assert len(set(owner)) == obj["cloth_panel_count"] == len(layers["PANEL"])
firm = obj.vertex_groups["CC_FABRIC_FIRM"].index
assert cloth.settings.vertex_group_bending == "CC_FOAM_BEND"
assert cloth.settings.vertex_group_structural_stiffness == "CC_FOAM_TENSION"
assert cloth.settings.tension_stiffness_max == 200
assert cloth.settings.compression_stiffness == cloth.settings.compression_stiffness_max == 68
assert obj["cloth_firm_bending_final"] == 320
assert math.isclose(cloth.settings.mass, .30, abs_tol=1e-6)
assert math.isclose(cloth.settings.air_damping, 3.6, abs_tol=1e-6)
firm_owners = {obj.vertex_groups[p.get("id")].index for p in layers["PANEL"]
               if p.get("data-fabric") == "firm"}
assert len(firm_owners) == 5 + sum(p.get("id") in {"PANEL_STRIPUPPER2", "PANEL_STRIPLOWER2"}
                                   for p in layers["PANEL"])
assert all(any(g.group == firm for g in v.groups) == (owner[v.index] in firm_owners)
           for v in mesh.vertices)
springs = [tuple(e.vertices) for e in mesh.edges if e.is_loose]
assert len(springs) == obj["semantic_sewing_edges"] > 0
stitches = {i for edge in springs for i in edge}
bend = obj.vertex_groups["CC_FOAM_BEND"]
tension = obj.vertex_groups["CC_FOAM_TENSION"]
assert any(.16 < bend.weight(i) < .99 for i in range(len(owner)) if owner[i] in firm_owners)
assert any(math.isclose(bend.weight(i), .15, abs_tol=1e-6)
           for i in range(len(owner)) if owner[i] in firm_owners)
for i, panel in enumerate(owner):
    effective = 22 + 178 * tension.weight(i)
    if panel not in firm_owners:
        assert math.isclose(effective, 75, abs_tol=1e-4)
        assert all(g.group != bend.index for g in mesh.vertices[i].groups)
    elif i in stitches:
        assert bend.weight(i) == 1 and effective == 200
    else:
        assert math.isclose((bend.weight(i) - .15) / .85, tension.weight(i), abs_tol=1e-6)
assert all(owner[a] != owner[b] for a,b in springs)
assert all(len({owner[i] for i in face.vertices}) == 1 for face in mesh.polygons)
colors = []
for material in mesh.materials:
    nodes = material.node_tree.nodes
    preview = nodes.active
    assert preview.type == "TEX_IMAGE" and not preview.outputs[0].is_linked
    # A printed mark can put a stitch in the first atlas texel. Read the
    # underlying fabric for those faces, still checking plain seam backgrounds.
    if material.get("cc_marker_kind", "").startswith("deco_"):
        preview = nodes["CC Fabric Preview"]
    colors.append(tuple(preview.image.pixels[:3]))
    assert tuple(material.diffuse_color) == tuple(mesh.materials[0].diffuse_color)
for face in mesh.polygons:
    r, g, b = colors[face.material_index]
    if owner[face.vertices[0]] in firm_owners:
        assert r < g < b < 0.25, colors
    else:
        assert max(r, g, b) < 0.01, colors
# Seam textures must have exactly the same background as unmarked faces.
assert len(set(colors)) == 2, colors
# Check every stitch segment, including the narrow gussets and multipart caps.
edge_set = {frozenset(pair) for pair in springs}
groups = list(layers["SEAM"])
for a,b in zip(groups[::2],groups[1::2]):
    for endpoint in ("_A","_B"):
        ids = [obj.vertex_groups[p.get("id")+endpoint].index for p in (a,b)]
        pair = frozenset(v.index for v in mesh.vertices if any(g.group in ids for g in v.groups))
        assert pair in edge_set
scene = bpy.context.scene
assert obj["cloth_hem_ballast_vertices"] > 0
assert not any(o.field and o.field.type != "NONE" for o in scene.objects)
for f in range(scene.frame_start,scene.frame_end+1):
    scene.frame_set(f)
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    settings = evaluated.modifiers[cloth.name].settings
    base = 12 + 8 * min(1, max(0, (f - scene.frame_start - 2) / 3))
    assert math.isclose(settings.bending_stiffness, base, rel_tol=1e-5)
    assert math.isclose(settings.bending_stiffness_max, base * 16, rel_tol=1e-5)
    face = 75 - 53 * min(1, max(0, (f - scene.frame_start - 5) / 5))
    assert math.isclose(settings.tension_stiffness, face, rel_tol=1e-5)
    assert settings.tension_stiffness_max == 200
    result = evaluated.data
    assert all(math.isfinite(n) for v in result.vertices for n in v.co)
    if f in (scene.frame_start, scene.frame_start+9):
        lengths = [(result.vertices[a].co-result.vertices[b].co).length for a,b in springs]
        mean_mm = sum(lengths)*1000/len(lengths)
        print(f"frame {f}: mean gap {mean_mm:.2f} mm, max {max(lengths)*1000:.2f} mm")
        if f == scene.frame_start:
            initial = mean_mm
            assert max(v.co.z for v in result.vertices)-min(v.co.z for v in result.vertices)>0.8
            assert min(lengths)>0.08 and mean_mm>120
            # Every cut piece starts flat and at full scale in its own plane.
            import numpy as np
            paper = cloth.settings.rest_shape_key.data
            for group in owners:
                ids = [i for i,g in enumerate(owner) if g==group]
                xyz = np.array([result.vertices[i].co[:] for i in ids])
                uv = np.array([paper[i].co[:] for i in ids])
                assert np.linalg.svd(xyz-xyz.mean(axis=0),compute_uv=False)[-1]<1e-4
                assert np.allclose(np.linalg.norm(xyz-xyz[0],axis=1),
                                   np.linalg.norm(uv-uv[0],axis=1),atol=1e-5)
            if vehicle:
                assert obj["cloth_placement_vehicle"] == vehicle.name
                def surface(ob):
                    evaluated = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
                    return BVHTree.FromPolygons(
                        [evaluated.matrix_world @ v.co for v in evaluated.data.vertices],
                        [p.vertices[:] for p in evaluated.data.polygons])
                assert not surface(obj).overlap(surface(vehicle)), "frame 1 intersects the vehicle"
        else:
            assert mean_mm < min(initial,2)
print(f"Passed: {len(owners)} independent panels, {len(groups)//2} seam pairs, {len(springs)} springs")
