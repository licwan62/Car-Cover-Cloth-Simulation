"""Isolated single- and dual-fabric simulation for fit.py. No catalog or queue writes."""

import json
import runpy
import sys
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
AUTO = ROOT / "scripts/automation"
BLENDER = ROOT / "scripts/blender"
# The existing loader reads input.json from the directory following "--".
sys.path.insert(0, str(AUTO))
from simulate import OUT, append_car, job, require


def oxford(obj, cloth):
    settings = cloth.settings
    settings.vertex_group_bending = ""
    # Keep pressure on the stitches during the last few frames as the
    # elastic shortens. Increase the force cap, not the number of springs.
    setup = runpy.run_path(str(BLENDER / "003_cloth_setup.py"))
    configure = setup["configure_sewing_force_driver"]
    configure.__globals__.update(MAX_SEWING_FORCE=24.0, SEWING_FORCE_SUSTAIN=90.0)
    obj["cloth_sewing_status"] = configure(obj, cloth)
    obj["studio_fabric"] = "Oxford"
    print("Oxford", obj["cloth_sewing_status"], flush=True)


def main():
    car = append_car(job["model"])
    proxy = runpy.run_path(str(BLENDER / "200_collision_exterior.py"))["main"](
        mirror_mode=job.get("mirror_mode", "KEEP")
    )
    require(proxy["cc_source_vehicle"] == car, "Unexpected collision shell")
    from mathutils import Vector

    proxy["cc_axis_local"] = tuple(
        proxy.matrix_world.inverted_safe().to_3x3() @ Vector((0, 1, 0))
    )
    workflow = runpy.run_path(str(BLENDER / "000_svg_to_cloth.py"))
    edge = job.get("edge_mm", 50)
    if edge != 50:
        # Override the private workflow copy only. Keep mass per area stable.
        import base64
        import zlib

        sources = workflow["_EMBEDDED_SCRIPTS"]
        # Reconstructed panels have a separate lattice. Scale its interior
        # seeds only, keeping every original SVG stitch station fixed.
        import re

        key4 = "004_reconstructed_cloth.py"
        src = zlib.decompress(base64.b85decode(sources[key4])).decode()
        start = src.index("def _triangulate(ring):")
        end = src.index("    ring_ids =", start)
        grid = re.sub(
            r"\b(18|25|45|50)\b", lambda m: str(int(m[0]) * edge / 50), src[start:end]
        )
        src = (src[:start] + grid + src[end:]).replace(
            'obj["cloth_target_edge_mm"] = 50', f'obj["cloth_target_edge_mm"] = {edge}'
        )
        sources[key4] = base64.b85encode(zlib.compress(src.encode()))
        for file, key, value in [
            ("001_remesh.py", b"TARGET_EDGE_MM = 50.0", f"TARGET_EDGE_MM = {edge!r}"),
            (
                "003_cloth_setup.py",
                b"MASS_PER_VERTEX = 0.25",
                f"MASS_PER_VERTEX = {0.25 * (edge / 50) ** 2!r}",
            ),
        ]:
            raw = zlib.decompress(base64.b85decode(sources[file]))
            require(raw.count(key) == 1, "Unexpected workflow setting: " + file)
            sources[file] = base64.b85encode(
                zlib.compress(raw.replace(key, value.encode()))
            )
    obj = workflow["run_workflow"](
        Path(job["pattern"]["file"]), vehicle_only=True,
        front_mode="MODEL" if job.get("reverse") else "AUTO",
        firm_bending_factor=job["pattern"].get("eva_bend"),
    )
    require(obj.get("cc_vehicle") == proxy, "Wrong vehicle target")
    colliders = [
        o
        for o in bpy.context.scene.objects
        if any(m.type == "COLLISION" for m in o.modifiers)
    ]
    require(colliders == [proxy], "Expected only the smoothed exterior collider")
    cloth = next(m for m in obj.modifiers if m.type == "CLOTH")
    require(obj.get("cloth_target_edge_mm") == edge, "Incorrect simulation resolution")
    pool = cloth.collision_settings.collection
    require(
        cloth.collision_settings.use_collision
        and (not pool or proxy.name in pool.all_objects),
        "Incorrect collision group",
    )
    crisp = job.get("drape") == "crisp"
    if crisp:
        settings = cloth.settings
        soft = obj.vertex_groups.new(name="Studio Oxford")
        foam = (
            obj.vertex_groups.get("CC_FABRIC_FIRM")
            if job["pattern"].get("fabrics")
            else None
        )
        ids = [
            v.index
            for v in obj.data.vertices
            if not foam
            or not any(g.group == foam.index and g.weight > 0.5 for g in v.groups)
        ]
        require(len(ids) > 0, "Missing Oxford panels")
        soft.add(ids, 1.0, "REPLACE")
        settings.vertex_group_shear_stiffness = soft.name
        settings.shear_stiffness_max = 125
    if job["pattern"].get("fabrics"):
        # Keep the seam-to-face falloff generated during the free drape.
        require(
            cloth.settings.vertex_group_bending == "CC_FOAM_BEND",
            "EVA bending group missing",
        )
        obj["studio_fabric"] = "EVA + Oxford"
        obj["studio_panels"] = json.dumps(job["pattern"]["fabrics"])
        factor = job["pattern"]["eva_bend"]
        setup = runpy.run_path(str(BLENDER / "003_cloth_setup.py"))
        bend = setup["configure_bending_stiffness_driver"]
        if crisp:
            # Keep the absolute foam bending schedule unchanged.
            bend.__globals__.update(
                BENDING_STIFFNESS=32.0, BENDING_STIFFNESS_DURING_SEWING=19.2
            )
        bend.__globals__["FIRM_FABRIC_BENDING_FACTOR"] = factor / (1.6 if crisp else 1)
        obj["studio_bending"] = bend(obj, cloth)
        obj["studio_eva_bend"] = factor
        print("HAIL", obj["studio_panels"], obj.get("cloth_sewing_status"), flush=True)
    else:
        oxford(obj, cloth)
        if crisp:
            setup = runpy.run_path(str(BLENDER / "003_cloth_setup.py"))
            bend = setup["configure_bending_stiffness_driver"]
            bend.__globals__.update(
                BENDING_STIFFNESS=32.0, BENDING_STIFFNESS_DURING_SEWING=19.2
            )
            bend(obj, cloth)
            cloth.settings.vertex_group_bending = ""
    scene = bpy.context.scene
    cache = cloth.point_cache
    bpy.context.view_layer.objects.active = obj
    scene.frame_set(cache.frame_start)
    with bpy.context.temp_override(point_cache=cache, object=obj, active_object=obj):
        bpy.ops.ptcache.bake(bake=True)
    require(cache.is_baked, "No cloth cache")
    scene.frame_set(cache.frame_end)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    v = np.array([ev.matrix_world @ x.co for x in ev.data.vertices])
    require(
        np.isfinite(v).all() and np.ptp(v, axis=0).max() < 30, "Invalid solver output"
    )
    hems = {}
    for name in ["TOP_FRONT", "TOP_REAR", "LEFT", "RIGHT"]:
        group = obj.vertex_groups.get("HEM_" + name)
        if group:
            ids = [
                x.index
                for x in ev.data.vertices
                if any(g.group == group.index and g.weight > 0.1 for g in x.groups)
            ]
            if ids:
                hems[name] = round(float(np.median(v[ids, 2])) * 1000)
    metrics = {
        "drape": job.get("drape", "soft"),
        "shear_oxford": cloth.settings.shear_stiffness_max
        if crisp
        else cloth.settings.shear_stiffness,
        "bend_oxford": cloth.settings.bending_stiffness,
        "edge_mm": edge,
        "solver_vertices": len(v),
        "vertex_mass": cloth.settings.mass,
        "frame": cache.frame_end,
        "hem": hems,
        "proxy": proxy.name,
        "pin": cloth.settings.pin_stiffness,
        "mirror_mode": proxy["mirror_mode"],
        "mirror_cells": proxy["mirror_cells_removed"],
        "sewing": obj["cloth_sewing_status"],
    }
    if job["pattern"].get("fabrics"):
        base = cloth.settings.bending_stiffness
        firm = cloth.settings.bending_stiffness_max
        require(abs(firm - factor * 20) < 0.001, "EVA bending limit not applied")
        metrics["bending"] = {"oxford": base, "eva": firm, "factor": firm / base}
    (OUT / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf8"
    )
    path = str(OUT / "result.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, compress=True)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
    require(
        any(
            m.type == "CLOTH" and m.point_cache.is_baked
            for o in bpy.context.scene.objects
            for m in o.modifiers
        ),
        "Saved cache missing",
    )
    print("Verified simulation", metrics, flush=True)


if __name__ == "__main__":
    main()
