"""Apply a self-contained 15-frame sew and drape car-cover preset.

Usage in Blender:
1. Open the Scripting workspace and create a new Text block.
2. Paste this entire file into the Text Editor.
3. Select one or more 50 mm cloth mesh objects in Object Mode.
4. Clear any old Cloth bake, run Script, confirm the settings dialog (e.g.
   固定车顶顶点), then simulate frames 1 through 15 (or Scene Start through
   Scene Start + 14). Errors are reported in Blender's status bar.
5. Start with non-intersecting panels. Self-collision is active from the start;
   four elastic bands contract while soft springs draw the perimeter down.
   Replay sequentially from Scene Start after clearing the cache; rerun this
   script to resample if the cloth or collision geometry changes.

This file deliberately has no project imports and reads no JSON, so saving it
inside a .blend file is enough to reproduce the preset.
"""

import re
import heapq
from array import array
from contextlib import contextmanager
import math

import bpy
from mathutils import Vector


# ============================================================
# EMBEDDED PRESET: CarCover_15F_V38_FrontWrap
# Assumptions:
# - 1 Blender Unit = 1 metre
# - Average cloth mesh edge length is approximately 50 mm
# - Four localized elastic bands, gravity-loaded hems and a temporary roof grip
# ============================================================

PRESET_NAME = "CarCover_15F_V38_FrontWrap"
MATERIAL_PRESET_NAME = "Car Cover Structured Oxford (uncalibrated)"
FOAM_PRESET_NAME = "Car Cover EUV foam + Oxford (uncalibrated)"
MESH_EDGE_TARGET_MM = 50.0
SIMULATION_END_OFFSET = 14

# V31 compresses the former 50-frame V29 schedule into 15 frames. Each frame
# advances 10/3 as much cloth time with proportionally more substeps, so the
# solver step size and total solve time per drape match V29.
QUALITY_STEPS = 68
GUIDED_STEPS = 52
PREVIEW_STEPS = 34
OPEN_MIRROR_STEPS = 80
LEVEL_WEIGHT = 0.45
TIME_SCALE = 50.0 / 15.0
MASS_PER_VERTEX = 0.25
AIR_DAMPING = 3.0

# A structured 210D-style cover should hold its broad panels rather than read
# as a soft drape: increase in-plane resistance modestly and make bending the
# dominant change.  The initial value remains lower for a stable sew-in.
TENSION_STIFFNESS = 75.0
COMPRESSION_STIFFNESS = 68.0
SHEAR_STIFFNESS = 65.0
BENDING_STIFFNESS = 20.0
BENDING_STIFFNESS_DURING_SEWING = 12.0
# Only the grey panels carry the stiffer laminate. Keep the soft skirt's
# compression and bend so it can gather independently below the binding.
FIRM_GROUP = "CC_FABRIC_FIRM"
FIRM_FABRIC_BENDING_FACTOR = 16.0
FIRM_TENSION_STIFFNESS = 200.0
FOAM_BEND_GROUP = "CC_FOAM_BEND"
FOAM_TENSION_GROUP = "CC_FOAM_TENSION"
FOAM_EDGE_BAND_MM = 200.0
FOAM_FACE_BEND_WEIGHT = 0.15
FOAM_FACE_TENSION = 22.0
# Cloth uses one particle mass for the entire sewn object. The mass vertex
# group is for pinning. Keep the Oxford-only preset and fine-grid scaling.
FOAM_COVER_MASS_FACTOR = 1.2
# Blender shares bend damping across the object. The Oxford-only value
# causes short-wave oscillations on the stiff panels at 34 steps.
FOAM_COVER_BENDING_DAMPING = 0.6
# Slow the initial drop before the bumper springs engage. Scale with particle
# mass so the lighter 35 mm studio mesh keeps the baseline air damping.
FOAM_AIR_DAMPING_PER_KG = 12.0
FOAM_PREVIEW_AIR_DAMPING_PER_KG = 14.0  # Larger solver steps need more damping.
BENDING_RECOVERY_START = 2
BENDING_RECOVERY_END = 5
BENDING_MODEL = "ANGULAR"

TENSION_DAMPING = 10.0
COMPRESSION_DAMPING = 10.0
SHEAR_DAMPING = 10.0
BENDING_DAMPING = 3.0

ENABLE_SEWING = True
SEWING_FORCE_START = 4.0
MAX_SEWING_FORCE = 12.0
SEWING_FORCE_SUSTAIN = 6.0
# Close long panel-to-roof springs before they catch on the vehicle, then
# keep enough tension to resist the perimeter shrink through the last frame.
REINFORCED_SEWING_CLOSE = 32.0
REINFORCED_SEWING_SUSTAIN = 64.0
SEWING_RAMP_START = 0
SEWING_RAMP_END = 5
SEWING_RELEASE_START = 7
SEWING_RELEASE_END = 10
SEWING_GRAVITY_FACTOR = 0.65
GRAVITY_RAMP_START = 0
GRAVITY_RAMP_END = 5

ENABLE_OBJECT_COLLISION = True
COLLISION_QUALITY = 8
OBJECT_COLLISION_DISTANCE_MM = 10.0
# V31 raises both friction terms so the cover grips the vehicle instead of
# sliding along it while it settles.
OBJECT_COLLISION_FRICTION = 12.0
COLLIDER_SURFACE_FRICTION = 18.0
COLLISION_PROXY_TAG = "car_cover_generated_collision_proxy"

ENABLE_SELF_COLLISION = True
SELF_COLLISION_START = 0
SELF_COLLISION_DISTANCE_MM = 2.5
SELF_COLLISION_FRICTION = 0.2

PIN_GROUP_NAME = "PIN_ROOF"
PIN_STIFFNESS = 0.85
PIN_VERTEX_WEIGHT = 0.85
# Keep the automatic grip below full pin weight. The hem shares the pin
# stiffness driver, so soften only the roof vertices, not the whole garment.
ROOF_CONTACT_WEIGHT = 0.75
ROOF_CONTACT_MAX_DROP = 0.35  # initial clearance 0.20 m plus 0.15 m of roof curvature
ROOF_SETTLE_FRAMES = 3
ROOF_CONTACT_FINAL_STIFFNESS = 0.65
ROOF_FRONT_PULL_MM = 35.0  # maximum forward travel for a rear-heavy cover
# For a short centre panel with much more cloth hanging at the rear, feed
# some of that length forward during placement, before the hem takes load.
FRONT_WRAP_GRIP_MM = 145.0
FRONT_WRAP_GRIP_WEIGHT = 0.925
# Master switch for the temporary PIN_ROOF soft anchor on the TOP panel (on by
# default in V31). False leaves every roof vertex free: no PIN_ROOF group is
# created and the Cloth pin group/stiffness driver is cleared.
ENABLE_ROOF_PIN_DURING_SIMULATION = True
AUTO_CREATE_ROOF_PIN = True
AUTO_ROOF_PIN_VERTEX_COUNT = 24
ROOF_PIN_HOLD_END = 8
ROOF_PIN_RELEASE_END = 13

SHADE_SMOOTH = True
ENABLE_DISPLAY_SUBSURF = True

# Seam preview. As with 100_marks.py, semantic seam groups are drawn by
# the shared CC mark overlay scheme: a straight band of SEAM_MARK_WIDTH_MM on
# each side of the seam that follows Cloth deformation, also visible in Solid
# view with Color = Texture. It adds no solve geometry or constraints.
ENABLE_SEAM_TEXTURE = True
SEAM_MARK_WIDTH_MM = 12.0
SEAM_FACE_PROPERTY = "cc_seam_marker_faces"
BASE_MATERIAL_NAME = "CC Cloth Base"
FABRIC_COLOR = (0.035, 0.055, 0.085, 1.0)
SEAM_COLOR = (1.0, 0.12, 0.015, 1.0)
FABRIC_ROUGHNESS = 0.62

# A post-Weld Catmull-Clark modifier must rebuild its topology whenever seam
# vertices cross the Weld threshold. Keep it out of viewport playback so frame
# 19 does not appear to freeze the timeline at frame 18. Render evaluation
# remains enabled, and the modifier can still be enabled manually for a settled
# frame preview.
DISPLAY_SUBSURF_IN_VIEWPORT = False
DISPLAY_SUBSURF_LEVELS = 1
DISPLAY_SUBSURF_RENDER_LEVELS = 2

# Smooth elastic contraction between frames 7 and 12, then hold through frame 15.
ENABLE_HEM_SHRINK = True
HEM_SHRINK_GROUP_NAME = "CC_HEM_SHRINK"
HEM_SHRINK_FRONT_GROUP = "HEM_TOP_FRONT"
HEM_SHRINK_REAR_GROUP = "HEM_TOP_REAR"
HEM_SHRINK_START_OFFSET = 6
HEM_SHRINK_END_OFFSET = 11
HEM_SHRINK_FRONT_FACTOR = 0.32
HEM_SHRINK_REAR_FACTOR = 0.32
HEM_SHRINK_SIDE_FACTOR = 0.14
PERIMETER_GROUPS = ("HEM_TOP_FRONT", "HEM_TOP_REAR", "HEM_LEFT", "HEM_RIGHT")
HEM_SHRINK_BAND_WIDTH_MM = 150.0

# Legacy front/rear fitting guide, disabled in V27 so the hem settles freely.
# Keep its parameters and cleanup routines to deactivate existing V26 drivers.
ENABLE_HEM_DRAG = False
ENABLE_REAR_DRAG = False  # Legacy force-field implementation stays disabled.
FRONT_DRAG_GROUP_NAME = "HEM_FRONT"
REAR_DRAG_GROUP_NAME = "HEM_REAR"
HEM_DRAG_GROUP_NAMES = (FRONT_DRAG_GROUP_NAME, REAR_DRAG_GROUP_NAME)
# V16/V24 generated names are retained so V27 can remove their stale Pin,
# trajectory-key and force-field data when the script is rerun.
REAR_DRAG_PIN_GROUP_NAME = "CC_HEM_PIN"
REAR_DRAG_WEIGHT_GROUP_NAME = "CC_HEM_PULL"
REAR_DRAG_MIX_MODIFIER_NAME = "CC Hem Pull"
ROOF_PIN_RELEASE_MIX_MODIFIER_NAME = "CC Roof Pin Release"
REAR_DRAG_SHAPE_KEY_NAME = "CC_REAR_DRAG_TARGET"
HEM_LEVEL_SHAPE_KEY_NAME = "CC_HEM_LEVEL_TRIM"
HEM_CAPTURE_SHAPE_KEY_NAME = "CC_HEM_GRAB_FRAME18"
HEM_TRAJECTORY_SHAPE_KEY_PREFIX = "CC_HEM_FREE_F"
REAR_DRAG_DISTANCE_MM = 250.0
REAR_DRAG_OUTWARD_MM = 0.0
REAR_DRAG_LEVEL_TO_LOWEST = True
REAR_DRAG_PIN_STIFFNESS = 1.0
REAR_DRAG_VERTEX_WEIGHT = 1.0
REAR_DRAG_SUSTAIN_FACTOR = 1.0
REAR_DRAG_SUSTAIN_PIN_FACTOR = 0.0
REAR_DRAG_RELEASE_VERTEX_WEIGHT = 0.005
MAX_SAFE_REAR_DRAG_DISTANCE_MM = 500.0
MAX_SAFE_REAR_DRAG_OUTWARD_MM = 300.0

HEM_TENSION_DISTANCE_MM = 50.0
HEM_LEVELING_BIAS_MM = 30.0
HEM_FRONT_TENSION_DISTANCE_MM = 80.0
HEM_REAR_TENSION_DISTANCE_MM = 20.0
MAX_SAFE_HEM_TENSION_DISTANCE_MM = 80.0

HEM_DOWN_OBJECT_PREFIX = "CC_HEM_DOWN_"
HEM_DOWN_FIELD_COUNT_PER_GROUP = 3
HEM_DOWN_STRENGTH = 160.0
HEM_DOWN_EARLY_STRENGTH = 45.0
HEM_DOWN_SUSTAIN_STRENGTH = 25.0
HEM_DOWN_HEIGHT_MM = 200.0
HEM_DOWN_MIN_DISTANCE_MM = 350.0
HEM_DOWN_MAX_DISTANCE_MM = 900.0
HEM_DOWN_FALLOFF_POWER = 0.5
# 0.08 horizontal for every 1.0 downward: about 99.7% of the normalized
# direction remains vertical, while the small front/rear component aids slide.
HEM_SLIDE_HORIZONTAL_FACTOR = 0.08

HEM_DRAG_START = 5
HEM_DRAG_END = 12
HEM_LEVEL_START = 9
HEM_LEVEL_END = 13
HEM_DRAG_SETTLE_END = 14
HEM_EQUAL_HEIGHT_TOLERANCE_MM = 20.0
ENABLE_HEM_HEIGHT_FEEDBACK = False
HEM_HEIGHT_FEEDBACK_GAIN = 0.5
MAX_HEM_FRONT_EXTRA_MM = 250.0
HEM_FEEDBACK_SHAPE_KEY_NAME = "CC_HEM_FRONT_HEIGHT_CORRECTION"

# Names from V7/V8 are retained only so rerunning V9 can stop and hide the old
# generated rear Wind fields rather than allowing both guides to act at once.
LEGACY_REAR_PULL_OBJECT_PREFIX = "CC_REAR_PULL_"

# V27 keeps the old TOP directional guide disabled. Cleanup paths make rerunning
# the script deactivate stale fields already stored in the .blend file.
# script disable old V7/V8
# TOP Wind objects already stored in the .blend file.
ENABLE_TOP_DOWN_GUIDE = False
TOP_DOWN_OBJECT_PREFIX = "CC_TOP_DOWN_"
TOP_PANEL_GROUP_NAMES = ("PANEL_TOP", "TOP")
TOP_DOWN_HEIGHT_MM = 450.0
TOP_DOWN_STRENGTH = 120.0
TOP_DOWN_MIN_DISTANCE_MM = 150.0
TOP_DOWN_MAX_DISTANCE_MM = 1300.0
TOP_DOWN_FALLOFF_POWER = 0.5
TOP_DOWN_RAMP_END = 1
TOP_DOWN_HOLD_END = 2
TOP_DOWN_RELEASE_END = 3

# Legacy staged expansion parameters are retained for deterministic cleanup and
# easy comparison, but V27 keeps this entire expansion guide disabled.
ENABLE_STAGED_EXPANSION = False
REQUIRE_PIN_FOR_EXPANSION = True
EXPANSION_CENTER_OBJECT_NAME = "COVER_AIR_CENTER"
EXPANSION_OBJECT_PREFIX = "CC_EXPAND_"
EXPANSION_FIELD_COUNT = 5
EXPANSION_AXIS_SPREAD = 0.42
EXPANSION_FORCE_ABOVE_TOP_MM = 300.0
# Five fields overlap, so a high per-field peak can overpower sewing springs and
# reopen seams. Use a gentler peak and turn every field off before HEM fitting.
EXPANSION_STRENGTH = 1.5
EXPANSION_SUSTAIN_STRENGTH = 0.6
EXPANSION_MIN_DISTANCE_MM = 250.0
EXPANSION_MAX_DISTANCE_MM = 1600.0
EXPANSION_FALLOFF_POWER = 1.0

# Stage offsets are relative to Scene Start.
EXPANSION_RAMP_START = 8
EXPANSION_RAMP_END = 11
EXPANSION_HOLD_END = 13
EXPANSION_SUSTAIN_START = 14
EXPANSION_RELEASE_START = 14
EXPANSION_RELEASE_END = 14

# Legacy Wind timing retained only for cleaning up older generated fields.
REAR_DRAG_START = 5
REAR_DRAG_RAMP_START = 7
REAR_DRAG_RAMP_END = 10
REAR_DRAG_HOLD_END = 12
REAR_DRAG_RELEASE_END = 14
REAR_DRAG_SUSTAIN_END = 14

# Print one compact line per evaluated frame so the active guide forces can be
# checked in Blender's System Console while playing or baking the simulation.
ENABLE_FORCE_STAGE_LOG = False

# Base-mesh seam length diagnostics.  Semantic groups are paired by their
# shared Sxxx identifier (for example S001_TOP <-> S001_LEFT).  Lengths are
# measured from connected mesh edges in world space before simulation, so
# loose sewing connector edges do not inflate either seam path.  The old names
# are retained only for meshes made before the semantic-SVG workflow.
SEMANTIC_SEAM_GROUP = re.compile(r"^(S\d{3,})_([A-Z][A-Z0-9]*)$")
LEGACY_SEAM_LENGTH_COMPARE_PAIRS = (
    ("SEAM_TOP_LEFT", "SEAM_LEFT_TOP"),
    ("SEAM_TOP_RIGHT", "SEAM_RIGHT_TOP"),
)
SEAM_LENGTH_WARN_PERCENT = 10.0

ENABLE_POST_CLOTH_SEAM_WELD = True
SEAM_WELD_MODIFIER_NAME = "CC Post-Cloth Seam Weld"
SEAM_WELD_GROUP_NAME = "CC_SEAM_WELD"
SEAM_WELD_DISTANCE_MM = 6.0
REINFORCED_WELD_DISTANCE_MM = 50.0  # one mesh interval, only along sewing edges
SEAM_WELD_ENABLE_OFFSET = 11
ABORT_ON_SEWING_HUBS = True
MAX_SEWING_CONNECTORS_PER_VERTEX = 2


def collision_proxy_reason(obj):
    """Explain why a selected mesh is a collider rather than cloth."""

    if obj.get(COLLISION_PROXY_TAG, False):
        return f"has generated-proxy tag '{COLLISION_PROXY_TAG}'"

    if any(modifier.type == "COLLISION" for modifier in obj.modifiers):
        return "has a Collision modifier"

    return None


def selected_cloth_meshes(candidates=None):
    """Return selected cloth candidates while rejecting collision proxies."""

    cloth_objects = []
    rejected = []
    for obj in (bpy.context.selected_objects if candidates is None else candidates):
        if obj.type != "MESH":
            continue
        reason = collision_proxy_reason(obj)
        if reason is None:
            cloth_objects.append(obj)
        else:
            rejected.append((obj, reason))
    return cloth_objects, rejected


def placement_vehicle(obj):
    scene = bpy.context.scene
    target = obj.get("cc_vehicle")
    if target and scene.objects.get(target.name) == target:
        return target
    return scene.objects.get(obj.get("cloth_placement_vehicle", ""))


def resolve_collision_scope(cover=None):
    """Restrict a fitted cover to its own vehicle without disabling other cars."""

    scene = bpy.context.scene
    colliders = [
        obj
        for obj in scene.objects
        if obj.type == "MESH"
        and any(modifier.type == "COLLISION" for modifier in obj.modifiers)
    ]
    if cover and cover.get("cc_vehicle_only", True):
        target = placement_vehicle(cover)
        if target in colliders:
            for collection in target.users_collection:
                if (collection.get("cc_single_collider") and len(collection.objects) == 1
                        and not collection.children and collection in tuple(scene.collection.children)):
                    break
            else:
                collection = bpy.data.collections.new("CC Fit · " + target.name)
                collection["cc_single_collider"] = True
                scene.collection.children.link(collection)
                collection.objects.link(target)
            return collection, [target], "vehicle: " + target.name
    scope = f"all Collision objects in current scene '{scene.name}'"
    return None, colliders, scope


def get_or_create_cloth_modifier(obj):
    """Return the first Cloth modifier, creating one when necessary."""

    for modifier in obj.modifiers:
        if modifier.type == "CLOTH":
            return modifier

    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj.modifiers.new(name="Car Cover Cloth", type="CLOTH")


def get_or_create_display_subsurf(obj):
    """Create a post-Cloth subdivision modifier used only for presentation."""

    modifier_name = "CC Display Smooth"
    modifier = obj.modifiers.get(modifier_name)
    if modifier is not None and modifier.type != "SUBSURF":
        modifier = None
    if modifier is None:
        modifier = obj.modifiers.new(name=modifier_name, type="SUBSURF")

    modifier.subdivision_type = "CATMULL_CLARK"
    modifier.levels = DISPLAY_SUBSURF_LEVELS
    modifier.render_levels = DISPLAY_SUBSURF_RENDER_LEVELS
    modifier.show_viewport = DISPLAY_SUBSURF_IN_VIEWPORT
    modifier.show_render = True

    # The display modifier must evaluate after Cloth/Weld and must never affect
    # the physical solve. Fit analysis should inspect the mesh before it.
    current_index = obj.modifiers.find(modifier.name)
    last_index = len(obj.modifiers) - 1
    if current_index != last_index:
        obj.modifiers.move(current_index, last_index)
    return modifier


# >>> CC MARK OVERLAY >>>
# Shared mark scheme. Keep this block identical in 100_marks.py,
# 101_reflective_strips.py and 003_cloth_setup.py so each script still runs
# on its own from Blender's Text Editor.
#
# A mark is a FLOAT2 face-corner attribute ``cc_mark_<kind>`` holding each
# corner's normalized position inside the mark's box (|u|, |v| < 1) plus a
# color and a shape stored in the object's ``cc_mark_colors`` and
# ``cc_mark_shapes`` properties. Shapes:
# * ``rect`` (default): the whole box, ``max(|u|, |v|) < 1``;
# * ``half_ellipse``: straight edge on v = -1, apex on v = 1,
#   ``v > -1 and u^2 + ((v + 1) / 2)^2 < 1``.
# * ``triangle``: centroid at (0, 0), corners (0, 1), (+/-1, -1/2).
#   A positive inner scale cuts out a concentric, similar triangle.
# mark_rebuild() derives everything else from those attributes, so any script
# can rebuild without losing the marks written by another:
# * faces touching a mark's box receive a copy of their base material whose
#   Base Color is overlaid by a per-pixel shape test for every mark, giving
#   exact edges that follow the Cloth deformation;
# * Solid view cannot run shader nodes, so each overlay material also holds an
#   unlinked, active Image Texture (Closest) whose centre texels draw the mark
#   shape, sampled through the active ``cc_mark_uv`` UV map.
# No geometry, mass, collision, constraints or modifiers are added.
MARK_ATTRIBUTE_PREFIX = "cc_mark_"
MARK_COLORS_PROPERTY = "cc_mark_colors"
MARK_SHAPES_PROPERTY = "cc_mark_shapes"
MARK_SHAPE_RECT = "rect"
MARK_SHAPE_HALF_ELLIPSE = "half_ellipse"
MARK_SHAPE_TRIANGLE = "triangle"
MARK_SHAPE_SEMICIRCLE = "semicircle"
MARK_INNER_SCALE_PREFIX = "cc_mark_inner_scale_"
# Rounded buckle outline with straight legs extending 2/3 radius to the hem.
MARK_SHAPE_BUCKLE = "buckle"
BUCKLE_INNER_RADIUS = 0.84
BUCKLE_BOTTOM = -2.0 / 3.0
# Solid-image texels from the centre to the edge of the mark box: a rect needs
# only 2x2 texels for exact edges, a curve needs more to look smooth.
MARK_SOLID_HALF_TEXELS = {
    MARK_SHAPE_RECT: 1, MARK_SHAPE_HALF_ELLIPSE: 16, MARK_SHAPE_BUCKLE: 24,
    MARK_SHAPE_TRIANGLE: 64, MARK_SHAPE_SEMICIRCLE: 48,
}
MARK_OVERLAY_BASE_PROPERTY = "cc_marker_base_material"
MARK_OVERLAY_KIND_PROPERTY = "cc_marker_kind"
MARK_SOLID_UV_LAYER = "cc_mark_uv"
MARK_SOLID_TEXTURE_SIZE = 64
MARK_OUTSIDE = 1.0e3
MARK_BASE_MATERIAL = "CC Cloth Base"
MARK_DEFAULT_BASE_COLOR = (0.18, 0.22, 0.28, 1.0)
# Per-face marker materials and slot properties written by earlier versions.
MARK_LEGACY_MATERIALS = {
    "CC Mirror Position Mark",
    "CC Charge Port Position Mark",
    "CC Door Position Mark",
    "CC Plate Opening Mockup",
    "CC Seam Color Mark",
    "CC Quick Fit Seam Preview",
}
MARK_LEGACY_PROPERTIES = (
    "cc_mirror_marker_material_slot",
    "cc_door_marker_material_slot",
    "cc_plates_material_slot",
    "cc_seam_marker_material_slot",
)


def _mark_settings_file(key):
    from pathlib import Path
    directory = bpy.utils.user_resource("CONFIG", path="car_cover_marks")
    if not directory:
        raise OSError("找不到 Blender 用户配置目录")
    return Path(directory) / (key + ".json")


def mark_last_config(key, fallback):
    """Per-tool dialog defaults survive changing the active cloth or .blend."""
    import json
    try:
        saved = json.loads(_mark_settings_file(key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    if not isinstance(saved, dict) or saved.get("front_axis") not in ("-X", "+X", "-Y", "+Y"):
        return fallback
    if any(not isinstance(v, dict) for k, v in saved.items() if k != "front_axis"):
        return fallback
    return saved


def mark_remember_config(operator, key, config):
    """Commit settings once, after at least one successful application."""
    import json
    import os
    try:
        path = _mark_settings_file(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{os.getpid()}.tmp")
        try:
            temp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    except OSError as error:
        operator.report({"WARNING"}, f"标记已应用，无法保存下次默认值：{error}")


def mark_write(obj, kind, values, color, shape=MARK_SHAPE_RECT, *, inner_scale=0.0):
    """Store one mark: flat (u, v) pairs per face corner, RGBA color, shape."""
    if shape not in MARK_SOLID_HALF_TEXELS:
        raise ValueError(f"未知标记形状：{shape}")
    if not 0.0 <= inner_scale < 1.0:
        raise ValueError("标记内外边长比必须大于等于 0 且小于 1。")
    mesh = obj.data
    name = MARK_ATTRIBUTE_PREFIX + kind
    attribute = mesh.attributes.get(name)
    if attribute is not None and (
        attribute.domain != "CORNER" or attribute.data_type != "FLOAT2"
    ):
        mesh.attributes.remove(attribute)
        attribute = None
    if attribute is None:
        attribute = mesh.attributes.new(name, "FLOAT2", "CORNER")
    attribute.data.foreach_set("vector", values)
    colors = _mark_colors(obj)
    colors[kind] = [float(value) for value in color]
    obj[MARK_COLORS_PROPERTY] = colors
    shapes = _mark_shapes(obj)
    shapes[kind] = shape
    obj[MARK_SHAPES_PROPERTY] = shapes
    key = MARK_INNER_SCALE_PREFIX + kind
    if inner_scale:
        obj[key] = float(inner_scale)
    elif key in obj:
        del obj[key]


def mark_remove(obj, kind):
    key = MARK_INNER_SCALE_PREFIX + kind
    if key in obj:
        del obj[key]
    attribute = obj.data.attributes.get(MARK_ATTRIBUTE_PREFIX + kind)
    if attribute is not None:
        obj.data.attributes.remove(attribute)
    colors = _mark_colors(obj)
    if colors.pop(kind, None) is not None:
        obj[MARK_COLORS_PROPERTY] = colors
    shapes = _mark_shapes(obj)
    if shapes.pop(kind, None) is not None:
        obj[MARK_SHAPES_PROPERTY] = shapes


def mark_touches(values, loop_indices):
    """True when the corner coordinates' bounding box meets the mark box."""
    us = [values[index * 2] for index in loop_indices]
    vs = [values[index * 2 + 1] for index in loop_indices]
    return min(us) <= 1.0 and max(us) >= -1.0 and min(vs) <= 1.0 and max(vs) >= -1.0


def mark_inside(u, v, shape, inner_scale=0.0):
    """Python twin of the shader test for one normalized point."""
    if shape == MARK_SHAPE_SEMICIRCLE:
        r2 = u*u + v*v
        return v >= 0 and r2 < 1 and (r2 > inner_scale**2 or v < (1-inner_scale)*0.5)
    if shape == MARK_SHAPE_HALF_ELLIPSE:
        return v > -1.0 and u * u + ((v + 1.0) * 0.5) ** 2 < 1.0
    if shape == MARK_SHAPE_BUCKLE:
        return v >= BUCKLE_BOTTOM and BUCKLE_INNER_RADIUS ** 2 < u*u + max(v, 0.0)**2 < 1.0
    if shape == MARK_SHAPE_TRIANGLE:
        extent = max(1.5 * abs(u) + v, -2.0 * v)
        return inner_scale <= extent < 1.0
    return max(abs(u), abs(v)) < 1.0


def mark_rebuild(obj):
    """Reassign overlay materials and the Solid-view UV map from all marks.

    Returns {polygon index: kind shown in Solid view}.
    """
    mesh = obj.data
    kinds = _mark_kinds(obj)
    shapes = _mark_shapes(obj)
    overlay_slots = {
        index for index, material in enumerate(mesh.materials)
        if material is not None and (
            MARK_OVERLAY_BASE_PROPERTY in material
            or material.name in MARK_LEGACY_MATERIALS
        )
    }
    fallback_slot = _mark_base_slot(obj, overlay_slots)
    # Return faces of earlier runs to their base material; legacy per-face
    # marker materials go to the fallback slot.
    restore = {}
    for slot in overlay_slots:
        base_name = mesh.materials[slot].get(MARK_OVERLAY_BASE_PROPERTY)
        base = bpy.data.materials.get(base_name) if base_name else None
        restore[slot] = _mark_material_slot(obj, base) if base else fallback_slot
    for polygon in mesh.polygons:
        if polygon.material_index in restore:
            polygon.material_index = restore[polygon.material_index]
    for name in MARK_LEGACY_PROPERTIES:
        if name in obj:
            del obj[name]

    coordinates = {}
    for kind in kinds:
        values = [0.0] * (len(mesh.loops) * 2)
        mesh.attributes[MARK_ATTRIBUTE_PREFIX + kind].data.foreach_get("vector", values)
        coordinates[kind] = values
    solid_uv = [0.0] * (len(mesh.loops) * 2)
    overlays = {}
    marked = {}
    deco_faces = {}
    for polygon in mesh.polygons:
        loop_indices = polygon.loop_indices
        # A face touching several marks shows the first one in Solid view;
        # rendering shows all of them.
        kind = next(
            (kind for kind, values in coordinates.items()
             if mark_touches(values, loop_indices)),
            None,
        )
        if kind is None:
            continue
        values = coordinates[kind]
        for index in loop_indices:
            solid_uv[index * 2:index * 2 + 2] = _mark_solid_uv(
                values[index * 2], values[index * 2 + 1], _mark_shape(shapes, kind)
            )
        key = (polygon.material_index, kind)
        if key not in overlays:
            base = mesh.materials[key[0]] if key[0] < len(mesh.materials) else None
            overlays[key] = _mark_material_slot(
                obj, _mark_overlay_material(obj, base, kinds, shapes, kind)
            )
        polygon.material_index = overlays[key]
        if kind.startswith("deco_") and "seam" in coordinates:
            deco_faces.setdefault((overlays[key], kind), []).append(list(loop_indices))
        marked[polygon.index] = kind

    for (slot, kind), faces in deco_faces.items():
        if any(mark_touches(coordinates["seam"], face) for face in faces):
            _mark_deco_preview(mesh.materials[slot], faces, solid_uv, coordinates["seam"], kinds["seam"])

    layer = mesh.uv_layers.get(MARK_SOLID_UV_LAYER) or mesh.uv_layers.new(
        name=MARK_SOLID_UV_LAYER
    )
    layer.data.foreach_set("uv", solid_uv)
    # Solid view samples the active UV map and ignores UV Map nodes. The
    # render-active map is left unchanged so other textures keep their UVs.
    mesh.uv_layers.active = layer
    mesh.update()
    return marked


def mark_show_solid_texture(context):
    """Switch open 3D views to Solid Color = Texture so marks are visible."""
    screen = getattr(context, "screen", None)
    for area in screen.areas if screen else ():
        if area.type == "VIEW_3D":
            area.spaces.active.shading.color_type = "TEXTURE"


def mark_vehicle_frame(obj):
    """Map vehicle-aligned coordinates back to world space for text labels."""
    from mathutils import Matrix
    if "cc_longitudinal" not in obj:
        return Matrix.Identity(4)
    axis = obj.matrix_world.to_3x3() @ Vector(obj["cc_longitudinal"])
    axis.z = 0
    axis.normalize()
    return Matrix(((axis.y, axis.x, 0), (-axis.x, axis.y, 0), (0, 0, 1))).to_4x4()


def mark_evaluated_vertices(obj):
    """Base vertices in vehicle axes, falling back to the original world axes.

    Modifiers after Cloth (the post-Cloth seam Weld, display Subdivision, ...)
    can change the evaluated topology at frame n. They are switched off only
    while sampling, so the Cloth result is read on the base topology; the Cloth
    cache up to the current frame is kept and the marks, stored on base-mesh
    corners, are carried through those modifiers again for display.
    """
    cloth_index = next(
        (index for index, modifier in enumerate(obj.modifiers) if modifier.type == "CLOTH"),
        len(obj.modifiers),
    )
    downstream = [
        modifier for modifier in list(obj.modifiers)[cloth_index + 1:]
        if modifier.show_viewport
    ]
    disabled = []
    try:
        while True:
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
            try:
                if (
                    len(mesh.vertices) == len(obj.data.vertices)
                    and len(mesh.polygons) == len(obj.data.polygons)
                ):
                    matrix = mark_vehicle_frame(obj).transposed() @ evaluated.matrix_world
                    return [matrix @ vertex.co for vertex in mesh.vertices]
            finally:
                evaluated.to_mesh_clear()
            if disabled or not downstream:
                raise RuntimeError(
                    "评估网格与基础网格拓扑不一致，且不是 Cloth 之后的修改器造成的；"
                    "请检查 Cloth 之前改变拓扑的修改器。"
                )
            for modifier in downstream:
                modifier.show_viewport = False
            disabled = downstream
    finally:
        for modifier in disabled:
            modifier.show_viewport = True


def _mark_colors(obj):
    stored = obj.get(MARK_COLORS_PROPERTY)
    if not hasattr(stored, "items"):
        return {}
    return {str(kind): [float(value) for value in color] for kind, color in stored.items()}


def _mark_shapes(obj):
    stored = obj.get(MARK_SHAPES_PROPERTY)
    if not hasattr(stored, "items"):
        return {}
    return {str(kind): str(shape) for kind, shape in stored.items()}


def _mark_shape(shapes, kind):
    shape = shapes.get(kind, MARK_SHAPE_RECT)
    return shape if shape in MARK_SOLID_HALF_TEXELS else MARK_SHAPE_RECT


def _mark_kinds(obj):
    kinds = {}
    # Solid uses the first touching layer. Artwork sits above seams.
    def priority(pair):
        kind = pair[0]
        return (not kind.startswith("deco_"), kind == "seam", kind)

    for kind, color in sorted(_mark_colors(obj).items(), key=priority):
        attribute = obj.data.attributes.get(MARK_ATTRIBUTE_PREFIX + kind)
        if (
            attribute is not None
            and attribute.domain == "CORNER"
            and attribute.data_type == "FLOAT2"
        ):
            kinds[kind] = tuple(color)
    return kinds


def _mark_material_slot(obj, material):
    for index, slot_material in enumerate(obj.data.materials):
        if slot_material == material:
            return index
    obj.data.materials.append(material)
    return len(obj.data.materials) - 1


def _mark_base_slot(obj, excluded_slots=()):
    existing = next(
        (index for index in range(len(obj.data.materials)) if index not in excluded_slots),
        None,
    )
    if existing is not None:
        return existing
    base = bpy.data.materials.get(MARK_BASE_MATERIAL)
    if base is None:
        base = bpy.data.materials.new(MARK_BASE_MATERIAL)
        base.diffuse_color = MARK_DEFAULT_BASE_COLOR
    obj.data.materials.append(base)
    return len(obj.data.materials) - 1


def _mark_principled(material):
    if material is None or material.node_tree is None:
        return None
    return next(
        (node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"),
        None,
    )


def _mark_math(nodes, links, operation, inputs, location):
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    node.location = location
    for index, value in enumerate(inputs):
        if isinstance(value, (int, float)):
            node.inputs[index].default_value = value
        else:
            links.new(value, node.inputs[index])
    return node.outputs[0]


def _mark_mask_factor(nodes, links, attribute_name, shape, x, y, inner_scale=0.0):
    """Return a socket that is 1 inside the normalized mark shape, else 0."""
    attribute = nodes.new("ShaderNodeAttribute")
    attribute.attribute_type = "GEOMETRY"
    attribute.attribute_name = attribute_name
    attribute.location = (x, y)
    separate = nodes.new("ShaderNodeSeparateXYZ")
    separate.location = (x + 180, y)
    links.new(attribute.outputs["Vector"], separate.inputs[0])
    u, v = separate.outputs["X"], separate.outputs["Y"]
    if shape == MARK_SHAPE_HALF_ELLIPSE:
        rise = _mark_math(nodes, links, "MULTIPLY_ADD", (v, 0.5, 0.5), (x + 360, y - 160))
        u_squared = _mark_math(nodes, links, "MULTIPLY", (u, u), (x + 360, y))
        rise_squared = _mark_math(nodes, links, "MULTIPLY", (rise, rise), (x + 540, y - 160))
        radius = _mark_math(nodes, links, "ADD", (u_squared, rise_squared), (x + 540, y))
        within = _mark_math(nodes, links, "LESS_THAN", (radius, 1.0), (x + 720, y))
        above = _mark_math(nodes, links, "GREATER_THAN", (v, -1.0), (x + 720, y - 160))
        return _mark_math(nodes, links, "MULTIPLY", (within, above), (x + 900, y))
    if shape in {MARK_SHAPE_BUCKLE, MARK_SHAPE_SEMICIRCLE}:
        def math_node(op, a, b, dx, dy=0):
            return _mark_math(nodes, links, op, (a, b), (x + dx, y - dy))

        rise = math_node("MAXIMUM", v, 0.0, 360, 160)
        uu = math_node("MULTIPLY", u, u, 360)
        vv = math_node("MULTIPLY", rise, rise, 540, 160)
        squared = math_node("ADD", uu, vv, 540)
        outer = math_node("LESS_THAN", squared, 1.0, 720)
        arc = shape == MARK_SHAPE_SEMICIRCLE
        inner = math_node("GREATER_THAN", squared, (inner_scale if arc else BUCKLE_INNER_RADIUS) ** 2, 720, 160)
        above = math_node("GREATER_THAN", v, 0.0 if arc else BUCKLE_BOTTOM, 720, 320)
        if arc:
            baseline = math_node("LESS_THAN", v, (1-inner_scale)*0.5, 720, 480)
            inner = math_node("MAXIMUM", inner, baseline, 900, 160)
        ring = math_node("MULTIPLY", outer, inner, 900)
        return math_node("MULTIPLY", ring, above, 1080)
    absolute_u = _mark_math(nodes, links, "ABSOLUTE", (u,), (x + 360, y))
    if shape == MARK_SHAPE_TRIANGLE:
        slope = _mark_math(nodes, links, "MULTIPLY_ADD", (absolute_u, 1.5, v), (x + 540, y))
        bottom = _mark_math(nodes, links, "MULTIPLY", (v, -2.0), (x + 540, y - 160))
        extent = _mark_math(nodes, links, "MAXIMUM", (slope, bottom), (x + 720, y))
        outer = _mark_math(nodes, links, "LESS_THAN", (extent, 1.0), (x + 900, y))
        if not inner_scale:
            return outer
        hole = _mark_math(nodes, links, "LESS_THAN", (extent, inner_scale), (x + 900, y - 160))
        return _mark_math(nodes, links, "SUBTRACT", (outer, hole), (x + 1080, y))
    absolute_v = _mark_math(nodes, links, "ABSOLUTE", (v,), (x + 360, y - 160))
    largest = _mark_math(nodes, links, "MAXIMUM", (absolute_u, absolute_v), (x + 540, y))
    return _mark_math(nodes, links, "LESS_THAN", (largest, 1.0), (x + 720, y))


def _mark_solid_size(shape):
    # Leave room around the small triangle for UVs on coarse cloth faces.
    if shape == MARK_SHAPE_SEMICIRCLE:
        return 512
    return 256 if shape == MARK_SHAPE_TRIANGLE else MARK_SOLID_TEXTURE_SIZE


def _mark_solid_image(name, base_color, mark_color, shape, inner_scale=0.0):
    """Image whose centre texels draw the mark shape, sampled with Closest."""
    size = _mark_solid_size(shape)
    half = MARK_SOLID_HALF_TEXELS[shape]
    centre = size // 2
    # Always start fresh: re-packing an already packed image after editing its
    # pixels can store stale data.
    previous = bpy.data.images.get(name)
    if previous is not None:
        bpy.data.images.remove(previous)
    image = bpy.data.images.new(name, size, size, alpha=False, float_buffer=True)
    pixels = [float(base_color[0]), float(base_color[1]), float(base_color[2]), 1.0] * (size * size)
    mark = [float(mark_color[0]), float(mark_color[1]), float(mark_color[2]), 1.0]
    for y in range(centre - half, centre + half):
        for x in range(centre - half, centre + half):
            if mark_inside((x + 0.5 - centre) / half, (y + 0.5 - centre) / half, shape, inner_scale):
                start = (y * size + x) * 4
                pixels[start:start + 4] = mark
    image.pixels.foreach_set(pixels)
    image.pack()  # generated images are otherwise lost when the .blend is saved
    return image


def _mark_solid_uv(u, v, shape):
    # Maps |u|, |v| <= 1 exactly onto the centre texels of the Solid image.
    scale = MARK_SOLID_HALF_TEXELS[shape] / _mark_solid_size(shape)
    return 0.5 + u * scale, 0.5 + v * scale


def _mark_deco_preview(material, faces, solid_uv, seam_uv, seam_color):
    """Solid can only sample one image. Composite the seam behind the
    artwork in a separate tile per face, including inside hollow shapes."""
    import numpy as np

    node = material.node_tree.nodes.active
    image = node.image
    size = image.size[0]
    pixels = np.empty(size*size*4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(size, size, 4)
    background = pixels[0, 0]
    tile, pad = 96, 3
    count = int(np.ceil(len(faces)**.5))
    atlas = np.empty((count*tile, count*tile, 4), dtype=np.float32)
    atlas[:] = background
    coords = np.asarray(solid_uv).reshape(-1, 2)
    seam = np.asarray(seam_uv).reshape(-1, 2)
    grid = np.arange(tile)+.5
    for n, loops in enumerate(faces):
        uv = coords[loops]
        scale = (tile-2*pad)/max(1e-8, np.ptp(uv, axis=0).max())
        origin = uv.min(axis=0)-pad/scale
        local = (uv-origin)*scale
        x, y = n % count * tile, n // count * tile
        # The seam U coordinate is the linearly interpolated distance to
        # the seam, in band widths. Each triangle has its own affine map.
        u, v, offset = np.linalg.lstsq(np.column_stack((local, np.ones(len(loops)))),
                                       seam[loops, 0], rcond=None)[0]
        band = abs(grid[None, :]*u + grid[:, None]*v + offset) < 1
        sample = np.clip(((origin[:, None]+grid/scale)*size).astype(int), 0, size-1)
        rgba = pixels[sample[1, :, None], sample[0, None, :]]
        rgba[band & np.all(rgba == background, axis=2)] = seam_color
        atlas[y:y+tile, x:x+tile] = rgba
        for loop, xy in zip(loops, (local+[x, y])/(count*tile)):
            solid_uv[loop*2:loop*2+2] = xy
    name = image.name
    bpy.data.images.remove(image)
    node.image = bpy.data.images.new(name, count*tile, count*tile, alpha=False, float_buffer=True)
    node.image.pixels.foreach_set(atlas.ravel())
    node.image.pack()


def _mark_overlay_material(obj, base, kinds, shapes, kind):
    """Copy ``base`` and overlay every mark mask on its Base Color.

    The name carries the object: objects sharing a base material can hold
    different marks, and a shared overlay would be replaced by the last
    rebuild.
    """
    base_name = base.name if base is not None else ""
    label = kind.replace("_", " ").title()
    name = f"{base_name or MARK_BASE_MATERIAL} + CC {label} Mark ({obj.name})"
    if _mark_principled(base) is not None:
        material = base.copy()
    else:
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        color = tuple(base.diffuse_color) if base is not None else MARK_DEFAULT_BASE_COLOR
        _mark_principled(material).inputs["Base Color"].default_value = color
    material[MARK_OVERLAY_BASE_PROPERTY] = base_name
    material[MARK_OVERLAY_KIND_PROPERTY] = kind

    nodes = material.node_tree.nodes
    links = material.node_tree.links
    principled = _mark_principled(material)
    base_input = principled.inputs["Base Color"]
    if base_input.is_linked:
        current = base_input.links[0].from_socket
    else:
        rgb = nodes.new("ShaderNodeRGB")
        rgb.outputs[0].default_value = tuple(base_input.default_value)
        rgb.location = (principled.location.x - 400, principled.location.y + 400)
        current = rgb.outputs[0]

    x = principled.location.x - 1600
    # The last shader mix is on top, the opposite of Solid's first hit.
    for row, (mask_kind, mask_color) in enumerate(reversed(kinds.items())):
        y = principled.location.y + 200 - row * 400
        factor = _mark_mask_factor(
            nodes, links, MARK_ATTRIBUTE_PREFIX + mask_kind,
            _mark_shape(shapes, mask_kind), x, y, obj.get(MARK_INNER_SCALE_PREFIX + mask_kind, 0.0),
        )
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.location = (principled.location.x - 220, principled.location.y + 200 - row * 220)
        mix.inputs[7].default_value = mask_color
        links.new(factor, mix.inputs[0])
        links.new(current, mix.inputs[6])
        current = mix.outputs[2]
    links.new(current, base_input)
    # Match the panel's texture behind marks without tinting the render shader.
    material.diffuse_color = tuple(base.diffuse_color) if base is not None else MARK_DEFAULT_BASE_COLOR
    fabric = nodes.get("CC Fabric Preview")
    solid_base = material.diffuse_color
    if fabric and fabric.type == "TEX_IMAGE" and fabric.image:
        solid_base = fabric.image.pixels[:4]

    # Solid-view preview only: left unlinked so EEVEE/Cycles ignore it.
    preview = nodes.new("ShaderNodeTexImage")
    preview.name = preview.label = "CC Solid View Mark"
    preview.image = _mark_solid_image(
        name, solid_base, kinds[kind], _mark_shape(shapes, kind),
        obj.get(MARK_INNER_SCALE_PREFIX + kind, 0.0),
    )
    preview.interpolation = "Closest"
    preview.extension = "EXTEND"
    preview.location = (principled.location.x - 700, principled.location.y + 700)
    for node in nodes:
        node.select = False
    preview.select = True
    nodes.active = preview

    existing = bpy.data.materials.get(name)
    if existing is not None and existing != material:
        existing.user_remap(material)
        bpy.data.materials.remove(existing)
    material.name = name
    return material
# <<< CC MARK OVERLAY <<<


# >>> CC SEAM MARK >>>
# Semantic seams drawn as a CC mark. Keep this block identical in cloth.py and
# cloth_fit_test.py. Every face touching a seam vertex stores, per corner, the
# rest-pose distance to the nearby seam edges divided by the band width, so the
# mask |u| < 1 draws a straight band along each side of the seam.
SEAM_MARK_KIND = "seam"


def is_semantic_seam_group(name):
    """Identify seam paths while excluding their single-vertex A/B markers."""

    if name.endswith(("_A", "_B")):
        return False
    if name.startswith("SEAM_"):
        return True
    seam_id = name.split("_", 1)[0]
    return seam_id.startswith("S") and seam_id[1:].isdigit()


def _seam_memberships(obj, group_ids):
    """Index only seam vertices. A shared endpoint can belong to several paths."""
    members = {}
    if group_ids:
        for vertex in obj.data.vertices:
            groups = {g.group for g in vertex.groups
                      if g.group in group_ids and g.weight > 0.001}
            if groups:
                members[vertex.index] = groups
    return members


def semantic_seam_edges(obj):
    """Return face edges lying on one semantic seam group, and the seam vertex count."""

    seam_groups = {g.index for g in obj.vertex_groups if is_semantic_seam_group(g.name)}
    members = _seam_memberships(obj, seam_groups)
    if not members:
        return set(), 0

    edges = set()
    for polygon in obj.data.polygons:
        vertices = tuple(polygon.vertices)
        for first, second in zip(vertices, vertices[1:] + vertices[:1]):
            if first in members and not members[first].isdisjoint(members.get(second, ())):
                edges.add((min(first, second), max(first, second)))
    return edges, len(members)


def seam_mark_coordinates(obj, edges, width):
    """Return flat corner (u, v) mark values and the number of touched faces."""

    mesh = obj.data
    points = [obj.matrix_world @ vertex.co for vertex in mesh.vertices]
    edges_by_vertex = {}
    for edge in edges:
        for vertex_index in edge:
            edges_by_vertex.setdefault(vertex_index, []).append(edge)
    values = [MARK_OUTSIDE] * (len(mesh.loops) * 2)
    faces = 0
    for polygon in mesh.polygons:
        nearby = {
            edge for vertex_index in polygon.vertices
            for edge in edges_by_vertex.get(vertex_index, ())
        }
        if not nearby:
            continue
        for loop_index in polygon.loop_indices:
            point = points[mesh.loops[loop_index].vertex_index]
            distance = min(
                _segment_distance(point, points[first], points[second])
                for first, second in nearby
            )
            values[loop_index * 2] = distance / width
            values[loop_index * 2 + 1] = 0.0
        faces += mark_touches(values, polygon.loop_indices)
    return values, faces


def _segment_distance(point, start, end):
    direction = end - start
    length_squared = direction.length_squared
    factor = 0.0
    if length_squared > 0.0:
        factor = max(0.0, min(1.0, (point - start).dot(direction) / length_squared))
    return (point - (start + direction * factor)).length
# <<< CC SEAM MARK <<<


def get_or_create_color_material(name, color, roughness):
    """Create an idempotent viewport/render base material."""

    material = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    shader = _mark_principled(material)
    if shader is not None:
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Roughness"].default_value = roughness
        if "Emission Color" in shader.inputs:
            shader.inputs["Emission Color"].default_value = color
            shader.inputs["Emission Strength"].default_value = 0.12
    return material


def fabric_preview_material(fabric):
    """Only Workbench Texture reads the active, unconnected image."""
    if fabric is None:
        return get_or_create_color_material(BASE_MATERIAL_NAME, FABRIC_COLOR, FABRIC_ROUGHNESS)
    # Blender converts generated_color from sRGB to linear image pixels.
    name, color = {
        "firm": ("CC EVA", (0.11, 0.23, 0.44, 1.0)),
        "soft": ("CC Oxford", (0.06, 0.06, 0.06, 1.0)),
    }[fabric]
    material = get_or_create_color_material(name, FABRIC_COLOR, FABRIC_ROUGHNESS)
    nodes = material.node_tree.nodes
    preview = nodes.get("CC Fabric Preview")
    if preview is None:
        preview = nodes.new("ShaderNodeTexImage")
        preview.name = "CC Fabric Preview"
        preview.location = (-600, 400)
    if preview.image is None:
        preview.image = bpy.data.images.new(name + " Preview", 1, 1, float_buffer=True)
    preview.image.generated_color = color
    nodes.active = preview
    return material


def configure_seam_texture(obj):
    """Draw semantic seams as a CC mark band without adding physics."""

    if not ENABLE_SEAM_TEXTURE:
        return "disabled"
    edges, seam_vertices = semantic_seam_edges(obj)
    if not seam_vertices:
        status = "missing semantic Sxxx_* / SEAM_* vertex groups"
        obj["cloth_seam_texture_status"] = status
        return status
    values, touched = seam_mark_coordinates(obj, edges, SEAM_MARK_WIDTH_MM / 1000.0)
    if not touched:
        status = f"semantic seams found ({seam_vertices} vertices), but no seam faces"
        obj["cloth_seam_texture_status"] = status
        return status

    base_material = get_or_create_color_material(
        BASE_MATERIAL_NAME, FABRIC_COLOR, FABRIC_ROUGHNESS
    )
    if not obj.data.materials:
        obj.data.materials.append(base_material)
    mark_write(obj, SEAM_MARK_KIND, values, SEAM_COLOR)
    marked_faces = sorted(
        index for index, kind in mark_rebuild(obj).items() if kind == SEAM_MARK_KIND
    )
    mark_show_solid_texture(bpy.context)

    obj["cloth_seam_texture"] = MARK_ATTRIBUTE_PREFIX + SEAM_MARK_KIND
    obj[SEAM_FACE_PROPERTY] = ",".join(str(i) for i in marked_faces)
    obj["cloth_seam_mask_vertex_count"] = seam_vertices
    obj["cloth_seam_marker_face_count"] = len(marked_faces)
    status = (
        f"{MARK_ATTRIBUTE_PREFIX + SEAM_MARK_KIND} ({len(marked_faces)} faces, "
        f"{seam_vertices} vertices, {SEAM_MARK_WIDTH_MM:g} mm band)"
    )
    obj["cloth_seam_texture_status"] = status
    return status


def use_reinforced_seams(obj):
    """Restrict the stronger preset to fitted, reconstructed multipanel covers."""
    return (
        ENABLE_SEWING and obj.get("cc_reinforce_seams", True)
        and obj.get("cloth_panel_count", 0) > 3
        and obj.vertex_groups.get("PANEL_CENTER") is not None
        and placement_vehicle(obj) is not None
    )


def configure_post_cloth_seam_weld(obj, cloth_modifier):
    """Weld only sewing endpoints after Cloth without changing its solve."""

    modifier = obj.modifiers.get(SEAM_WELD_MODIFIER_NAME)
    if modifier is not None and modifier.type != "WELD":
        raise RuntimeError(
            f"{SEAM_WELD_MODIFIER_NAME} exists but is not a Weld modifier"
        )

    if not ENABLE_POST_CLOTH_SEAM_WELD:
        if modifier is not None:
            modifier.show_viewport = False
            modifier.show_render = False
        return "disabled"

    seam_indices = sorted(
        {
            vertex_index
            for edge in obj.data.edges
            if getattr(edge, "is_loose", False)
            for vertex_index in edge.vertices
        }
    )
    if not seam_indices:
        if modifier is not None:
            modifier.show_viewport = False
            modifier.show_render = False
        return "skipped: no loose sewing edges"

    group = obj.vertex_groups.get(SEAM_WELD_GROUP_NAME)
    if group is None:
        group = obj.vertex_groups.new(name=SEAM_WELD_GROUP_NAME)
    all_indices = list(range(len(obj.data.vertices)))
    if all_indices:
        group.remove(all_indices)
    group.add(seam_indices, 1.0, "REPLACE")

    if modifier is None:
        modifier = obj.modifiers.new(
            name=SEAM_WELD_MODIFIER_NAME,
            type="WELD",
        )
    modifier.vertex_group = SEAM_WELD_GROUP_NAME
    # A wider all-pairs search could merge neighboring stitches in a fold.
    # On older Blender builds without loose-only Weld keep the original radius.
    loose_only = use_reinforced_seams(obj) and hasattr(modifier, "loose_edges")
    distance_mm = REINFORCED_WELD_DISTANCE_MM if loose_only else SEAM_WELD_DISTANCE_MM
    modifier.mode = "CONNECTED" if loose_only else "ALL"
    if hasattr(modifier, "loose_edges"):
        modifier.loose_edges = loose_only
    modifier.show_viewport = True
    modifier.show_render = True

    # Keep the evaluated topology unchanged during active Sewing. The threshold
    # turns on once the force cap settles. This is downstream of Cloth and
    # cannot feed a topology change back into the physics cache. The downstream
    # display Subsurf is disabled in the viewport by default because rebuilding
    # Catmull-Clark over this changing Weld topology is expensive.
    enable_frame = bpy.context.scene.frame_start + SEAM_WELD_ENABLE_OFFSET
    modifier.driver_remove("merge_threshold")
    driver = modifier.driver_add("merge_threshold").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"{distance_mm / 1000.0:g}*"
        f"max(0.0,min(1.0,frame-{enable_frame - 1:g}))"
    )

    # Put Weld at the end for now. Display Subsurf is moved behind it later,
    # giving a stable Cloth -> seam-only Weld -> display smoothing stack.
    current_index = obj.modifiers.find(modifier.name)
    last_index = len(obj.modifiers) - 1
    if current_index != last_index:
        obj.modifiers.move(current_index, last_index)

    obj["cloth_post_seam_weld_group"] = SEAM_WELD_GROUP_NAME
    obj["cloth_post_seam_weld_vertices"] = len(seam_indices)
    obj["cloth_post_seam_weld_distance_mm"] = distance_mm
    obj["cloth_post_seam_weld_enable_frame"] = enable_frame
    return (
        f"ready ({len(seam_indices)} seam vertices, "
        f"{distance_mm:g} mm from frame {enable_frame}, "
        "post-Cloth only)"
    )


def vertex_group_world_centroid(obj, group_name):
    """Return a semantic vertex group's world centroid, or None when missing."""

    group = obj.vertex_groups.get(group_name)
    if group is None:
        return None

    points = []
    for vertex in obj.data.vertices:
        if any(item.group == group.index and item.weight > 0.001 for item in vertex.groups):
            points.append(obj.matrix_world @ vertex.co)

    if not points:
        return None

    centroid = points[0].copy()
    for point in points[1:]:
        centroid += point
    centroid /= len(points)
    return centroid


def vertex_group_world_points(obj, group_name):
    """Return all weighted group vertices in world space."""

    group = obj.vertex_groups.get(group_name)
    if group is None:
        return []
    return [
        obj.matrix_world @ vertex.co
        for vertex in obj.data.vertices
        if any(
            item.group == group.index and item.weight > 0.001
            for item in vertex.groups
        )
    ]


def seam_lengths(obj, pairs):
    """Accumulate every group's non-loose edge lengths in mesh order."""
    names = {name for pair in pairs for name in pair}
    by_id = {g.index: g.name for g in obj.vertex_groups if g.name in names}
    members = _seam_memberships(obj, by_id)
    totals = {}
    world = obj.matrix_world
    vertices = obj.data.vertices
    for edge in obj.data.edges:
        index_a, index_b = edge.vertices
        if index_a not in members or index_b not in members or edge.is_loose:
            continue
        for group in members[index_a] & members[index_b]:
            length = (world @ vertices[index_a].co - world @ vertices[index_b].co).length
            name = by_id[group]
            totals[name] = totals.get(name, 0.0) + length
    return totals


def seam_length_compare_pairs(obj):
    """Return semantic seam pairs, falling back only for legacy meshes."""

    by_id = {}
    for group in obj.vertex_groups:
        match = SEMANTIC_SEAM_GROUP.fullmatch(group.name)
        if match is None:
            continue
        seam_id, panel = match.groups()
        by_id.setdefault(seam_id, []).append((panel, group.name))

    pairs = []
    invalid = []
    for seam_id, definitions in sorted(by_id.items()):
        panels = {panel for panel, _name in definitions}
        if len(definitions) != 2 or len(panels) != 2:
            names = ", ".join(name for _panel, name in definitions)
            invalid.append(f"{seam_id} ({names})")
            continue
        pairs.append(tuple(name for _panel, name in definitions))
    if invalid:
        print("  [CC SEAM WARNING] 语义缝线必须恰好对应两个不同 PANEL："
              + "; ".join(invalid))
    return pairs or list(LEGACY_SEAM_LENGTH_COMPARE_PAIRS)


def report_sewing_preflight(obj):
    """Print connector count and paired seam-length differences."""

    loose_edges = [
        edge for edge in obj.data.edges if getattr(edge, "is_loose", False)
    ]
    loose_count = len(loose_edges)
    obj["cloth_loose_sewing_edge_count"] = loose_count
    print(f"  [CC SEAM] loose sewing edges={loose_count}")
    if ENABLE_SEWING and loose_count == 0:
        print("  [CC SEAM WARNING] 没有 loose edges；Sewing Springs 不会产生拉力。")

    connector_degree = {}
    for edge in loose_edges:
        for vertex_index in edge.vertices:
            connector_degree[vertex_index] = connector_degree.get(vertex_index, 0) + 1
    hub_vertices = sorted(
        (vertex_index, degree)
        for vertex_index, degree in connector_degree.items()
        if degree > MAX_SEWING_CONNECTORS_PER_VERTEX
    )
    obj["cloth_sewing_hub_vertex_count"] = len(hub_vertices)
    if hub_vertices:
        preview = ", ".join(
            f"v{vertex_index}:degree{degree}"
            for vertex_index, degree in hub_vertices[:8]
        )
        print(
            f"  [CC SEAM BLACK-HOLE WARNING] {len(hub_vertices)} 个顶点连接超过 "
            f"{MAX_SEWING_CONNECTORS_PER_VERTEX} 条 "
            f"loose sewing edges ({preview})；这些连接会持续把布料聚到同一点。"
        )
        if ABORT_ON_SEWING_HUBS:
            raise RuntimeError(
                "检测到 Sewing 黑洞拓扑，已停止添加/更新 Cloth。"
                f"每个缝线顶点最多允许 {MAX_SEWING_CONNECTORS_PER_VERTEX} 条 "
                "loose sewing edge；请重新运行 002_sew_from_svg.py 修复配对。"
            )

    pairs = seam_length_compare_pairs(obj)
    lengths = seam_lengths(obj, pairs)
    for name_a, name_b in pairs:
        length_a = lengths.get(name_a)
        length_b = lengths.get(name_b)
        if not length_a or not length_b:
            print(f"  [CC SEAM WARNING] 无法测量 {name_a} <-> {name_b}")
            continue
        difference = abs(length_a - length_b) / max(length_a, length_b)
        level = "WARNING" if difference * 100.0 > SEAM_LENGTH_WARN_PERCENT else "OK"
        print(
            f"  [CC SEAM {level}] {name_a}={length_a * 1000.0:.1f} mm, "
            f"{name_b}={length_b * 1000.0:.1f} mm, diff={difference:.1%}"
        )


def create_force_field_object(name, location):
    """Create a real Blender Force effector and restore object selection."""

    selected_before = list(bpy.context.selected_objects)
    active_before = bpy.context.view_layer.objects.active

    try:
        bpy.ops.object.select_all(action="DESELECT")
        bpy.ops.object.effector_add(
            type="FORCE",
            location=location,
        )
        field_object = bpy.context.object
        if field_object is None or field_object.field is None:
            raise RuntimeError("Blender 未能创建 Force Field 对象。")
        field_object.name = name
        field_object["car_cover_generated_effector"] = True
        return field_object
    finally:
        bpy.ops.object.select_all(action="DESELECT")
        for selected_object in selected_before:
            if bpy.context.view_layer.objects.get(selected_object.name) is not None:
                selected_object.select_set(True)
        if (
            active_before is not None
            and bpy.context.view_layer.objects.get(active_before.name) is not None
        ):
            bpy.context.view_layer.objects.active = active_before


def get_or_create_force_field_object(name, location):
    """Return a valid generated Force effector, replacing invalid empties."""

    field_object = bpy.data.objects.get(name)
    if field_object is not None and field_object.field is None:
        bpy.data.objects.remove(field_object, do_unlink=True)
        field_object = None
    if field_object is None:
        field_object = create_force_field_object(name, location)
    if field_object.field is None:
        raise RuntimeError(
            f"{field_object.name} 不是有效的 Force Field；请删除后重新运行脚本。"
        )
    return field_object


def disable_generated_field(field_object):
    """Stop and hide one generated field without deleting user scene data."""

    if field_object is None or not field_object.get(
        "car_cover_generated_effector",
        False,
    ):
        return False

    field_object.animation_data_clear()
    for property_name in (
        "car_cover_force_schedule",
        "car_cover_force_frames",
        "car_cover_force_strengths",
    ):
        if property_name in field_object:
            del field_object[property_name]
    if field_object.field is not None:
        field_object.field.strength = 0.0
    field_object.hide_set(True)
    return True


def scheduled_strength(frames, strengths, frame):
    """Evaluate a piecewise-linear force schedule without an Action."""

    if not frames:
        return 0.0
    if frame <= frames[0]:
        return strengths[0]
    if frame >= frames[-1]:
        return strengths[-1]

    for index in range(1, len(frames)):
        frame_a = frames[index - 1]
        frame_b = frames[index]
        if frame <= frame_b:
            if frame_b == frame_a:
                return strengths[index]
            factor = (frame - frame_a) / (frame_b - frame_a)
            return strengths[index - 1] + factor * (
                strengths[index] - strengths[index - 1]
            )
    return strengths[-1]


def car_cover_force_stage_handler(scene, depsgraph=None):
    """Update generated force fields without Blender Action dependencies."""

    for field_object in bpy.data.objects:
        if not field_object.get("car_cover_force_schedule", False):
            continue
        if field_object.field is None:
            continue
        frames = list(field_object.get("car_cover_force_frames", ()))
        strengths = list(field_object.get("car_cover_force_strengths", ()))
        if len(frames) != len(strengths) or not frames:
            continue
        field_object.field.strength = scheduled_strength(
            frames,
            strengths,
            scene.frame_current,
        )

    log_force_stage(scene)


_LAST_FORCE_LOG_KEY = None


def log_force_stage(scene):
    """Print one compact, deduplicated summary of the current force stage."""

    global _LAST_FORCE_LOG_KEY
    if not ENABLE_FORCE_STAGE_LOG:
        return

    frame = float(scene.frame_current)
    log_key = (scene.as_pointer(), frame)
    if log_key == _LAST_FORCE_LOG_KEY:
        return
    _LAST_FORCE_LOG_KEY = log_key

    frames = staged_frames()
    # Mixed selections can use different force caps at the same frame.
    sewing_frames = [frames["sewing_ramp_start"], frames["sewing_ramp_end"],
                     frames["sewing_release_start"], frames["sewing_release_end"]]
    forces = {
        scheduled_strength(sewing_frames, [obj["cloth_sewing_force_start"],
                           obj["cloth_sewing_force"], obj["cloth_sewing_force"],
                           obj["cloth_sewing_force_sustain"]], frame)
        for obj in scene.objects if "cloth_sewing_force_sustain" in obj
    }
    sewing = "/".join(f"{force:.2f}" for force in sorted(forces)) or "OFF"
    gravity = scheduled_strength(
        [frames["gravity_ramp_start"], frames["gravity_ramp_end"]],
        [SEWING_GRAVITY_FACTOR, 1.0],
        frame,
    )
    roof_pin = scheduled_strength(
        [frames["roof_pin_hold_end"], frames["roof_pin_release_end"]],
        [PIN_STIFFNESS, 0.0],
        frame,
    ) if ENABLE_ROOF_PIN_DURING_SIMULATION else 0.0
    self_collision = (
        "ON" if ENABLE_SELF_COLLISION
        and frame >= frames["self_collision_start"] else "OFF"
    )
    expansion = scheduled_strength(
        [
            frames["expand_ramp_start"],
            frames["expand_ramp_end"],
            frames["expand_hold_end"],
            frames["expand_sustain_start"],
            frames["expand_release_start"],
            frames["expand_release_end"],
        ],
        [
            0.0,
            EXPANSION_STRENGTH,
            EXPANSION_STRENGTH,
            EXPANSION_SUSTAIN_STRENGTH,
            EXPANSION_SUSTAIN_STRENGTH,
            0.0,
        ],
        frame,
    ) if ENABLE_STAGED_EXPANSION else 0.0

    if not ENABLE_HEM_DRAG:
        phase = (
            "SEW_GRAVITY"
            if frame <= frames["sewing_release_end"]
            else "GRAVITY_SETTLE"
        )
        print(
            f"[CC FORCE] F{scene.frame_current:03d} phase={phase} "
            f"sew={sewing} gravity={gravity:.2f} "
            f"roofPin={roof_pin:.2f} selfCollision={self_collision} "
            f"expand=OFF hem=PERIMETER "
            f"world gravity"
        )
        return

    hem_drag = scheduled_strength(
        [
            frames["hem_drag_start"],
            frames["hem_drag_end"],
        ],
        [
            0.0,
            1.0,
        ],
        frame,
    )
    hem_level = scheduled_strength(
        [
            frames["hem_level_start"],
            frames["hem_level_end"],
        ],
        [
            0.0,
            1.0,
        ],
        frame,
    )

    if frame <= frames["sewing_release_end"]:
        phase = "SEW_GRAVITY"
    elif frame <= frames["hem_level_start"]:
        phase = "HEM_BASE_TENSION"
    elif frame <= frames["hem_level_end"]:
        phase = "HEM_LEVEL_TRIM"
    else:
        phase = "HEM_HOLD"

    print(
        f"[CC FORCE] F{scene.frame_current:03d} phase={phase} "
        f"sew={sewing} gravity={gravity:.2f} expand={expansion:.2f} "
        f"hemBase={hem_drag:.3f} hemLevel={hem_level:.3f} "
        f"hemFields=0 hemPin=OFF "
        f"collisionSlide=ON"
    )


def ensure_force_stage_handler():
    """Register exactly one current-version frame handler."""

    handlers = bpy.app.handlers.frame_change_pre
    for handler in list(handlers):
        if getattr(handler, "car_cover_force_stage_handler", False):
            handlers.remove(handler)
    # Gravity, roof pins, sewing and hem shrink all use native drivers.
    if not ENABLE_FORCE_STAGE_LOG and not any(
        obj.get("car_cover_force_schedule", False) for obj in bpy.data.objects
    ):
        return False
    car_cover_force_stage_handler.car_cover_force_stage_handler = True
    handlers.append(car_cover_force_stage_handler)
    return True


def animate_field_strength(field_object, keyed_strengths):
    """Store a linear schedule evaluated by a frame handler, not an Action."""

    # Remove V5/V6 Action data that can trigger RIGIDBODY_REBUILD dependency
    # errors for force-field empties in Blender 5.x.
    field_object.animation_data_clear()

    ordered = sorted((float(frame), float(value)) for frame, value in keyed_strengths)
    field_object["car_cover_force_schedule"] = True
    field_object["car_cover_force_frames"] = [item[0] for item in ordered]
    field_object["car_cover_force_strengths"] = [item[1] for item in ordered]

    if ensure_force_stage_handler():
        car_cover_force_stage_handler(bpy.context.scene)


def staged_frames():
    """Return absolute stage frames derived from the scene start frame."""

    start = bpy.context.scene.frame_start
    return {
        "start": start,
        "top_down_ramp_end": start + TOP_DOWN_RAMP_END,
        "top_down_hold_end": start + TOP_DOWN_HOLD_END,
        "top_down_release_end": start + TOP_DOWN_RELEASE_END,
        "sewing_ramp_start": start + SEWING_RAMP_START,
        "sewing_ramp_end": start + SEWING_RAMP_END,
        "sewing_release_start": start + SEWING_RELEASE_START,
        "sewing_release_end": start + SEWING_RELEASE_END,
        "bending_recovery_start": start + BENDING_RECOVERY_START,
        "bending_recovery_end": start + BENDING_RECOVERY_END,
        "gravity_ramp_start": start + GRAVITY_RAMP_START,
        "gravity_ramp_end": start + GRAVITY_RAMP_END,
        "roof_pin_hold_end": start + ROOF_PIN_HOLD_END,
        "roof_pin_release_end": start + ROOF_PIN_RELEASE_END,
        "self_collision_start": start + SELF_COLLISION_START,
        "expand_ramp_start": start + EXPANSION_RAMP_START,
        "expand_ramp_end": start + EXPANSION_RAMP_END,
        "expand_hold_end": start + EXPANSION_HOLD_END,
        "expand_sustain_start": start + EXPANSION_SUSTAIN_START,
        "expand_release_start": start + EXPANSION_RELEASE_START,
        "expand_release_end": start + EXPANSION_RELEASE_END,
        "hem_drag_start": start + HEM_DRAG_START,
        "hem_drag_end": start + HEM_DRAG_END,
        "hem_level_start": start + HEM_LEVEL_START,
        "hem_level_end": start + HEM_LEVEL_END,
        "hem_drag_settle_end": start + HEM_DRAG_SETTLE_END,
        "drag_start": start + REAR_DRAG_START,
        "drag_ramp_start": start + REAR_DRAG_RAMP_START,
        "drag_ramp_end": start + REAR_DRAG_RAMP_END,
        "drag_hold_end": start + REAR_DRAG_HOLD_END,
        "drag_release_end": start + REAR_DRAG_RELEASE_END,
        "drag_sustain_end": start + REAR_DRAG_SUSTAIN_END,
    }


def configure_sewing_force_driver(obj, modifier):
    """Keep the initial closure gentle and raise the fitted cap during shrink."""

    settings = modifier.settings
    settings.driver_remove("sewing_force_max")
    reinforced = use_reinforced_seams(obj)
    closing = REINFORCED_SEWING_CLOSE if reinforced else MAX_SEWING_FORCE
    sustain = REINFORCED_SEWING_SUSTAIN if reinforced else SEWING_FORCE_SUSTAIN
    obj["cloth_sewing_force_start"] = SEWING_FORCE_START if ENABLE_SEWING else 0.0
    obj["cloth_sewing_force"] = closing if ENABLE_SEWING else 0.0
    obj["cloth_sewing_force_sustain"] = sustain if ENABLE_SEWING else 0.0
    if not ENABLE_SEWING:
        settings.sewing_force_max = 0.0
        return "disabled"
    if not (0.0 < SEWING_FORCE_START <= closing and 0.0 < sustain):
        raise RuntimeError("缝合起始力和维持力必须为正，起始力不能超过拉合力。")

    settings.sewing_force_max = closing
    frames = staged_frames()
    ramp_start = float(frames["sewing_ramp_start"])
    ramp_end = float(frames["sewing_ramp_end"])
    release_start = float(frames["sewing_release_start"])
    release_end = float(frames["sewing_release_end"])
    if ramp_end <= ramp_start:
        return f"constant {closing:g}"
    if release_start < ramp_end or release_end <= release_start:
        raise RuntimeError("Sewing release 必须在 ramp 完成后开始并具有正帧长。")

    driver = settings.driver_add("sewing_force_max").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"{SEWING_FORCE_START:g}+"
        f"{closing - SEWING_FORCE_START:g}*"
        f"max(0.0,min(1.0,(frame-{ramp_start:g})/"
        f"{ramp_end - ramp_start:g}))"
        f"{sustain - closing:+g}*"
        f"max(0.0,min(1.0,(frame-{release_start:g})/"
        f"{release_end - release_start:g}))"
    )
    return (
        f"{SEWING_FORCE_START:g} -> {closing:g} "
        f"by frame {ramp_end:g} -> {sustain:g} "
        f"by frame {release_end:g}"
    )


def configure_bending_stiffness_driver(obj, modifier):
    """Keep panels sewable initially, then restore structured-cover bending."""

    settings = modifier.settings
    settings.driver_remove("bending_stiffness")
    if not 0.0 < BENDING_STIFFNESS_DURING_SEWING <= BENDING_STIFFNESS:
        raise RuntimeError(
            "BENDING_STIFFNESS_DURING_SEWING must be positive and no "
            "greater than BENDING_STIFFNESS"
        )

    frames = staged_frames()
    recovery_start = float(frames["bending_recovery_start"])
    recovery_end = float(frames["bending_recovery_end"])
    if recovery_end <= recovery_start:
        raise RuntimeError("Bending recovery requires a positive frame range")

    settings.bending_stiffness = BENDING_STIFFNESS_DURING_SEWING
    driver = settings.driver_add("bending_stiffness").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"{BENDING_STIFFNESS_DURING_SEWING:g}+"
        f"{BENDING_STIFFNESS - BENDING_STIFFNESS_DURING_SEWING:g}*"
        f"max(0.0,min(1.0,(frame-{recovery_start:g})/"
        f"{recovery_end - recovery_start:g}))"
    )
    obj["cloth_bending_during_sewing"] = BENDING_STIFFNESS_DURING_SEWING
    for old_frame in obj.get("cloth_firm_bend_frames", []):
        settings.keyframe_delete("bending_stiffness_max", frame=old_frame)
    firm_status = ""
    if obj.vertex_groups.get(FOAM_BEND_GROUP) is not None:
        settings.vertex_group_bending = FOAM_BEND_GROUP
        settings.driver_remove("bending_stiffness_max")
        settings.bending_stiffness_max = BENDING_STIFFNESS_DURING_SEWING * FIRM_FABRIC_BENDING_FACTOR
        # The two bending-limit RNA setters touch shared state. Evaluate the
        # upper limit via the action before the base driver, rather than racing
        # two drivers on the same modifier or making it depend on itself.
        frames = list(range(int(recovery_start), int(recovery_end) + 1))
        for frame in frames:
            t = (frame - recovery_start) / (recovery_end - recovery_start)
            base = BENDING_STIFFNESS_DURING_SEWING + t * (BENDING_STIFFNESS - BENDING_STIFFNESS_DURING_SEWING)
            settings.bending_stiffness_max = FIRM_FABRIC_BENDING_FACTOR * base
            settings.keyframe_insert("bending_stiffness_max", frame=frame)
        obj["cloth_firm_bend_frames"] = frames
        obj["cloth_firm_bending_final"] = BENDING_STIFFNESS * FIRM_FABRIC_BENDING_FACTOR
        firm_status = f", foam {obj['cloth_firm_bending_final']:g}"
    elif "cloth_firm_bend_frames" in obj:
        del obj["cloth_firm_bend_frames"]
        if "cloth_firm_bending_final" in obj:
            del obj["cloth_firm_bending_final"]
    obj["cloth_bending_final"] = BENDING_STIFFNESS
    return (
        f"{BENDING_STIFFNESS_DURING_SEWING:g} through frame "
        f"{recovery_start:g} -> {BENDING_STIFFNESS:g} by "
        f"frame {recovery_end:g}{firm_status}"
    )


def configure_gravity_driver(modifier):
    """Apply gravity from frame one and ramp it to full strength smoothly."""

    effector_weights = getattr(modifier.settings, "effector_weights", None)
    if effector_weights is None:
        return "unavailable"

    frames = staged_frames()
    ramp_start = float(frames["gravity_ramp_start"])
    ramp_end = float(frames["gravity_ramp_end"])
    effector_weights.driver_remove("gravity")
    driver = effector_weights.driver_add("gravity").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"{SEWING_GRAVITY_FACTOR:g}+"
        f"{1.0 - SEWING_GRAVITY_FACTOR:g}*"
        f"max(0.0,min(1.0,(frame-{ramp_start:g})/"
        f"{ramp_end - ramp_start:g}))"
    )
    return (
        f"{SEWING_GRAVITY_FACTOR:g} -> 1 by frame {ramp_end:g}"
    )


def cloth_world_bounds(obj):
    """Return base-mesh world bounds and spans for expansion placement."""

    points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    if not points:
        raise RuntimeError(f"{obj.name} 没有可用于定位展开力场的顶点。")

    minimum = points[0].copy()
    maximum = points[0].copy()
    for point in points[1:]:
        minimum.x = min(minimum.x, point.x)
        minimum.y = min(minimum.y, point.y)
        minimum.z = min(minimum.z, point.z)
        maximum.x = max(maximum.x, point.x)
        maximum.y = max(maximum.y, point.y)
        maximum.z = max(maximum.z, point.z)
    return minimum, maximum


def semantic_top_group_names(obj):
    """Return explicit groups that identify TOP without spatial guessing."""

    names = []
    for group in obj.vertex_groups:
        name = group.name
        is_named_panel = name in TOP_PANEL_GROUP_NAMES
        is_legacy_top_seam = name.startswith("SEAM_TOP_")
        parts = name.split("_")
        sewing_id = parts[0] if parts else ""
        is_semantic_top_seam = (
            len(parts) >= 2
            and sewing_id.startswith("S")
            and sewing_id[1:].isdigit()
            and parts[1] == "TOP"
            and not name.endswith(("_A", "_B"))
        )
        if is_named_panel or is_legacy_top_seam or is_semantic_top_seam:
            names.append(name)
    return names


def group_members(obj, names, threshold=0.001):
    """Read several vertex groups in one pass. Keep mesh order for float sums."""
    result = {name: set() for name in names}
    by_id = {g.index: result[g.name] for g in obj.vertex_groups if g.name in result}
    for vertex in obj.data.vertices:
        for entry in vertex.groups:
            group = by_id.get(entry.group)
            if group is not None and entry.weight > threshold:
                group.add(vertex.index)
    return result


def vertex_indices_in_groups(obj, group_names, members=None):
    """Return vertices with a non-zero weight in any named group."""

    if members is not None:
        if len(group_names) == 1:
            return members.get(group_names[0], set())
        # Match the insertion order of the original mesh traversal.
        return set(sorted(i for name in group_names for i in members.get(name, ())))
    group_indices = {
        obj.vertex_groups[name].index
        for name in group_names
        if obj.vertex_groups.get(name) is not None
    }
    return {
        vertex.index
        for vertex in obj.data.vertices
        if any(
            item.group in group_indices and item.weight > 0.001
            for item in vertex.groups
        )
    }


def panel_adjacency(obj):
    """Surface paths never cross loose sewing springs between paper panels."""
    mesh = obj.data
    adjacency = [[] for _ in range(len(mesh.vertices))]
    pairs = array("i", [0]) * (2 * len(mesh.edges))
    loose = bytearray(len(mesh.edges))
    mesh.edges.foreach_get("vertices", pairs)
    mesh.edges.foreach_get("is_loose", loose)
    for i, skip in enumerate(loose):
        if skip:
            continue
        index_a, index_b = pairs[2*i], pairs[2*i+1]
        adjacency[index_a].append(index_b)
        adjacency[index_b].append(index_a)
    return adjacency


def panel_component_from_seeds(obj, seed_indices):
    """Find the face-connected panel containing the most semantic TOP seeds."""
    adjacency = panel_adjacency(obj)
    remaining = set(range(len(obj.data.vertices)))
    best_component = set()
    best_seed_count = 0
    while remaining:
        start = remaining.pop()
        component = {start}
        stack = [start]
        while stack:
            current = stack.pop()
            for neighbor in adjacency[current]:
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    component.add(neighbor)
                    stack.append(neighbor)
        seed_count = len(component.intersection(seed_indices))
        if seed_count > best_seed_count:
            best_component = component
            best_seed_count = seed_count
    return best_component


def ensure_roof_pin_group(obj, members=None):
    """Return or create a small center anchor on the semantic TOP panel."""

    group = obj.vertex_groups.get(PIN_GROUP_NAME)
    if not ENABLE_ROOF_PIN_DURING_SIMULATION:
        return group, [], "disabled (ENABLE_ROOF_PIN_DURING_SIMULATION=False)"
    existing = (
        vertex_indices_in_groups(obj, (PIN_GROUP_NAME,), members)
        if group is not None
        else set()
    )
    if existing and not obj.get("cloth_auto_roof_pin"):
        group.add(sorted(existing), PIN_VERTEX_WEIGHT, "REPLACE")
        return group, sorted(existing), f"existing ({len(existing)} vertices)"
    if not AUTO_CREATE_ROOF_PIN:
        return group, [], "missing; auto-create disabled"

    top_groups = ["PANEL_CENTER"] if obj.vertex_groups.get("PANEL_CENTER") else semantic_top_group_names(obj)
    top_seeds = vertex_indices_in_groups(obj, top_groups, members)
    if not top_seeds:
        return group, [], "missing semantic TOP groups"
    # The reconstructed builder assigns every vertex of the center panel.
    # Only older three-panel meshes need a connectivity search.
    if obj.get("cloth_panel_count") and top_groups == ["PANEL_CENTER"]:
        component = top_seeds
    else:
        component = panel_component_from_seeds(obj, top_seeds)
    if not component:
        return group, [], "could not identify a face-connected TOP panel"

    centroid = Vector((0.0, 0.0, 0.0))
    for vertex_index in component:
        centroid += obj.data.vertices[vertex_index].co
    centroid /= len(component)
    count = min(max(1, AUTO_ROOF_PIN_VERTEX_COUNT), len(component))
    # Two small contact patches resist fore/aft creep as the heavy ends drape.
    # Derive the length axis from semantic hems so rotated vehicles work too.
    ends = [vertex_indices_in_groups(obj, [name], members) for name in PERIMETER_GROUPS[:2]]
    centers = [sum((obj.data.vertices[i].co for i in ids), Vector()) / len(ids)
               for ids in ends if ids]
    axis = (centers[0] - centers[1]).normalized() if len(centers) == 2 else Vector()
    span = max((abs((obj.data.vertices[i].co - centroid).dot(axis)) for i in component), default=0)
    stations = [centroid + sign * min(0.18 * span, 0.45) * axis for sign in (-1, 1)] if span else [centroid]
    pin_indices = sorted({i for station in stations for i in sorted(component, key=lambda i:
                          (obj.data.vertices[i].co - station).length_squared)[:max(1, count // len(stations))]})

    if group is None:
        group = obj.vertex_groups.new(name=PIN_GROUP_NAME)
    all_indices = list(range(len(obj.data.vertices)))
    if all_indices:
        group.remove(all_indices)
    group.add(pin_indices, PIN_VERTEX_WEIGHT, "REPLACE")
    obj["cloth_auto_roof_pin"] = True
    obj["cloth_auto_roof_pin_source_groups"] = ",".join(top_groups)
    obj["cloth_auto_roof_pin_panel_vertices"] = len(component)
    return group, sorted(pin_indices), (
        f"auto-created {len(pin_indices)} center vertices from "
        f"{', '.join(top_groups)}"
    )


def needs_front_wrap(obj, axis, end_height_difference, members=None):
    """Check the folded cut and the car in the same longitudinal direction."""
    if not (ENABLE_HEM_LEVEL_FEEDBACK and obj.get("cc_hem_pull", True)
            and obj.vertex_groups.get(FIRM_GROUP) and use_reinforced_seams(obj)):
        return False
    # Correct at most half the difference between the hanging ends. Leave
    # ordinary fits alone if the centre already has room for both tucks.
    if end_height_difference < 2 * FRONT_WRAP_GRIP_MM / 1000:
        return False
    center = vertex_indices_in_groups(obj, ["PANEL_CENTER"], members)
    car = placement_vehicle(obj).evaluated_get(bpy.context.evaluated_depsgraph_get())
    if not center or car.type != "MESH" or not car.data.vertices:
        return False

    def span(mesh, vertices):
        local_axis = mesh.matrix_world.to_3x3().transposed() @ axis
        along = [v.co.dot(local_axis) for v in vertices]
        return max(along) - min(along)

    available = span(obj, (obj.data.vertices[i] for i in center))
    extra = available - span(car, car.data.vertices)
    return 0 <= extra < 2 * HEM_TUCK_MM / 1000


def roof_front_pull(obj, members=None):
    """Return the placement offset and whether it needs a longer bumper stroke."""
    if not obj.vertex_groups.get("PANEL_CENTER"):
        return Vector(), False
    ends = [vertex_indices_in_groups(obj, [name], members) for name in PERIMETER_GROUPS[:2]]
    if not all(ends):
        return Vector(), False
    front, rear = [sum((obj.data.vertices[i].co for i in ids), Vector()) / len(ids)
                   for ids in ends]
    axis = obj.matrix_world.to_3x3() @ (front - rear)
    height_difference = axis.z
    axis.z = 0
    axis.normalize()
    if axis.length and needs_front_wrap(obj, axis, height_difference, members):
        # Reuse the placement axis. Uneven spacing of the hem stitches can
        # bias their centroids sideways. The labels still determine the sign.
        car = placement_vehicle(obj)
        if "cc_axis_local" in car:
            forward = car.matrix_world.to_3x3() @ Vector(car["cc_axis_local"])
            forward.z = 0
            forward.normalize()
            if abs(axis.dot(forward)) > 0.99:
                axis = forward if axis.dot(forward) > 0 else -forward
        return axis * (FRONT_WRAP_GRIP_MM / 1000), True
    # Cloth mass is per vertex. Count each end stack including its ballast,
    # using the hem labels to support either SVG orientation.
    counts = [0, 0]
    for prefix in ("PANEL_LEFTEND", "PANEL_RIGHTEND"):
        groups = [g.name for g in obj.vertex_groups if g.name.startswith(prefix)]
        ids = vertex_indices_in_groups(obj, groups, members)
        for index, hem in enumerate(ends):
            if ids & hem:
                counts[index] = len(ids)
    if not all(counts):
        return Vector(), False
    excess = (counts[1] - counts[0]) / sum(counts)
    # Saturate at a 25% imbalance. Never add rearward drag.
    return axis * (ROOF_FRONT_PULL_MM / 1000 * min(1.0, max(0.0, excess / 0.25))), False


def guide_color_seams(obj, body, key, pull, drop, members=None):
    """Use paired soft goals along the color seam, tapering at both ends."""
    if not obj.get("cc_level", True) or not obj.vertex_groups.get("PANEL_CENTER"):
        return
    world = obj.matrix_world
    inverse = world.inverted_safe()
    local = body.matrix_world.inverted_safe()
    pins = obj.vertex_groups[PIN_GROUP_NAME]
    for side in ("UPPER", "LOWER"):
        names = [g.name for g in obj.vertex_groups if re.fullmatch(r"S\d+_" + side + "WHITE", g.name)
                 and obj.vertex_groups.get(g.name.split("_")[0] + "_" + side + "GREY")]
        for name in names:
            grey = name.split("_")[0] + "_" + side + "GREY"
            rows = [vertex_indices_in_groups(obj, [n], members) for n in (name, grey)]
            centers = [sum((world @ obj.data.vertices[i].co for i in ids), Vector()) / len(ids)
                       for ids in rows if ids]
            if len(centers) != 2:
                continue
            mid = (centers[0] + centers[1]) / 2
            outward = mid - world.translation
            outward.z = 0
            # Project perpendicular to the paper seam, independent of car yaw.
            points = [world @ obj.data.vertices[i].co for i in rows[0]]
            axis = max((p - centers[0] for p in points), key=lambda v: v.length_squared)
            axis.z = 0
            span = axis.length
            if span < 0.1:
                continue
            axis.normalize()
            outward -= axis * outward.dot(axis)
            outward.normalize()
            direction = local.to_3x3() @ -outward
            for i in rows[0] | rows[1]:
                p = world @ obj.data.vertices[i].co
                weight = min(1.0, 4 * (1 - abs((p - mid).dot(axis)) / span))
                if weight <= 0:
                    continue
                p.z = mid.z - drop * 0.5
                p += pull * 0.5
                hit, loc, _, _ = body.ray_cast(local @ p, direction)
                if not hit:
                    continue
                surface = body.matrix_world @ loc
                if (p - surface).length > 0.8:
                    continue
                key.data[i].co = inverse @ (surface + outward * 0.025)
                pins.add([i], LEVEL_WEIGHT * weight, "REPLACE")


def roof_contact_goal(obj, pin_indices, members=None):
    """Return only automatic grip vertices that can settle onto the actual roof."""
    key_name = "CC_ROOF_CONTACT"
    obj["cloth_roof_front_pull_mm"] = 0.0
    obj["cloth_front_wrap"] = False
    keys = obj.data.shape_keys
    key = keys.key_blocks.get(key_name) if keys else None
    if key and obj.get("cloth_roof_contact_owned"):
        key.driver_remove("value")
        obj.shape_key_remove(key)
    elif key:
        return []
    if not pin_indices or not obj.get("cloth_auto_roof_pin"):
        return []
    graph = bpy.context.evaluated_depsgraph_get()
    target = placement_vehicle(obj)
    colliders = [target] if target else resolve_collision_scope()[1]
    # Guide the roof grip toward the semantic front as the cover descends.
    # Sample the roof at the destination, including on rotated vehicles.
    pull, front_wrap = roof_front_pull(obj, members) if target else (Vector(), False)
    down = Vector((0, 0, -1))
    # If shifting misses the cab, retry vertically. On a short cab keep only
    # the hits: the other patch can be directly over an open pickup bed.
    for offset in ([pull, Vector()] if pull.length else [pull]):
        contacts = {}
        for collider in colliders:
            body = collider.evaluated_get(graph)
            inverse = body.matrix_world.inverted_safe()
            direction = inverse.to_3x3() @ down
            for i in pin_indices:
                start = obj.matrix_world @ obj.data.vertices[i].co + offset
                hit, local, _, _ = body.ray_cast(inverse @ start, direction)
                if hit:
                    drop = start.z - (body.matrix_world @ local).z
                    if 0 <= drop <= ROOF_CONTACT_MAX_DROP:
                        contacts[i] = min(contacts.get(i, drop), drop)
        wrapping = front_wrap and offset.length > 0
        if len(contacts) == len(pin_indices) or (wrapping and 2 * len(contacts) >= len(pin_indices)):
            pull = offset
            obj["cloth_front_wrap"] = wrapping
            break
    else:
        pull = Vector()
    if not contacts:
        return []
    if not obj.data.shape_keys:
        obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name=key_name, from_mix=False)
    inverse_axes = obj.matrix_world.inverted_safe().to_3x3()
    local_down = inverse_axes @ down
    local_pull = inverse_axes @ pull
    for i, drop in contacts.items():
        key.data[i].co += local_pull + local_down * max(0.0, drop - OBJECT_COLLISION_DISTANCE_MM / 1000.0)
    if target:
        guide_color_seams(obj, target.evaluated_get(graph), key, pull, sum(contacts.values()) / len(contacts), members)
    start = bpy.context.scene.frame_start
    key.driver_add("value").driver.expression = f"max(0,min(1,(frame-{start})/{ROOF_SETTLE_FRAMES}))"
    obj["cloth_roof_contact_owned"] = True
    obj["cloth_roof_front_pull_mm"] = pull.length * 1000
    return sorted(contacts)


def configure_roof_pin_driver(obj, modifier, pin_group, pin_indices, members=None):
    """Retain a soft grip only when its goals lie on a measured roof surface."""

    settings = modifier.settings
    contacts = roof_contact_goal(obj, pin_indices, members)
    contact = bool(contacts)
    obj["cloth_roof_surface_contact"] = contact
    obj["cloth_roof_contact_count"] = len(contacts)
    if obj.get("cloth_auto_roof_pin") and pin_indices:
        # Leave the independent color-seam guide weights in the same group.
        missed = sorted(set(pin_indices).difference(contacts))
        if missed:
            pin_group.remove(missed)
        pin_indices = contacts
    settings.driver_remove("pin_stiffness")
    if (
        not ENABLE_ROOF_PIN_DURING_SIMULATION
        or pin_group is None
        or not pin_indices
    ):
        settings.vertex_group_mass = ""
        settings.pin_stiffness = 0.0
        return "no roof contact; friction only" if ENABLE_ROOF_PIN_DURING_SIMULATION else "disabled"

    hold_end = bpy.context.scene.frame_start + ROOF_PIN_HOLD_END
    release_end = bpy.context.scene.frame_start + ROOF_PIN_RELEASE_END
    if release_end <= hold_end:
        raise RuntimeError("ROOF_PIN_RELEASE_END must be after ROOF_PIN_HOLD_END")

    grip = FRONT_WRAP_GRIP_WEIGHT if obj["cloth_front_wrap"] else ROOF_CONTACT_WEIGHT
    pin_group.add(pin_indices, grip if contact else PIN_VERTEX_WEIGHT, "REPLACE")
    settings.vertex_group_mass = pin_group.name
    settings.pin_stiffness = PIN_STIFFNESS
    driver = settings.driver_add("pin_stiffness").driver
    driver.type = "SCRIPTED"
    final = ROOF_CONTACT_FINAL_STIFFNESS if contact else 0.0
    driver.expression = (
        f"{final:g}+{PIN_STIFFNESS-final:g}*(1-max(0.0,min(1.0,(frame-{hold_end:g})/"
        f"{release_end - hold_end:g})))"
    )
    obj["cloth_roof_pin_hold_end"] = hold_end
    obj["cloth_roof_pin_release_end"] = release_end
    return (
        f"{PIN_STIFFNESS:g} through frame {hold_end} -> {final:g} at frame "
        f"{release_end} ({len(pin_indices)} vertices)"
    )


def configure_self_collision_driver(obj, modifier):
    """Enable self-collision at the configured offset (V27: scene start)."""

    collision = modifier.collision_settings
    collision.driver_remove("use_self_collision")
    if not ENABLE_SELF_COLLISION:
        collision.use_self_collision = False
        return "disabled"

    enable_frame = bpy.context.scene.frame_start + SELF_COLLISION_START
    collision.use_self_collision = True
    driver = collision.driver_add("use_self_collision").driver
    driver.type = "SCRIPTED"
    driver.expression = f"1 if frame>={enable_frame} else 0"
    obj["cloth_self_collision_enable_frame"] = enable_frame
    return f"OFF before frame {enable_frame}; ON from frame {enable_frame}"


def vertex_groups_world_centroid(obj, group_names):
    """Return the world centroid of the union of explicit vertex groups."""

    group_indices = {
        obj.vertex_groups[name].index
        for name in group_names
        if obj.vertex_groups.get(name) is not None
    }
    points = []
    for vertex in obj.data.vertices:
        if any(
            item.group in group_indices and item.weight > 0.001
            for item in vertex.groups
        ):
            points.append(obj.matrix_world @ vertex.co)

    if not points:
        return None
    centroid = points[0].copy()
    for point in points[1:]:
        centroid += point
    centroid /= len(points)
    return centroid


def configure_top_down_guide(obj):
    """Create a temporary downward Wind above the explicitly named TOP."""

    if not ENABLE_TOP_DOWN_GUIDE:
        old_name = str(
            obj.get(
                "cloth_top_down_object",
                f"{TOP_DOWN_OBJECT_PREFIX}{obj.name}",
            )
        )
        old_object = bpy.data.objects.get(old_name)
        cleared = disable_generated_field(old_object)
        obj["cloth_top_down_object"] = ""
        return None, "disabled; old field cleared" if cleared else "disabled"

    top_groups = semantic_top_group_names(obj)
    top_center = vertex_groups_world_centroid(obj, top_groups)
    if top_center is None:
        return None, "missing PANEL_TOP / Sxxx_TOP / SEAM_TOP_* groups"

    location = top_center.copy()
    location.z += TOP_DOWN_HEIGHT_MM / 1000.0
    field_name = f"{TOP_DOWN_OBJECT_PREFIX}{obj.name}"
    field_object = get_or_create_force_field_object(field_name, location)
    field_object.location = location
    field_object.rotation_euler = (3.141592653589793, 0.0, 0.0)
    field_object.empty_display_type = "CIRCLE"
    field_object.empty_display_size = 0.18
    field_object.show_in_front = True

    field = field_object.field
    field.type = "WIND"
    field.shape = "PLANE"
    field.apply_to_location = True
    field.apply_to_rotation = False
    field.falloff_type = "SPHERE"
    field.falloff_power = TOP_DOWN_FALLOFF_POWER
    field.use_min_distance = True
    field.distance_min = TOP_DOWN_MIN_DISTANCE_MM / 1000.0
    field.use_max_distance = True
    field.distance_max = TOP_DOWN_MAX_DISTANCE_MM / 1000.0

    frames = staged_frames()
    animate_field_strength(
        field_object,
        [
            (frames["start"], 0.0),
            (frames["top_down_ramp_end"], TOP_DOWN_STRENGTH),
            (frames["top_down_hold_end"], TOP_DOWN_STRENGTH),
            (frames["top_down_release_end"], 0.0),
        ],
    )

    obj["cloth_top_down_object"] = field_object.name
    obj["cloth_top_down_groups"] = ",".join(top_groups)
    obj["cloth_top_down_peak_strength"] = TOP_DOWN_STRENGTH
    return field_object, f"ready from {', '.join(top_groups)}"


def configure_expansion_fields(obj, has_pin):
    """Create bounded radial fields that unfold and weakly sustain the cover."""

    if not ENABLE_STAGED_EXPANSION:
        old_names = {
            f"{EXPANSION_OBJECT_PREFIX}{index + 1}_{obj.name}"
            for index in range(EXPANSION_FIELD_COUNT)
        }
        stored_names = str(obj.get("cloth_expansion_objects", ""))
        old_names.update(name for name in stored_names.split(",") if name)

        cleared = 0
        for field_name in old_names:
            field_object = bpy.data.objects.get(field_name)
            if field_object is None:
                continue
            field_object.animation_data_clear()
            for property_name in (
                "car_cover_force_schedule",
                "car_cover_force_frames",
                "car_cover_force_strengths",
            ):
                if property_name in field_object:
                    del field_object[property_name]
            if field_object.field is not None:
                field_object.field.strength = 0.0
            field_object.hide_set(True)
            cleared += 1

        obj["cloth_expansion_objects"] = ""
        return [], f"disabled; cleared {cleared} old fields"
    if REQUIRE_PIN_FOR_EXPANSION and not has_pin:
        return [], f"missing {PIN_GROUP_NAME}"

    minimum, maximum = cloth_world_bounds(obj)
    span_x = maximum.x - minimum.x
    span_y = maximum.y - minimum.y
    marker = bpy.data.objects.get(EXPANSION_CENTER_OBJECT_NAME)
    if marker is not None:
        center = marker.matrix_world.translation.copy()
        placement_source = f"{EXPANSION_CENTER_OBJECT_NAME} X/Y + forced-above Z"
    else:
        center = minimum.copy()
        center.x = (minimum.x + maximum.x) * 0.5
        center.y = (minimum.y + maximum.y) * 0.5
        placement_source = "cloth bounds + forced-above Z"
    # A radial Force located inside/below the cover pushes upper panels upward.
    # Force every expansion center above the highest base-mesh vertex so all
    # vertical components point down while horizontal components still unfold.
    center.z = maximum.z + EXPANSION_FORCE_ABOVE_TOP_MM / 1000.0

    use_x_axis = span_x >= span_y
    length_span = span_x if use_x_axis else span_y
    frames = staged_frames()
    fields = []

    for index in range(EXPANSION_FIELD_COUNT):
        fraction = 0.0
        if EXPANSION_FIELD_COUNT > 1:
            fraction = (index / (EXPANSION_FIELD_COUNT - 1)) * 2.0 - 1.0

        location = center.copy()
        offset = fraction * length_span * EXPANSION_AXIS_SPREAD
        if use_x_axis:
            location.x += offset
        else:
            location.y += offset

        field_name = f"{EXPANSION_OBJECT_PREFIX}{index + 1}_{obj.name}"
        field_object = get_or_create_force_field_object(field_name, location)
        field_object.hide_set(False)
        field_object.location = location
        field_object.empty_display_type = "SPHERE"
        field_object.empty_display_size = 0.16
        field_object.show_in_front = True

        field = field_object.field
        field.type = "FORCE"
        field.shape = "POINT"
        field.apply_to_location = True
        field.apply_to_rotation = False
        field.falloff_type = "SPHERE"
        field.falloff_power = EXPANSION_FALLOFF_POWER
        field.use_min_distance = True
        field.distance_min = EXPANSION_MIN_DISTANCE_MM / 1000.0
        field.use_max_distance = True
        field.distance_max = EXPANSION_MAX_DISTANCE_MM / 1000.0

        animate_field_strength(
            field_object,
            [
                (frames["start"], 0.0),
                (frames["expand_ramp_start"], 0.0),
                (frames["expand_ramp_end"], EXPANSION_STRENGTH),
                (frames["expand_hold_end"], EXPANSION_STRENGTH),
                (
                    frames["expand_sustain_start"],
                    EXPANSION_SUSTAIN_STRENGTH,
                ),
                (
                    frames["expand_release_start"],
                    EXPANSION_SUSTAIN_STRENGTH,
                ),
                (frames["expand_release_end"], 0.0),
            ],
        )
        fields.append(field_object)

    obj["cloth_expansion_objects"] = ",".join(item.name for item in fields)
    obj["cloth_expansion_peak_strength"] = EXPANSION_STRENGTH
    obj["cloth_expansion_sustain_strength"] = EXPANSION_SUSTAIN_STRENGTH
    return fields, f"ready from {placement_source}"


def clear_legacy_rear_pull_fields(obj):
    """Disable rear Wind fields generated by the V7/V8 implementation."""

    names = {
        name
        for name in str(obj.get("cloth_rear_pull_objects", "")).split(",")
        if name
    }
    names.add(f"{LEGACY_REAR_PULL_OBJECT_PREFIX}{obj.name}")
    for candidate in bpy.data.objects:
        if candidate.name.startswith(LEGACY_REAR_PULL_OBJECT_PREFIX) and (
            candidate.name.endswith(f"_{obj.name}")
            or candidate.name == f"{LEGACY_REAR_PULL_OBJECT_PREFIX}{obj.name}"
        ):
            names.add(candidate.name)

    cleared = 0
    for name in names:
        if disable_generated_field(bpy.data.objects.get(name)):
            cleared += 1

    obj["cloth_rear_pull_objects"] = ""
    obj["cloth_rear_pull_object"] = ""
    return cleared


def clear_hem_down_fields(obj):
    """Disable HEM directional winds previously generated for this cloth."""

    names = {
        name
        for name in str(obj.get("cloth_hem_down_objects", "")).split(",")
        if name
    }
    suffix = f"_{obj.name}"
    for candidate in bpy.data.objects:
        if candidate.name.startswith(HEM_DOWN_OBJECT_PREFIX) and (
            candidate.name.endswith(suffix) or candidate.name in names
        ):
            names.add(candidate.name)

    cleared = 0
    for name in names:
        if disable_generated_field(bpy.data.objects.get(name)):
            cleared += 1
    obj["cloth_hem_down_objects"] = ""
    return cleared


def source_group_vertex_weights(obj, group_name):
    """Return ``(vertex index, weight)`` pairs from one vertex group."""

    group = obj.vertex_groups.get(group_name)
    if group is None:
        return []

    result = []
    for vertex in obj.data.vertices:
        for item in vertex.groups:
            if item.group == group.index and item.weight > 0.001:
                result.append((vertex.index, item.weight))
                break
    return result


def replace_weight_group(obj, group_name, weighted_indices):
    """Replace one generated group without modifying semantic source groups."""

    old_group = obj.vertex_groups.get(group_name)
    if old_group is not None:
        obj.vertex_groups.remove(old_group)
    group = obj.vertex_groups.new(name=group_name)
    for vertex_index, weight in weighted_indices:
        group.add([vertex_index], min(1.0, max(0.0, weight)), "REPLACE")
    return group


def rebuild_rear_drag_pin_groups(obj, source_weights, roof_weights):
    """Build a roof base group plus a separately animated HEM contribution."""

    base_weights = {}
    for vertex_index, source_weight in roof_weights:
        # PIN_ROOF already contains the configured pin weight.
        base_weights[vertex_index] = min(1.0, source_weight)
    # Keep a tiny HEM membership so Cloth creates its pin constraints at frame
    # start. The animated mix adds the usable weight only during the drag.
    for vertex_index, source_weight in source_weights:
        base_weights[vertex_index] = max(
            base_weights.get(vertex_index, 0.0),
            min(1.0, source_weight * REAR_DRAG_RELEASE_VERTEX_WEIGHT),
        )
    pin_group = replace_weight_group(
        obj,
        REAR_DRAG_PIN_GROUP_NAME,
        base_weights.items(),
    )
    drag_group = replace_weight_group(
        obj,
        REAR_DRAG_WEIGHT_GROUP_NAME,
        (
            (vertex_index, source_weight * REAR_DRAG_VERTEX_WEIGHT)
            for vertex_index, source_weight in source_weights
        ),
    )
    return pin_group, drag_group


def get_or_create_rear_drag_weight_modifier(obj, cloth_modifier,
                                            name=REAR_DRAG_MIX_MODIFIER_NAME,
                                            group=REAR_DRAG_WEIGHT_GROUP_NAME):
    """Create a VGroup mixer and place it immediately before Cloth."""

    modifier = obj.modifiers.get(name)
    if modifier is not None and modifier.type != "VERTEX_WEIGHT_MIX":
        modifier = None
    if modifier is None:
        modifier = obj.modifiers.new(
            name=name,
            type="VERTEX_WEIGHT_MIX",
        )

    modifier.vertex_group_a = REAR_DRAG_PIN_GROUP_NAME
    modifier.vertex_group_b = group
    modifier.mix_mode = "ADD"
    modifier.mix_set = "OR"
    modifier.normalize = False
    modifier.show_viewport = True
    modifier.show_render = True

    mix_index = obj.modifiers.find(modifier.name)
    cloth_index = obj.modifiers.find(cloth_modifier.name)
    if mix_index > cloth_index:
        obj.modifiers.move(mix_index, cloth_index)
    return modifier


def get_or_create_roof_pin_release_modifier(obj, cloth_modifier):
    """Remove PIN_ROOF from the combined pin group during frames 10-16."""

    modifier = obj.modifiers.get(ROOF_PIN_RELEASE_MIX_MODIFIER_NAME)
    if modifier is not None and modifier.type != "VERTEX_WEIGHT_MIX":
        raise RuntimeError(
            f"{ROOF_PIN_RELEASE_MIX_MODIFIER_NAME} exists but is not a "
            "Vertex Weight Mix modifier"
        )
    if modifier is None:
        modifier = obj.modifiers.new(
            name=ROOF_PIN_RELEASE_MIX_MODIFIER_NAME,
            type="VERTEX_WEIGHT_MIX",
        )

    modifier.vertex_group_a = REAR_DRAG_PIN_GROUP_NAME
    modifier.vertex_group_b = PIN_GROUP_NAME
    modifier.mix_mode = "SUB"
    modifier.mix_set = "A"
    modifier.normalize = False
    modifier.show_viewport = True
    modifier.show_render = True
    if hasattr(modifier, "default_weight_b"):
        modifier.default_weight_b = 0.0

    frames = staged_frames()
    release_start = float(frames["roof_pin_hold_end"])
    release_end = float(frames["roof_pin_release_end"])
    modifier.driver_remove("mask_constant")
    driver = modifier.driver_add("mask_constant").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"max(0.0,min(1.0,(frame-{release_start:g})/"
        f"{release_end - release_start:g}))"
    )

    current_index = obj.modifiers.find(modifier.name)
    cloth_index = obj.modifiers.find(cloth_modifier.name)
    if current_index > cloth_index:
        obj.modifiers.move(current_index, cloth_index)
    return modifier


def order_dynamic_pin_modifiers(obj, roof_release, hem_add, cloth_modifier):
    """Keep roof release and HEM acquisition directly before Cloth."""

    for modifier in (roof_release, hem_add):
        current_index = obj.modifiers.find(modifier.name)
        cloth_index = obj.modifiers.find(cloth_modifier.name)
        target_index = max(0, cloth_index - 1)
        if current_index != target_index:
            obj.modifiers.move(current_index, target_index)


def get_or_rebuild_rear_drag_shape_key(
    obj,
    source_weights,
    source_weights_by_group,
):
    """Create independent straight-down targets for the front and rear hems."""

    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)

    key_blocks = obj.data.shape_keys.key_blocks
    basis = key_blocks[0]
    target = key_blocks.get(REAR_DRAG_SHAPE_KEY_NAME)
    if target is None:
        target = obj.shape_key_add(name=REAR_DRAG_SHAPE_KEY_NAME, from_mix=False)

    for vertex_index in range(len(obj.data.vertices)):
        target.data[vertex_index].co = basis.data[vertex_index].co

    inverse_world = obj.matrix_world.inverted_safe()
    source_world_points = {
        vertex_index: obj.matrix_world @ basis.data[vertex_index].co
        for vertex_index, _source_weight in source_weights
    }
    target_z_by_vertex = {}
    group_target_z = {}
    group_vertex_indices = {}
    for group_name, group_weights in source_weights_by_group.items():
        if not group_weights:
            continue
        group_vertex_indices[group_name] = {
            vertex_index for vertex_index, _source_weight in group_weights
        }
        lowest_source_z = min(
            source_world_points[vertex_index].z
            for vertex_index, _source_weight in group_weights
        )
        target_z = lowest_source_z - REAR_DRAG_DISTANCE_MM / 1000.0
        group_target_z[group_name] = target_z
        for vertex_index, _source_weight in group_weights:
            target_z_by_vertex[vertex_index] = min(
                target_z_by_vertex.get(vertex_index, target_z),
                target_z,
            )

    actual_down_distances_mm = []
    actual_down_by_group = {name: [] for name in source_weights_by_group}

    for vertex_index, _source_weight in source_weights:
        world_point = source_world_points[vertex_index]
        world_target = world_point.copy()
        if REAR_DRAG_LEVEL_TO_LOWEST:
            world_target.z = target_z_by_vertex[vertex_index]
        else:
            world_target.z -= REAR_DRAG_DISTANCE_MM / 1000.0
        actual_down_mm = (world_point.z - world_target.z) * 1000.0
        actual_down_distances_mm.append(actual_down_mm)
        for group_name, vertex_indices in group_vertex_indices.items():
            if vertex_index in vertex_indices:
                actual_down_by_group[group_name].append(actual_down_mm)
        target.data[vertex_index].co = inverse_world @ world_target

    obj["cloth_rear_drag_level_to_lowest"] = REAR_DRAG_LEVEL_TO_LOWEST
    obj["cloth_rear_drag_target_z_world"] = min(group_target_z.values())
    obj["cloth_rear_drag_min_actual_down_mm"] = min(actual_down_distances_mm)
    obj["cloth_rear_drag_max_actual_down_mm"] = max(actual_down_distances_mm)
    for group_name, distances in actual_down_by_group.items():
        if distances:
            obj[f"cloth_{group_name}_target_z_world"] = group_target_z[group_name]
            obj[f"cloth_{group_name}_min_actual_down_mm"] = min(distances)
            obj[f"cloth_{group_name}_max_actual_down_mm"] = max(distances)
    target.value = 0.0
    return target


def disable_rear_drag(obj, modifier):
    """Deactivate a previously generated drag while retaining reusable data."""

    obj["car_cover_rear_drag_schedule"] = False
    shape_keys = getattr(obj.data, "shape_keys", None)
    if shape_keys is not None:
        target_names = {
            HEM_FEEDBACK_SHAPE_KEY_NAME,
            REAR_DRAG_SHAPE_KEY_NAME,
            HEM_LEVEL_SHAPE_KEY_NAME,
            str(
                obj.get(
                    "car_cover_rear_drag_shape_key",
                    REAR_DRAG_SHAPE_KEY_NAME,
                )
            ),
            str(obj.get("cloth_hem_drag_shape_key", "")),
            str(obj.get("cloth_hem_level_shape_key", "")),
        }
        for target_name in target_names:
            target = shape_keys.key_blocks.get(target_name)
            if target is not None:
                target.driver_remove("value")
                target.value = 0.0

    mix_modifier = obj.modifiers.get(REAR_DRAG_MIX_MODIFIER_NAME)
    if mix_modifier is not None and mix_modifier.type == "VERTEX_WEIGHT_MIX":
        mix_modifier.driver_remove("mask_constant")
        mix_modifier.mask_constant = 0.0
        mix_modifier.show_viewport = False
        mix_modifier.show_render = False
    generated_pin_name = str(
        obj.get("car_cover_rear_drag_pin_group", REAR_DRAG_PIN_GROUP_NAME)
    )
    if modifier.settings.vertex_group_mass == generated_pin_name:
        modifier.settings.driver_remove("pin_stiffness")
        modifier.settings.vertex_group_mass = ""
        modifier.settings.pin_stiffness = 0.0


def configure_rear_drag(obj, modifier):
    """Create localized, mostly vertical winds for both semantic HEM groups."""

    old_field_count = clear_legacy_rear_pull_fields(obj)
    old_field_count += clear_hem_down_fields(obj)

    # Explicitly remove the V16 XYZ HEM goal. Its fixed Basis X/Y coordinates
    # are the source of the unwanted front/rear snap seen after frame 50.
    disable_rear_drag(obj, modifier)

    if not ENABLE_REAR_DRAG:
        return None, f"disabled; cleared {old_field_count} old fields"

    if HEM_DOWN_FIELD_COUNT_PER_GROUP < 1:
        raise RuntimeError("HEM_DOWN_FIELD_COUNT_PER_GROUP 必须至少为 1。")
    if HEM_DOWN_STRENGTH <= 0.0:
        raise RuntimeError("HEM_DOWN_STRENGTH 必须大于 0。")
    if not (
        0.0 < HEM_DOWN_SUSTAIN_STRENGTH
        <= HEM_DOWN_EARLY_STRENGTH
        < HEM_DOWN_STRENGTH
    ):
        raise RuntimeError(
            "HEM down 强度必须满足 0 < sustain <= early < peak。"
        )
    if not (0.0 <= HEM_SLIDE_HORIZONTAL_FACTOR <= 0.25):
        raise RuntimeError("HEM_SLIDE_HORIZONTAL_FACTOR 必须在 0 到 0.25 之间。")
    if not (0.0 < HEM_DOWN_MIN_DISTANCE_MM < HEM_DOWN_MAX_DISTANCE_MM):
        raise RuntimeError("HEM down Wind 的最小作用距离必须小于最大作用距离。")

    all_source_weights_by_group = {
        group_name: source_group_vertex_weights(obj, group_name)
        for group_name in HEM_DRAG_GROUP_NAMES
    }
    missing_groups = [
        group_name
        for group_name, weights in all_source_weights_by_group.items()
        if not weights
    ]
    source_weights_by_group = {
        group_name: weights
        for group_name, weights in all_source_weights_by_group.items()
        if weights
    }
    if not source_weights_by_group:
        return None, f"missing or empty {' / '.join(HEM_DRAG_GROUP_NAMES)}"

    minimum, maximum = cloth_world_bounds(obj)
    cloth_center = (minimum + maximum) * 0.5
    frames = staged_frames()
    field_objects = []
    direction_notes = []

    for group_name, group_weights in source_weights_by_group.items():
        points = [
            obj.matrix_world @ obj.data.vertices[vertex_index].co
            for vertex_index, _weight in group_weights
        ]
        center = points[0].copy()
        for point in points[1:]:
            center += point
        center /= len(points)

        span_x = max(point.x for point in points) - min(point.x for point in points)
        span_y = max(point.y for point in points) - min(point.y for point in points)
        spread_axis = 0 if span_x >= span_y else 1
        ordered_points = sorted(points, key=lambda point: point[spread_axis])

        outward = Vector((center.x - cloth_center.x, center.y - cloth_center.y, 0.0))
        if outward.length_squared > 1.0e-12:
            outward.normalize()
        direction = Vector(
            (
                outward.x * HEM_SLIDE_HORIZONTAL_FACTOR,
                outward.y * HEM_SLIDE_HORIZONTAL_FACTOR,
                -1.0,
            )
        )
        direction.normalize()

        for field_index in range(HEM_DOWN_FIELD_COUNT_PER_GROUP):
            fraction = (field_index + 0.5) / HEM_DOWN_FIELD_COUNT_PER_GROUP
            point_index = round(fraction * (len(ordered_points) - 1))
            location = ordered_points[point_index].copy()
            location.z += HEM_DOWN_HEIGHT_MM / 1000.0
            field_name = (
                f"{HEM_DOWN_OBJECT_PREFIX}{group_name}_{field_index + 1}_"
                f"{obj.name}"
            )
            field_object = get_or_create_force_field_object(field_name, location)
            field_object.hide_set(False)
            field_object.location = location
            field_object.rotation_euler = Vector(
                (0.0, 0.0, 1.0)
            ).rotation_difference(direction).to_euler()
            field_object.empty_display_type = "CIRCLE"
            field_object.empty_display_size = 0.14
            field_object.show_in_front = True

            field = field_object.field
            field.type = "WIND"
            field.shape = "PLANE"
            field.apply_to_location = True
            field.apply_to_rotation = False
            field.falloff_type = "SPHERE"
            field.falloff_power = HEM_DOWN_FALLOFF_POWER
            field.use_min_distance = True
            field.distance_min = HEM_DOWN_MIN_DISTANCE_MM / 1000.0
            field.use_max_distance = True
            field.distance_max = HEM_DOWN_MAX_DISTANCE_MM / 1000.0

            animate_field_strength(
                field_object,
                [
                    (frames["start"], 0.0),
                    (frames["drag_start"], 0.0),
                    (frames["drag_ramp_start"], HEM_DOWN_EARLY_STRENGTH),
                    (frames["drag_ramp_end"], HEM_DOWN_STRENGTH),
                    (frames["drag_hold_end"], HEM_DOWN_STRENGTH),
                    (frames["drag_release_end"], HEM_DOWN_SUSTAIN_STRENGTH),
                    (frames["drag_sustain_end"], HEM_DOWN_SUSTAIN_STRENGTH),
                ],
            )
            field_object["cloth_hem_group"] = group_name
            field_object["cloth_hem_field_index"] = field_index + 1
            field_object["cloth_hem_direction_world"] = list(direction)
            field_objects.append(field_object)
        direction_notes.append(
            f"{group_name}=({direction.x:+.3f},{direction.y:+.3f},"
            f"{direction.z:+.3f})"
        )

    obj["car_cover_rear_drag_driver"] = False
    obj["cloth_rear_drag_group"] = ",".join(HEM_DRAG_GROUP_NAMES)
    obj["cloth_hem_drag_groups"] = ",".join(HEM_DRAG_GROUP_NAMES)
    obj["cloth_hem_down_objects"] = ",".join(item.name for item in field_objects)
    obj["cloth_hem_down_strength"] = HEM_DOWN_STRENGTH
    obj["cloth_hem_down_early_strength"] = HEM_DOWN_EARLY_STRENGTH
    obj["cloth_hem_down_sustain_strength"] = HEM_DOWN_SUSTAIN_STRENGTH
    obj["cloth_hem_slide_horizontal_factor"] = HEM_SLIDE_HORIZONTAL_FACTOR
    obj["cloth_roof_guide_vertex_count"] = 0

    if ensure_force_stage_handler():
        car_cover_force_stage_handler(bpy.context.scene)
    bpy.context.view_layer.update()
    old_field_note = (
        f", cleared {old_field_count} old fields" if old_field_count else ""
    )
    group_counts = ", ".join(
        f"{group_name}={len(weights)}"
        for group_name, weights in source_weights_by_group.items()
    )
    return field_objects[0], (
        f"ready ({group_counts}, missing={', '.join(missing_groups) or 'none'}, "
        f"Wind fields={len(field_objects)}, each "
        f"0->{HEM_DOWN_EARLY_STRENGTH:g}->{HEM_DOWN_STRENGTH:g}->"
        f"{HEM_DOWN_SUSTAIN_STRENGTH:g}, "
        f"directions {'; '.join(direction_notes)}, "
        f"XYZ HEM Pin=OFF{old_field_note})"
    )


def _capture_cloth_frames(requests, *, trajectory=False, progress=None):
    return _finish_steps(_capture_steps(requests, trajectory=trajectory, progress=progress))


def _capture_steps(requests, *, trajectory=False, progress=None):
    """Advance the scene once for all covers, reading each before Weld/Subsurf."""
    scene = bpy.context.scene
    start_frame = scene.frame_start
    frames = {obj: {} for obj in requests}
    if not requests:
        return frames
    downstream = []
    try:
        for obj, (cloth, _, _) in requests.items():
            cloth_index = obj.modifiers.find(cloth.name)
            for modifier in list(obj.modifiers)[cloth_index + 1:]:
                downstream.append((modifier, modifier.show_viewport))
                modifier.show_viewport = False
        end_frame = max(sample for _, _, sample in requests.values())
        for current_frame in range(start_frame, end_frame + 1):
            if progress:
                n = end_frame - start_frame + 1
                progress(20 + 70 * (current_frame - start_frame) / n,
                         f"下摆预模拟 · {len(requests)} 件 · 第 {current_frame} 帧 / 末帧 {end_frame}")
            yield
            scene.frame_set(current_frame)
            depsgraph = bpy.context.evaluated_depsgraph_get()
            for obj, (_, indices, sample) in requests.items():
                if current_frame != sample and not (trajectory and current_frame < sample):
                    continue
                evaluated = obj.evaluated_get(depsgraph)
                vertices = evaluated.data.vertices
                if len(vertices) != len(obj.data.vertices):
                    raise RuntimeError(
                        f"{obj.name}: Cannot map HEM vertices after Cloth: evaluated topology "
                        f"has {len(vertices)} vertices, base mesh has {len(obj.data.vertices)}."
                    )
                world = evaluated.matrix_world
                frames[obj][current_frame] = {i: world @ vertices[i].co for i in indices}
        return frames
    finally:
        for downstream_modifier, was_visible in downstream:
            downstream_modifier.show_viewport = was_visible
        scene.frame_set(start_frame)


def _configure_hem_dynamic_drag_v24(obj, modifier):
    """Grab frame-18 HEM positions and pin-drag them to one world height."""

    cleared_fields = clear_legacy_rear_pull_fields(obj)
    cleared_fields += clear_hem_down_fields(obj)
    disable_rear_drag(obj, modifier)

    settings = modifier.settings
    if hasattr(settings, "use_dynamic_mesh"):
        settings.use_dynamic_mesh = False
    if not ENABLE_HEM_DRAG:
        return None, f"disabled; cleared {cleared_fields} old fields"
    if not hasattr(settings, "use_dynamic_mesh"):
        return None, "Blender Cloth Dynamic Mesh is unavailable"

    source_weights_by_group = {
        group_name: source_group_vertex_weights(obj, group_name)
        for group_name in HEM_DRAG_GROUP_NAMES
    }
    missing_groups = [
        group_name
        for group_name, weights in source_weights_by_group.items()
        if not weights
    ]
    if missing_groups:
        return None, (
            "requires both HEM groups; missing or empty "
            + " / ".join(missing_groups)
        )

    indices_by_group = {
        group_name: {vertex_index for vertex_index, _weight in weights}
        for group_name, weights in source_weights_by_group.items()
    }
    overlap = indices_by_group[FRONT_DRAG_GROUP_NAME].intersection(
        indices_by_group[REAR_DRAG_GROUP_NAME]
    )
    if overlap:
        raise RuntimeError(
            f"HEM_FRONT / HEM_REAR overlap on {len(overlap)} vertices; "
            "the drag groups must be disjoint."
        )

    frames = staged_frames()
    drag_start = float(frames["hem_drag_start"])
    drag_end = float(frames["hem_drag_end"])
    if drag_end <= drag_start:
        raise RuntimeError("HEM drag requires a positive frame range")

    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    key_blocks = obj.data.shape_keys.key_blocks
    basis = key_blocks[0]
    target = key_blocks.get(REAR_DRAG_SHAPE_KEY_NAME)
    if target is None:
        target = obj.shape_key_add(
            name=REAR_DRAG_SHAPE_KEY_NAME,
            from_mix=False,
        )

    # No previously generated trajectory may influence the natural pre-roll.
    generated_trajectory_keys = [
        shape_key
        for shape_key in key_blocks
        if shape_key.name == HEM_CAPTURE_SHAPE_KEY_NAME
        or shape_key.name.startswith(HEM_TRAJECTORY_SHAPE_KEY_PREFIX)
    ]
    for shape_key in generated_trajectory_keys + [target]:
        shape_key.driver_remove("value")
        shape_key.value = 0.0
        shape_key.slider_min = 0.0
        shape_key.slider_max = 1.0

    all_hem_indices = set().union(*indices_by_group.values())
    trajectory = _capture_cloth_frames(
        {obj: (modifier, all_hem_indices, int(drag_start))}, trajectory=True
    )[obj]
    captured_points = trajectory[int(drag_start)]

    group_average_z = {}
    for group_name, weights in source_weights_by_group.items():
        total_weight = sum(weight for _vertex_index, weight in weights)
        group_average_z[group_name] = sum(
            captured_points[vertex_index].z * weight
            for vertex_index, weight in weights
        ) / total_weight

    common_target_z = (
        min(group_average_z.values()) - REAR_DRAG_DISTANCE_MM / 1000.0
    )
    group_down_mm = {
        group_name: (average_z - common_target_z) * 1000.0
        for group_name, average_z in group_average_z.items()
    }
    excessive = {
        group_name: distance_mm
        for group_name, distance_mm in group_down_mm.items()
        if distance_mm > MAX_SAFE_REAR_DRAG_DISTANCE_MM
    }
    if excessive:
        details = ", ".join(
            f"{name}={distance_mm:.1f} mm"
            for name, distance_mm in excessive.items()
        )
        raise RuntimeError(
            f"HEM equal-height drag exceeds the safe limit: {details}; "
            f"maximum is {MAX_SAFE_REAR_DRAG_DISTANCE_MM:g} mm."
        )

    inverse_world = obj.matrix_world.inverted_safe()
    trajectory_keys = []
    for trajectory_frame, frame_points in trajectory.items():
        shape_key_name = (
            HEM_CAPTURE_SHAPE_KEY_NAME
            if trajectory_frame == int(drag_start)
            else f"{HEM_TRAJECTORY_SHAPE_KEY_PREFIX}{trajectory_frame:03d}"
        )
        shape_key = key_blocks.get(shape_key_name)
        if shape_key is None:
            shape_key = obj.shape_key_add(
                name=shape_key_name,
                from_mix=False,
            )
        shape_key.driver_remove("value")
        shape_key.value = 0.0
        shape_key.slider_min = 0.0
        shape_key.slider_max = 1.0
        for vertex_index in range(len(obj.data.vertices)):
            shape_key.data[vertex_index].co = basis.data[vertex_index].co
        for vertex_index, world_point in frame_points.items():
            shape_key.data[vertex_index].co = inverse_world @ world_point

        driver = shape_key.driver_add("value").driver
        driver.type = "SCRIPTED"
        if trajectory_frame == int(drag_start):
            driver.expression = (
                f"max(0.0,min(1.0,frame-{drag_start - 1:g}))"
            )
        else:
            driver.expression = (
                f"max(0.0,1.0-abs(frame-{trajectory_frame:g}))"
            )
        trajectory_keys.append(shape_key)

    for vertex_index in range(len(obj.data.vertices)):
        target.data[vertex_index].co = basis.data[vertex_index].co

    # The trajectory keys reproduce the unforced HEM motion through frame 18.
    # This additive target then changes only Z while the fixed pin transfers the
    # grab into the Cloth solve.
    for group_name, weights in source_weights_by_group.items():
        delta_z = common_target_z - group_average_z[group_name]
        for vertex_index, _weight in weights:
            world_delta_target = obj.matrix_world @ basis.data[vertex_index].co
            world_delta_target.z += delta_z
            target.data[vertex_index].co = inverse_world @ world_delta_target

    target.driver_remove("value")
    target.value = 0.0
    target.slider_min = 0.0
    target.slider_max = 1.0
    target_driver = target.driver_add("value").driver
    target_driver.type = "SCRIPTED"
    target_driver.expression = (
        f"max(0.0,min(1.0,(frame-{drag_start:g})/"
        f"{drag_end - drag_start:g}))"
    )

    source_weights = [
        (vertex_index, weight * REAR_DRAG_VERTEX_WEIGHT)
        for group_name in HEM_DRAG_GROUP_NAMES
        for vertex_index, weight in source_weights_by_group[group_name]
    ]
    pin_group = replace_weight_group(
        obj,
        REAR_DRAG_PIN_GROUP_NAME,
        source_weights,
    )
    for modifier_name in (
        ROOF_PIN_RELEASE_MIX_MODIFIER_NAME,
        REAR_DRAG_MIX_MODIFIER_NAME,
    ):
        weight_modifier = obj.modifiers.get(modifier_name)
        if weight_modifier is not None:
            obj.modifiers.remove(weight_modifier)

    settings.driver_remove("pin_stiffness")
    settings.vertex_group_mass = pin_group.name
    settings.pin_stiffness = REAR_DRAG_PIN_STIFFNESS
    settings.use_dynamic_mesh = True

    obj["car_cover_hem_drag_schedule"] = True
    obj["car_cover_rear_drag_pin_group"] = pin_group.name
    obj["cloth_hem_drag_groups"] = ",".join(HEM_DRAG_GROUP_NAMES)
    obj["cloth_hem_capture_shape_key"] = HEM_CAPTURE_SHAPE_KEY_NAME
    obj["cloth_hem_trajectory_shape_keys"] = ",".join(
        shape_key.name for shape_key in trajectory_keys
    )
    obj["cloth_hem_drag_shape_key"] = target.name
    obj["cloth_hem_drag_capture_frame"] = drag_start
    obj["cloth_hem_drag_target_z_world"] = common_target_z
    obj["cloth_hem_drag_target_difference_mm"] = 0.0
    obj["cloth_hem_drag_tolerance_mm"] = HEM_EQUAL_HEIGHT_TOLERANCE_MM
    obj["cloth_hem_drag_start_frame"] = drag_start
    obj["cloth_hem_drag_end_frame"] = drag_end
    for group_name, average_z in group_average_z.items():
        obj[f"cloth_{group_name}_captured_average_z_world"] = average_z
        obj[f"cloth_{group_name}_dynamic_down_mm"] = group_down_mm[group_name]
    obj["cloth_roof_pin_status"] = (
        "used only for natural HEM trajectory pre-roll; final solve uses "
        f"fixed {REAR_DRAG_PIN_GROUP_NAME}"
    )

    bpy.context.scene.frame_set(bpy.context.scene.frame_start)
    bpy.context.view_layer.update()
    distances = ", ".join(
        f"{name}={distance_mm:.1f} mm"
        for name, distance_mm in group_down_mm.items()
    )
    cleared_note = (
        f", cleared {cleared_fields} old fields" if cleared_fields else ""
    )
    return target, (
        f"frame-{drag_start:g} HEM grab -> frame {drag_end:g}; {distances}; "
        f"common target Z={common_target_z:.4f} m; captured XY retained; "
        f"fixed HEM Pin follows {len(trajectory_keys)} sampled frames; "
        f"force fields OFF{cleared_note}"
    )


def remove_v24_hem_grab_artifacts(obj):
    """Remove expensive trajectory keys and cached-pin helpers from V24."""

    removed_shape_keys = 0
    shape_keys = getattr(obj.data, "shape_keys", None)
    if shape_keys is not None:
        stale_keys = [
            shape_key
            for shape_key in shape_keys.key_blocks
            if shape_key.name == HEM_CAPTURE_SHAPE_KEY_NAME
            or shape_key.name.startswith(HEM_TRAJECTORY_SHAPE_KEY_PREFIX)
        ]
        for shape_key in stale_keys:
            shape_key.driver_remove("value")
            obj.shape_key_remove(shape_key)
            removed_shape_keys += 1

    removed_modifiers = 0
    for modifier_name in (
        ROOF_PIN_RELEASE_MIX_MODIFIER_NAME,
        REAR_DRAG_MIX_MODIFIER_NAME,
        BUCKLE_MIX,
        "CC Rear Drag Weight",
    ):
        generated_modifier = obj.modifiers.get(modifier_name)
        if generated_modifier is not None and generated_modifier.type == "VERTEX_WEIGHT_MIX":
            generated_modifier.driver_remove("mask_constant")
            obj.modifiers.remove(generated_modifier)
            removed_modifiers += 1

    for group_name in (
        REAR_DRAG_PIN_GROUP_NAME,
        REAR_DRAG_WEIGHT_GROUP_NAME,
        BUCKLE_GROUP,
        "CC_REAR_DRAG_PIN",
        "CC_REAR_DRAG_WEIGHT",
    ):
        group = obj.vertex_groups.get(group_name)
        if group is not None:
            obj.vertex_groups.remove(group)

    for property_name in (
        "cloth_hem_capture_shape_key",
        "cloth_hem_trajectory_shape_keys",
        "cloth_hem_drag_capture_frame",
        "cloth_hem_drag_target_z_world",
        "cloth_hem_drag_target_difference_mm",
        "cloth_hem_drag_tolerance_mm",
        "car_cover_rear_drag_pin_group",
    ):
        if property_name in obj:
            del obj[property_name]
    return removed_shape_keys, removed_modifiers


def hem_front_extra_mm(previous_mm, difference_mm):
    """Bounded correction with a dead band; release extra pull on overshoot."""
    tolerance = HEM_EQUAL_HEIGHT_TOLERANCE_MM
    error = max(0.0, difference_mm - tolerance) + min(
        0.0, difference_mm + tolerance
    )
    return max(0.0, min(MAX_HEM_FRONT_EXTRA_MM,
                        previous_mm + HEM_HEIGHT_FEEDBACK_GAIN * error))


def measure_settled_hem_difference(obj):
    """Read semantic groups on evaluated geometry, including downstream Weld.

    Use median world Z so a single caught corner does not drive the whole hem.
    Never map base vertex indices onto the welded/subdivided output.
    """
    scene = bpy.context.scene
    if not ENABLE_HEM_HEIGHT_FEEDBACK or not ENABLE_HEM_DRAG:
        return None
    cloth = next((m for m in obj.modifiers if m.type == "CLOTH"), None)
    if cloth is None or scene.frame_current < scene.frame_start + HEM_DRAG_SETTLE_END:
        print(f"  [CC HEM] {obj.name}: run again on the settled final frame "
              "to measure front/rear height; keeping previous correction")
        return None
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    heights = []
    for name in HEM_DRAG_GROUP_NAMES:
        points = vertex_group_world_points(evaluated, name)
        if not points:
            print(f"  [CC HEM] {obj.name}: cannot measure {name}; keeping correction")
            return None
        values = sorted(point.z for point in points)
        middle = len(values) // 2
        heights.append((values[middle] + values[(len(values) - 1) // 2]) * 0.5)
    difference = (heights[0] - heights[1]) * 1000.0
    obj["cloth_hem_measured_difference_mm"] = difference
    obj["cloth_hem_measurement_frame"] = scene.frame_current
    print(f"  [CC HEM] {obj.name}: front/rear median Z="
          f"{heights[0]:.4f}/{heights[1]:.4f} m, gap={difference:.1f} mm")
    return difference


def configure_hem_dynamic_drag(obj, modifier, measured_difference_mm=None):
    """Apply equal HEM tension, then a collision-safe front/rear level trim."""

    cleared_fields = clear_legacy_rear_pull_fields(obj)
    cleared_fields += clear_hem_down_fields(obj)
    disable_rear_drag(obj, modifier)
    removed_keys, removed_modifiers = remove_v24_hem_grab_artifacts(obj)

    settings = modifier.settings
    if hasattr(settings, "use_dynamic_mesh"):
        settings.use_dynamic_mesh = False
    if not ENABLE_HEM_DRAG:
        return None, f"disabled; cleared {cleared_fields} old fields"
    if not hasattr(settings, "use_dynamic_mesh"):
        return None, "Blender Cloth Dynamic Mesh is unavailable"
    tension_by_group = {
        FRONT_DRAG_GROUP_NAME: HEM_FRONT_TENSION_DISTANCE_MM,
        REAR_DRAG_GROUP_NAME: HEM_REAR_TENSION_DISTANCE_MM,
    }
    invalid_tension = [
        f"{group_name}={distance_mm:g}"
        for group_name, distance_mm in tension_by_group.items()
        if not 0.0 <= distance_mm <= MAX_SAFE_HEM_TENSION_DISTANCE_MM
    ]
    if invalid_tension:
        raise RuntimeError(
            "HEM tension must stay between 0 and "
            f"{MAX_SAFE_HEM_TENSION_DISTANCE_MM:g} mm; invalid "
            + ", ".join(invalid_tension)
        )
    if HEM_FRONT_TENSION_DISTANCE_MM <= HEM_REAR_TENSION_DISTANCE_MM:
        raise RuntimeError(
            "HEM leveling requires more front tension than rear tension"
        )
    expected_front = HEM_TENSION_DISTANCE_MM + HEM_LEVELING_BIAS_MM
    expected_rear = HEM_TENSION_DISTANCE_MM - HEM_LEVELING_BIAS_MM
    if (
        abs(HEM_FRONT_TENSION_DISTANCE_MM - expected_front) > 1.0e-6
        or abs(HEM_REAR_TENSION_DISTANCE_MM - expected_rear) > 1.0e-6
    ):
        raise RuntimeError(
            "Front/rear HEM totals must equal base tension +/- leveling bias"
        )

    source_weights_by_group = {
        group_name: source_group_vertex_weights(obj, group_name)
        for group_name in HEM_DRAG_GROUP_NAMES
    }
    missing_groups = [
        group_name
        for group_name, weights in source_weights_by_group.items()
        if not weights
    ]
    if missing_groups:
        return None, (
            "requires both HEM groups; missing or empty "
            + " / ".join(missing_groups)
        )
    group_indices = {
        group_name: {vertex_index for vertex_index, _weight in weights}
        for group_name, weights in source_weights_by_group.items()
    }
    overlap = group_indices[FRONT_DRAG_GROUP_NAME].intersection(
        group_indices[REAR_DRAG_GROUP_NAME]
    )
    if overlap:
        raise RuntimeError(
            f"HEM_FRONT / HEM_REAR overlap on {len(overlap)} vertices; "
            "leveling directions would be ambiguous"
        )

    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    key_blocks = obj.data.shape_keys.key_blocks
    basis = key_blocks[0]
    base_target = key_blocks.get(REAR_DRAG_SHAPE_KEY_NAME)
    if base_target is None:
        base_target = obj.shape_key_add(
            name=REAR_DRAG_SHAPE_KEY_NAME,
            from_mix=False,
        )
    level_target = key_blocks.get(HEM_LEVEL_SHAPE_KEY_NAME)
    if level_target is None:
        level_target = obj.shape_key_add(
            name=HEM_LEVEL_SHAPE_KEY_NAME,
            from_mix=False,
        )

    for shape_key in (base_target, level_target):
        shape_key.driver_remove("value")
        shape_key.value = 0.0
        shape_key.slider_min = 0.0
        shape_key.slider_max = 1.0
        for vertex_index in range(len(obj.data.vertices)):
            shape_key.data[vertex_index].co = basis.data[vertex_index].co

    inverse_world = obj.matrix_world.inverted_safe()
    for group_name, weights in source_weights_by_group.items():
        level_direction = (
            -1.0 if group_name == FRONT_DRAG_GROUP_NAME else 1.0
        )
        for vertex_index, weight in weights:
            basis_world = obj.matrix_world @ basis.data[vertex_index].co

            base_world = basis_world.copy()
            base_world.z -= (
                HEM_TENSION_DISTANCE_MM * weight / 1000.0
            )
            base_target.data[vertex_index].co = inverse_world @ base_world

            level_world = basis_world.copy()
            level_world.z += (
                level_direction * HEM_LEVELING_BIAS_MM * weight / 1000.0
            )
            level_target.data[vertex_index].co = inverse_world @ level_world

    frames = staged_frames()
    drag_start = float(frames["hem_drag_start"])
    drag_end = float(frames["hem_drag_end"])
    level_start = float(frames["hem_level_start"])
    level_end = float(frames["hem_level_end"])
    if drag_end <= drag_start:
        raise RuntimeError("HEM tension requires a positive frame range")
    if not drag_start < level_start < level_end:
        raise RuntimeError("HEM leveling requires a positive late frame range")
    if level_end > frames["hem_drag_settle_end"]:
        raise RuntimeError("HEM leveling must finish before the settle frame")
    progress = (
        f"max(0.0,min(1.0,(frame-{drag_start:g})/"
        f"{drag_end - drag_start:g}))"
    )
    driver = base_target.driver_add("value").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"({progress})*({progress})*(3.0-2.0*({progress}))"
    )
    level_progress = (
        f"max(0.0,min(1.0,(frame-{level_start:g})/"
        f"{level_end - level_start:g}))"
    )
    driver = level_target.driver_add("value").driver
    driver.type = "SCRIPTED"
    driver.expression = (
        f"({level_progress})*({level_progress})*"
        f"(3.0-2.0*({level_progress}))"
    )

    # Freeze measured feedback into a deterministic driver schedule. No live
    # handler mutates the rest mesh while Cloth is evaluating or reading cache.
    extra_mm = float(obj.get("cloth_hem_front_extra_mm", 0.0))
    if not ENABLE_HEM_HEIGHT_FEEDBACK:
        extra_mm = 0.0
    elif measured_difference_mm is not None:
        extra_mm = hem_front_extra_mm(extra_mm, measured_difference_mm)
    extra_mm = max(0.0, min(MAX_HEM_FRONT_EXTRA_MM, extra_mm))
    correction = key_blocks.get(HEM_FEEDBACK_SHAPE_KEY_NAME)
    if correction is None:
        correction = obj.shape_key_add(name=HEM_FEEDBACK_SHAPE_KEY_NAME, from_mix=False)
    correction.driver_remove("value")
    correction.relative_key = basis
    correction.value = 0.0
    for vertex_index in range(len(obj.data.vertices)):
        correction.data[vertex_index].co = basis.data[vertex_index].co
    for vertex_index, weight in source_weights_by_group[FRONT_DRAG_GROUP_NAME]:
        point = obj.matrix_world @ basis.data[vertex_index].co
        point.z -= extra_mm * weight / 1000.0
        correction.data[vertex_index].co = inverse_world @ point
    correction_driver = correction.driver_add("value").driver
    correction_driver.type = "SCRIPTED"
    correction_driver.expression = driver.expression
    obj["cloth_hem_front_extra_mm"] = extra_mm
    print(f"  [CC HEM] {obj.name}: additional front rest-tension={extra_mm:.1f} mm "
          f"(limit {MAX_HEM_FRONT_EXTRA_MM:g} mm); replay from Scene Start")

    settings.use_dynamic_mesh = True
    obj["car_cover_hem_drag_schedule"] = True
    obj["cloth_hem_drag_groups"] = ",".join(HEM_DRAG_GROUP_NAMES)
    obj["cloth_hem_drag_shape_key"] = base_target.name
    obj["cloth_hem_level_shape_key"] = level_target.name
    obj["cloth_hem_tension_distance_mm"] = HEM_TENSION_DISTANCE_MM
    obj["cloth_hem_leveling_bias_mm"] = HEM_LEVELING_BIAS_MM
    obj["cloth_hem_front_tension_distance_mm"] = (
        HEM_FRONT_TENSION_DISTANCE_MM
    )
    obj["cloth_hem_rear_tension_distance_mm"] = (
        HEM_REAR_TENSION_DISTANCE_MM
    )
    obj["cloth_hem_leveling_differential_mm"] = (
        HEM_FRONT_TENSION_DISTANCE_MM - HEM_REAR_TENSION_DISTANCE_MM
    )
    obj["cloth_hem_drag_start_frame"] = drag_start
    obj["cloth_hem_drag_end_frame"] = drag_end
    obj["cloth_hem_level_start_frame"] = level_start
    obj["cloth_hem_level_end_frame"] = level_end

    bpy.context.scene.frame_set(bpy.context.scene.frame_start)
    bpy.context.view_layer.update()
    cleanup_notes = []
    if cleared_fields:
        cleanup_notes.append(f"cleared {cleared_fields} fields")
    if removed_keys:
        cleanup_notes.append(f"removed {removed_keys} V24 trajectory keys")
    if removed_modifiers:
        cleanup_notes.append(
            f"removed {removed_modifiers} V24 weight modifiers"
        )
    cleanup_note = (
        f"; {', '.join(cleanup_notes)}" if cleanup_notes else ""
    )
    group_counts = ", ".join(
        f"{group_name}={len(weights)}"
        for group_name, weights in source_weights_by_group.items()
    )
    return base_target, (
        f"base Z tension {drag_start:g}->{drag_end:g}, "
        f"down {HEM_TENSION_DISTANCE_MM:g} mm; level trim "
        f"{level_start:g}->{level_end:g}; final front/rear "
        f"{HEM_FRONT_TENSION_DISTANCE_MM:g}/"
        f"{HEM_REAR_TENSION_DISTANCE_MM:g} mm ({group_counts}); "
        f"HEM Pin OFF; collision/slide remain active; force fields OFF"
        f"{cleanup_note}"
    )


def hem_band_distances(adjacency, seeds, width, positions):
    """Bounded surface-edge Dijkstra; adjacency excludes sewing connectors."""
    distances = {i: 0.0 for i in seeds}
    queue = [(0.0, i) for i in seeds]
    heapq.heapify(queue)
    while queue:
        distance, i = heapq.heappop(queue)
        if distance != distances[i]:
            continue
        for j in adjacency[i]:
            length = (positions[i] - positions[j]).length
            candidate = distance + length
            if candidate < width and candidate < distances.get(j, float("inf")):
                distances[j] = candidate
                heapq.heappush(queue, (candidate, j))
    return distances


def hem_band_weight(distance, width):
    u = max(0.0, min(1.0, distance / width))
    return 1.0 - u * u * (3.0 - 2.0 * u)


def configure_foam_stiffness(obj, settings):
    """Retain stiff stitched turns while letting broad spans settle under load."""
    if "cloth_foam_edge_band_mm" in obj:
        settings.driver_remove("tension_stiffness")
    firm = dict(source_group_vertex_weights(obj, FIRM_GROUP))
    if not firm:
        if obj.get("cloth_foam_edge_band_mm") is not None:
            for name in (FOAM_BEND_GROUP, FOAM_TENSION_GROUP):
                group = obj.vertex_groups.get(name)
                if group is not None:
                    obj.vertex_groups.remove(group)
            del obj["cloth_foam_edge_band_mm"]
        return False

    width = FOAM_EDGE_BAND_MM / 1000
    seams = {i for edge in obj.data.edges if edge.is_loose for i in edge.vertices if i in firm}
    world = [obj.matrix_world @ v.co for v in obj.data.vertices]
    distances = hem_band_distances(panel_adjacency(obj), seams, width, world)
    # Map Oxford back to its usual tension at the end of the ramp.
    oxford = (TENSION_STIFFNESS - FOAM_FACE_TENSION) / (FIRM_TENSION_STIFFNESS - FOAM_FACE_TENSION)
    tension = dict.fromkeys(range(len(world)), oxford)
    bend = {}
    for i, weight in firm.items():
        edge = hem_band_weight(distances.get(i, width), width)
        bend[i] = weight * (FOAM_FACE_BEND_WEIGHT + (1 - FOAM_FACE_BEND_WEIGHT) * edge)
        tension[i] = oxford + weight * (edge - oxford)
    replace_weight_group(obj, FOAM_BEND_GROUP, bend.items())
    replace_weight_group(obj, FOAM_TENSION_GROUP, tension.items())
    settings.vertex_group_structural_stiffness = FOAM_TENSION_GROUP
    settings.tension_stiffness = FOAM_FACE_TENSION
    settings.tension_stiffness_max = FIRM_TENSION_STIFFNESS
    settings.compression_stiffness_max = COMPRESSION_STIFFNESS
    # Keep the top from catching on the bonnet during sew-in. Let the broad
    # faces yield as the hem takes up tension, keeping seam weights at 1.
    frames = staged_frames()
    start = frames["sewing_ramp_end"]
    span = frames["sewing_release_end"] - start
    driver = settings.driver_add("tension_stiffness").driver
    driver.expression = (
        f"{TENSION_STIFFNESS:g}-({TENSION_STIFFNESS:g}-{FOAM_FACE_TENSION:g})"
        f"*max(0,min(1,(frame-{start})/{span}))"
    )
    obj["cloth_foam_edge_band_mm"] = FOAM_EDGE_BAND_MM
    return True


def prepare_hem_shrink(obj):
    """Read-only preflight, run for all selected objects before any mutation."""
    owned = bool(obj.get("cloth_hem_shrink_owned", False))
    cloth = next((m for m in obj.modifiers if m.type == "CLOTH"), None)
    if cloth and cloth.point_cache.is_baked:
        raise RuntimeError(f"{obj.name}: free the Cloth bake before setup.")
    if not ENABLE_HEM_SHRINK:
        return {}
    if ENABLE_HEM_DRAG:
        raise RuntimeError("Disable legacy dynamic-rest HEM drag before HEM shrink.")
    factors = (HEM_SHRINK_FRONT_FACTOR, HEM_SHRINK_REAR_FACTOR, HEM_SHRINK_SIDE_FACTOR, HEM_SHRINK_SIDE_FACTOR)
    if any(not math.isfinite(x) or not 0 <= x < 1 for x in factors):
        raise ValueError("HEM shrink factors must be finite and in [0, 1).")
    if not (math.isfinite(HEM_SHRINK_BAND_WIDTH_MM) and HEM_SHRINK_BAND_WIDTH_MM > 0):
        raise ValueError("HEM shrink band width must be positive and finite.")
    if not 0 <= HEM_SHRINK_START_OFFSET < HEM_SHRINK_END_OFFSET < SIMULATION_END_OFFSET:
        raise ValueError("HEM shrink timing must leave a final settling interval.")
    if obj.vertex_groups.get(HEM_SHRINK_GROUP_NAME) and not owned:
        raise RuntimeError(f"{obj.name}: reserved shrink group already exists.")
    if cloth:
        settings = cloth.settings
        if settings.vertex_group_shrink not in ("", HEM_SHRINK_GROUP_NAME):
            raise RuntimeError(f"{obj.name}: another shrink group is already bound.")
        paths = {settings.path_from_id(p) for p in ("shrink_min", "shrink_max", "vertex_group_shrink")}
        animation = obj.animation_data
        if animation:
            actions = [animation.action] if animation.action else []
            actions += [strip.action for track in animation.nla_tracks for strip in track.strips if strip.action]
            curves = []
            for action in actions:
                curves.extend(getattr(action, "fcurves", ()))
                for layer in getattr(action, "layers", ()):
                    for strip in layer.strips:
                        for bag in getattr(strip, "channelbags", ()):
                            curves.extend(bag.fcurves)
            if any(c.data_path in paths for c in curves):
                raise RuntimeError(f"{obj.name}: existing shrink keyframes conflict with setup.")
            expected = obj.get("cloth_hem_shrink_expression", "")
            for curve in animation.drivers:
                if curve.data_path in paths and not (
                    owned and curve.data_path == settings.path_from_id("shrink_max")
                    and curve.driver.expression == expected
                ):
                    raise RuntimeError(f"{obj.name}: existing shrink driver conflicts with setup.")
        if not owned and (settings.shrink_min != 0 or settings.shrink_max != 0):
            raise RuntimeError(f"{obj.name}: existing shrink settings conflict with setup.")
    peak = max(factors)
    if peak == 0:
        return {}
    groups = group_members(obj, ("PANEL_TOP", HEM_SHRINK_FRONT_GROUP, HEM_SHRINK_REAR_GROUP,
                                *PERIMETER_GROUPS[2:]), threshold=0.0)

    def members(name):
        result = groups[name]
        if not result:
            raise RuntimeError(f"{obj.name}: missing or empty vertex group {name}.")
        return result
    top = members("PANEL_TOP")
    seeds = [members(HEM_SHRINK_FRONT_GROUP), members(HEM_SHRINK_REAR_GROUP)]
    if any(not seed <= top for seed in seeds):
        raise RuntimeError(f"{obj.name}: TOP hems must belong entirely to PANEL_TOP.")
    for name in PERIMETER_GROUPS[2:]:
        seeds.append(members(name) if obj.vertex_groups.get(name) else set())
    # Walk face edges only. Panel meshes are disconnected except for loose sewing springs.
    # Mesh edges are unique. Only compute lengths reached by the bounded walk.
    world = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    adjacency = panel_adjacency(obj)
    if any(not adjacency[i] for seed in seeds for i in seed):
        raise RuntimeError(f"{obj.name}: HEM has vertices disconnected from TOP faces.")
    width = HEM_SHRINK_BAND_WIDTH_MM / 1000.0
    weights = {}
    for seed, factor in zip(seeds, factors):
        for i, distance in hem_band_distances(adjacency, seed, width, world).items():
            weight = hem_band_weight(distance, width) * factor / peak
            if weight > 0:
                weights[i] = max(weights.get(i, 0.0), weight)
    return weights


def configure_hem_shrink(obj, cloth, weights):
    """Rebuild only our own group/driver; leave dynamic-rest-mesh mode unchanged."""
    settings = cloth.settings
    owned = bool(obj.get("cloth_hem_shrink_owned", False))
    if owned:
        settings.driver_remove("shrink_max")
        settings.vertex_group_shrink = ""
        settings.shrink_min = settings.shrink_max = 0.0
        old = obj.vertex_groups.get(HEM_SHRINK_GROUP_NAME)
        if old:
            obj.vertex_groups.remove(old)
        obj["cloth_hem_shrink_owned"] = False
        obj["cloth_hem_shrink_expression"] = ""
    if not ENABLE_HEM_SHRINK or not weights:
        return "OFF"
    group = obj.vertex_groups.new(name=HEM_SHRINK_GROUP_NAME)
    for index, weight in weights.items():
        group.add([index], weight, "REPLACE")
    settings.vertex_group_shrink = group.name
    settings.shrink_min = settings.shrink_max = 0.0
    scene = bpy.context.scene
    start = scene.frame_start + HEM_SHRINK_START_OFFSET
    end = scene.frame_start + HEM_SHRINK_END_OFFSET
    peak = max(HEM_SHRINK_FRONT_FACTOR, HEM_SHRINK_REAR_FACTOR, HEM_SHRINK_SIDE_FACTOR)
    t = f"max(0.0,min(1.0,(frame-{start})/{end-start}))"
    expression = f"{peak!r}*({t})*({t})*(3.0-2.0*({t}))"
    driver = settings.driver_add("shrink_max").driver
    driver.type = "SCRIPTED"
    driver.expression = expression
    obj["cloth_hem_shrink_owned"] = True
    obj["cloth_hem_shrink_expression"] = expression
    status = (f"front/rear/side={HEM_SHRINK_FRONT_FACTOR:g}/{HEM_SHRINK_REAR_FACTOR:g}/{HEM_SHRINK_SIDE_FACTOR:g}; "
              f"ramp={start}->{end}; hold through {scene.frame_start + SIMULATION_END_OFFSET}; "
              f"band={HEM_SHRINK_BAND_WIDTH_MM:g}mm; vertices={len(weights)}")
    print(f"[CC HEM SHRINK] {obj.name}: {status}")
    return status


def apply_preset(obj, measured_difference_mm=None, hem_shrink_weights=None):
    """Apply the embedded preset to one mesh object."""

    proxy_reason = collision_proxy_reason(obj)
    if proxy_reason is not None:
        raise RuntimeError(
            f"Refusing to apply Cloth to collision proxy '{obj.name}': "
            f"{proxy_reason}"
        )

    # Validate connector topology before creating or changing physics. Raising
    # here leaves a bad mesh untouched and prevents a stronger sewing force
    # from amplifying a many-to-one "black hole" connection.
    if hem_shrink_weights is None:
        hem_shrink_weights = prepare_hem_shrink(obj)
    report_sewing_preflight(obj)

    modifier = get_or_create_cloth_modifier(obj)
    settings = modifier.settings
    collision = modifier.collision_settings
    point_cache = getattr(modifier, "point_cache", None)
    was_baked = bool(getattr(point_cache, "is_baked", False))

    if point_cache is not None and not was_baked:
        point_cache.frame_start = bpy.context.scene.frame_start
        point_cache.frame_end = (
            bpy.context.scene.frame_start + SIMULATION_END_OFFSET
        )

    # General simulation
    steps = QUALITY_STEPS
    if (ENABLE_ROOF_PIN_DURING_SIMULATION and obj.get("cc_level", True)
            and obj.get("cloth_panel_count") and placement_vehicle(obj)):
        steps = min(steps, GUIDED_STEPS)
    fast = bool(obj.get("cc_fast", False))
    vehicle = placement_vehicle(obj)
    steps = PREVIEW_STEPS if fast else steps
    # Resolve sliding over small protrusions without changing material or timing.
    if vehicle and vehicle.get("cc_open_mirror_pair", False):
        steps = max(steps, OPEN_MIRROR_STEPS)
    settings.quality = steps
    obj["cloth_quality_steps"] = settings.quality
    settings.time_scale = TIME_SCALE
    settings.tension_stiffness = TENSION_STIFFNESS
    settings.compression_stiffness = COMPRESSION_STIFFNESS
    foam = configure_foam_stiffness(obj, settings)
    mass = MASS_PER_VERTEX * FOAM_COVER_MASS_FACTOR if foam else MASS_PER_VERTEX
    settings.mass = mass
    settings.air_damping = AIR_DAMPING
    if foam:
        drag = (FOAM_PREVIEW_AIR_DAMPING_PER_KG if fast
                else FOAM_AIR_DAMPING_PER_KG)
        settings.air_damping = max(AIR_DAMPING, drag * mass)

    settings.shear_stiffness = SHEAR_STIFFNESS
    settings.bending_stiffness = BENDING_STIFFNESS
    settings.bending_model = BENDING_MODEL

    settings.tension_damping = TENSION_DAMPING
    settings.compression_damping = COMPRESSION_DAMPING
    settings.shear_damping = SHEAR_DAMPING
    settings.bending_damping = FOAM_COVER_BENDING_DAMPING if foam else BENDING_DAMPING

    # The cover has an open hem, so closed-volume Cloth Pressure can leak and
    # propel the mesh. V7 keeps pressure disabled and uses bounded temporary
    # radial fields for open-cover expansion instead.
    if hasattr(settings, "use_pressure"):
        settings.use_pressure = False

    # Sewing
    settings.use_sewing_springs = ENABLE_SEWING
    # sewing_force_max is a force cap, not a breaking threshold. Ramping the
    # cap prevents an initial snap while the Sewing Springs remain connected.
    sewing_status = configure_sewing_force_driver(obj, modifier)
    obj["cloth_sewing_status"] = sewing_status
    obj["cloth_bending_status"] = configure_bending_stiffness_driver(
        obj,
        modifier,
    )
    obj["cloth_gravity_status"] = configure_gravity_driver(modifier)

    # Automatic anchors settle onto the vehicle when the ray tests find its roof.
    # Snapshot only source groups for this cover. Never reuse across edits or vehicles.
    names = {PIN_GROUP_NAME, "PANEL_CENTER", *PERIMETER_GROUPS[:2], *semantic_top_group_names(obj)}
    names.update(g.name for g in obj.vertex_groups if g.name.startswith(("PANEL_LEFTEND", "PANEL_RIGHTEND"))
                 or re.fullmatch(r"S\d+_(UPPER|LOWER)(WHITE|GREY)", g.name))
    members = group_members(obj, names)
    pin_group, pin_indices, pin_group_status = ensure_roof_pin_group(obj, members)
    roof_pin_status = configure_roof_pin_driver(
        obj,
        modifier,
        pin_group,
        pin_indices,
        members,
    )
    has_pin_reference = bool(settings.vertex_group_mass)
    obj["cloth_roof_pin_group_status"] = pin_group_status
    obj["cloth_roof_pin_status"] = roof_pin_status

    # Cloth-to-vehicle collision
    collision.driver_remove("use_collision")
    collision.use_collision = ENABLE_OBJECT_COLLISION
    collision.collision_quality = COLLISION_QUALITY
    collision.distance_min = OBJECT_COLLISION_DISTANCE_MM / 1000.0
    collision.friction = OBJECT_COLLISION_FRICTION
    collision_collection, colliders, collision_scope = resolve_collision_scope(obj)
    collision.collection = collision_collection
    for collider in colliders:
        collider.collision.cloth_friction = COLLIDER_SURFACE_FRICTION
    obj["cloth_collision_collection"] = (
        collision.collection.name if collision.collection is not None else "SCENE"
    )
    obj["cloth_collision_scope"] = collision_scope
    obj["cloth_collision_objects"] = ", ".join(
        collider.name for collider in colliders
    )
    obj["cloth_collider_surface_friction"] = COLLIDER_SURFACE_FRICTION

    # Cloth-to-cloth collision
    collision.self_distance_min = SELF_COLLISION_DISTANCE_MM / 1000.0
    collision.self_friction = SELF_COLLISION_FRICTION
    obj["cloth_self_collision_status"] = configure_self_collision_driver(
        obj,
        modifier,
    )

    # V21 is deliberately isolated from every scene Force/Wind effector, not
    # only the generated objects. This prevents untagged or stale fields from
    # continuing to influence the cloth after cleanup.
    effector_weights = getattr(settings, "effector_weights", None)
    if effector_weights is not None:
        effector_weights.force = 1.0 if ENABLE_STAGED_EXPANSION else 0.0
        if hasattr(effector_weights, "wind"):
            effector_weights.wind = 1.0 if ENABLE_TOP_DOWN_GUIDE else 0.0

    # This changes only display normals, not simulation geometry or Fit data.
    if SHADE_SMOOTH:
        for polygon in obj.data.polygons:
            polygon.use_smooth = True

    # Display-only seam line derived from semantic seam vertex groups. Apply
    # it before the downstream Weld/Subsurf setup; it remains a mesh attribute
    # and never changes modifier topology or Cloth input.
    obj["cloth_seam_texture_status"] = configure_seam_texture(obj)

    weld_status = configure_post_cloth_seam_weld(obj, modifier)
    obj["cloth_post_seam_weld_status"] = weld_status

    if ENABLE_DISPLAY_SUBSURF:
        get_or_create_display_subsurf(obj)

    # Store enough metadata in the .blend file to identify the exact preset.
    obj["cloth_preset"] = PRESET_NAME
    obj["cloth_material_preset"] = FOAM_PRESET_NAME if foam else MATERIAL_PRESET_NAME
    obj["cloth_preset_embedded"] = True
    obj["cloth_mesh_edge_target_mm"] = MESH_EDGE_TARGET_MM
    obj["cloth_mass"] = mass
    obj["cloth_tension"] = TENSION_STIFFNESS
    obj["cloth_compression"] = COMPRESSION_STIFFNESS
    obj["cloth_shear"] = SHEAR_STIFFNESS
    obj["cloth_bending"] = BENDING_STIFFNESS
    obj["cloth_shade_smooth"] = SHADE_SMOOTH
    grip = FRONT_WRAP_GRIP_WEIGHT if obj["cloth_front_wrap"] else ROOF_CONTACT_WEIGHT
    obj["cloth_pin_vertex_weight"] = (
        (grip if obj["cloth_roof_surface_contact"] else PIN_VERTEX_WEIGHT)
        if has_pin_reference else 0.0
    )

    top_down_object, top_down_status = configure_top_down_guide(obj)

    expansion_objects, expansion_status = configure_expansion_fields(
        obj,
        has_pin_reference,
    )

    rear_drag_target, rear_drag_status = configure_hem_dynamic_drag(
        obj, modifier, measured_difference_mm
    )

    obj["cloth_hem_shrink_status"] = configure_hem_shrink(
        obj, modifier, hem_shrink_weights
    )
    # The free drape must use the same rest pattern and animated shrink as replay.
    if obj.data.shape_keys and (flat := obj.data.shape_keys.key_blocks.get("Flat pattern (1:1)")):
        settings.rest_shape_key = flat
    return (
        was_baked,
        has_pin_reference,
        top_down_object,
        top_down_status,
        expansion_objects,
        expansion_status,
        rear_drag_target,
        rear_drag_status,
    )



# A short free drape gives each hem vertex a position on this particular car.
# Offsets are relative to Scene Start. Standard sewing springs need more time
# to close the end panels before they can carry the weight of the hem.
ENABLE_HEM_LEVEL_FEEDBACK = True
HEM_PULL_REINFORCED = (9, 7, 12, 0.95)  # sample, start, end, spring weight
HEM_PULL_STANDARD = (11, 9, 13, 0.70)
HEM_PULL_LIMIT_MM = 230.0
HEM_PULL_EXTRA_MM = 20.0
HEM_LIVE_KEY = "CC_HEM_LIVE_LEVEL"
# On foam covers let the two skirts give while the ends wrap the bumpers.
FOAM_SIDE_PULL_FACTOR = 0.76
HEM_TUCK_MM = 160.0
HEM_UNDERSIDE_CLEARANCE_MM = 85.0
# Only for the forward-biased roof grip. The rear must still be able to
# reach its lip after giving up length. These are limits on spring goals.
FRONT_WRAP_DROP_MM = 525.0
FRONT_WRAP_REAR_DROP_MM = 350.0
FRONT_WRAP_WEIGHT = 0.97
# Keep some side load to avoid tensioning the centre across the windscreen.
FRONT_WRAP_SIDE_FACTOR = 0.92
FRONT_WRAP_TUCK_MM = 130.0
FRONT_WRAP_CORNER_MM = 60.0

# 000 loads a fresh namespace per import. Only its quick preview overrides
# the 15-frame preset. Leave one frame after the tuck for settling.
SVG_QUICK_PREVIEW = dict(
    PRESET_NAME="CarCover_10F_V39_SoftHem",
    SIMULATION_END_OFFSET=9, TIME_SCALE=4.1,
    BENDING_RECOVERY_START=1, BENDING_RECOVERY_END=3,
    SEWING_RAMP_END=3, SEWING_RELEASE_START=5, SEWING_RELEASE_END=7,
    GRAVITY_RAMP_END=3, ROOF_SETTLE_FRAMES=2,
    ROOF_PIN_HOLD_END=5, ROOF_PIN_RELEASE_END=8,
    HEM_SHRINK_START_OFFSET=4, HEM_SHRINK_END_OFFSET=7,
    HEM_SHRINK_FRONT_FACTOR=0.29, HEM_SHRINK_REAR_FACTOR=0.29,
    HEM_SHRINK_SIDE_FACTOR=0.12, SEAM_WELD_ENABLE_OFFSET=7,
    HEM_PULL_REINFORCED=(6, 4, 8, 0.88), HEM_PULL_STANDARD=(7, 5, 8, 0.65),
    FRONT_WRAP_WEIGHT=0.91, HEM_PULL_LIMIT_MM=210.0,
    HEM_DRAG_START=3, HEM_DRAG_END=7, HEM_LEVEL_START=6,
    HEM_LEVEL_END=8, HEM_DRAG_SETTLE_END=9,
    OBJECT_COLLISION_DISTANCE_MM=13.0,
)


def hem_pull_targets(heights, floor_z):
    """Use the lower fifth percentile to ignore isolated low folds, in world metres."""
    ordered = sorted(heights.values())
    if not ordered or not all(math.isfinite(z) for z in ordered):
        raise RuntimeError("下摆预模拟没有得到有效高度，请检查车衣与碰撞体。")
    low = ordered[int(0.05 * (len(ordered) - 1))]
    target = max(floor_z + OBJECT_COLLISION_DISTANCE_MM / 1000, low - HEM_PULL_EXTRA_MM / 1000)
    # Never lift an already low corner or stretch a caught segment to the floor.
    return target, {i: min(z, max(target, z - HEM_PULL_LIMIT_MM / 1000))
                    for i, z in heights.items()}


def foam_end_goals(body, floor_z, points, ends, goals, *, front_wrap=False):
    """Lower the end goals as needed, then tuck toward the opposite end.

    Probe upward along each proposed path in world space. A wheel, a low
    lip or a missed bumper must not pull a spring through the collider.
    """
    if not all(ends) or ends[0] & ends[1]:
        return {}
    centers = [sum((points[i] for i in ids), Vector()) / len(ids) for ids in ends]
    axis = centers[1] - centers[0]
    axis.z = 0
    if axis.length < 2 * HEM_TUCK_MM / 1000:
        return {}
    axis.normalize()
    across = Vector((-axis.y, axis.x, 0))
    local = body.matrix_world.inverted_safe()
    up = local.to_3x3() @ Vector((0, 0, 1))
    offsets = {}
    for ids, direction in zip(ends, (axis, -axis)):
        drop = HEM_PULL_LIMIT_MM
        tuck, corner = HEM_TUCK_MM, 0.0
        if front_wrap:
            if ids is ends[0]:
                drop = FRONT_WRAP_DROP_MM
                tuck, corner = FRONT_WRAP_TUCK_MM, FRONT_WRAP_CORNER_MM
            else:
                drop = FRONT_WRAP_REAR_DROP_MM
        lateral = {i: points[i].dot(across) for i in ids}
        left, right = min(lateral.values()), max(lateral.values())
        for i, x in lateral.items():
            # Fade into the side seams over the last few stitch intervals.
            travel = max(corner / 1000, min(tuck / 1000, x - left, right - x))
            if travel <= 0:
                continue
            point = points[i]
            lower_bound = max(floor_z + OBJECT_COLLISION_DISTANCE_MM / 1000,
                              point.z - drop / 1000)
            for step in range(1, 5):
                offset = direction * (travel * step / 4)
                origin = point + offset
                origin.z = floor_z - 0.01
                hit, loc, _, _ = body.ray_cast(local @ origin, up)
                if not hit:
                    continue
                clearance = (body.matrix_world @ loc).z - HEM_UNDERSIDE_CLEARANCE_MM / 1000
                if clearance < lower_bound:
                    break
                goals[i] = min(goals[i], clearance)
                offsets[i] = offset
    return offsets


BUCKLE_GROUP = "CC_HEM_BUCKLES"
BUCKLE_MIX = "CC Buckle Pull"
BUCKLE_RADIUS_MM = 250.0
BUCKLE_EXTRA_MM = 120.0
BUCKLE_LIMIT_MM = 340.0
BUCKLE_WEIGHT = 0.98


def hem_buckle_weights(obj, sides):
    """Find the centre crossing on each marked hem edge, even on coarse meshes."""
    mesh = obj.data
    seeds = set()
    for kind, shape in _mark_shapes(obj).items():
        if shape not in (MARK_SHAPE_SEMICIRCLE, MARK_SHAPE_BUCKLE):
            continue
        attr = mesh.attributes.get(MARK_ATTRIBUTE_PREFIX + kind)
        if attr is None or attr.domain != "CORNER" or attr.data_type != "FLOAT2":
            continue
        # UVs are per face. Ignore half-circles on other panels and never
        # interpolate across two separately drawn marks.
        for face in mesh.polygons:
            loops = face.loop_indices
            for n, loop in enumerate(loops):
                i = mesh.loops[loop].vertex_index
                if i not in sides:
                    continue
                prev = loops[n - 1]
                j = mesh.loops[prev].vertex_index
                if j not in sides:
                    continue
                u, v = attr.data[loop].vector
                x, y = attr.data[prev].vector
                if max(v, y) >= MARK_OUTSIDE or u * x > 0:
                    continue
                seeds.add(i if abs(u) <= abs(x) else j)
    if not seeds:
        return {}
    # Walk along the hem, independent of the car orientation and folded pose.
    adjacency = panel_adjacency(obj)
    for i in sides:
        adjacency[i] = [j for j in adjacency[i] if j in sides]
    positions = {i: obj.matrix_world @ mesh.vertices[i].co for i in sides}
    radius = BUCKLE_RADIUS_MM / 1000
    distances = hem_band_distances(adjacency, seeds, radius, positions)
    return {i: BUCKLE_WEIGHT * hem_band_weight(d, radius) for i, d in distances.items()}


def _prepare_hem_sample(obj, requests, vehicles):
    """Schedule only fitted, enabled covers with a usable perimeter."""
    keys = obj.data.shape_keys
    if keys:
        for old in list(keys.key_blocks):
            if old.name.startswith(HEM_LIVE_KEY):
                old.driver_remove("value")
                obj.shape_key_remove(old)
    for name in ("cloth_hem_target_z_world", "cloth_hem_sample_spread_mm", "cloth_hem_tuck_vertices",
                 "cloth_hem_level_vertex_count", "cloth_buckle_start_frame", "cloth_buckle_vertex_count"):
        if name in obj:
            del obj[name]
    if not ENABLE_HEM_LEVEL_FEEDBACK or not obj.get("cc_hem_pull", True):
        obj["cloth_hem_pull_status"] = "disabled"
        return
    vehicle = placement_vehicle(obj)
    if vehicle is None:
        colliders = resolve_collision_scope(obj)[1]
        if len(colliders) != 1:
            obj["cloth_hem_pull_status"] = "skipped: no unique vehicle"
            return
        vehicle = colliders[0]
    groups = group_members(obj, PERIMETER_GROUPS)
    ends = [groups[name] for name in PERIMETER_GROUPS[:2]]
    indices = vertex_indices_in_groups(obj, PERIMETER_GROUPS, groups)
    if not indices:
        obj["cloth_hem_pull_status"] = "skipped: no perimeter"
        return
    schedule = HEM_PULL_REINFORCED if use_reinforced_seams(obj) else HEM_PULL_STANDARD
    sample = bpy.context.scene.frame_start + schedule[0]
    print(f"[CC HEM] {obj.name}: sampling free drape through frame {sample}", flush=True)
    requests[obj] = (get_or_create_cloth_modifier(obj), indices, sample)
    vehicles[obj] = (vehicle, schedule, ends)


def configure_hem_level_feedback(objects, progress=None):
    _finish_steps(_feedback_steps(objects, progress))


def _feedback_steps(objects, progress=None):
    """Finish all free-drape measurements before adding any pull drivers."""
    requests, vehicles = {}, {}
    for obj in objects:
        _prepare_hem_sample(obj, requests, vehicles)
    frames = yield from _capture_steps(requests, progress=progress)
    for i, (obj, (cloth, indices, sample)) in enumerate(requests.items()):
        if progress:
            progress(90 + 10 * i / len(requests), f"配置下拉 {i+1}/{len(requests)} · {obj.name}")
        yield
        vehicle, schedule, ends = vehicles[obj]
        obj["cloth_hem_pull_status"] = _apply_hem_pull(
            obj, cloth, vehicle, schedule, indices, frames[obj][sample], ends
        )
    if requests:
        scene = bpy.context.scene
        scene.frame_set(scene.frame_start)


def _apply_hem_pull(obj, cloth, vehicle, schedule, indices, points, ends):
    """Acquire the perimeter after sewing, lower it and wrap supported ends."""
    start, end = (bpy.context.scene.frame_start + offset for offset in schedule[1:3])
    weight = schedule[3]
    body = vehicle.evaluated_get(bpy.context.evaluated_depsgraph_get())
    floor_z = min((body.matrix_world @ Vector(corner)).z for corner in body.bound_box)
    heights = {i: p.z for i, p in points.items()}
    target, goals = hem_pull_targets(heights, floor_z)
    weights = dict.fromkeys(indices, weight)
    offsets = {}
    front_wrap = obj["cloth_front_wrap"]
    if obj.vertex_groups.get(FIRM_GROUP) is not None:
        for i in indices - ends[0] - ends[1]:
            weights[i] *= FRONT_WRAP_SIDE_FACTOR if front_wrap else FOAM_SIDE_PULL_FACTOR
        offsets = foam_end_goals(body, floor_z, points, ends, goals, front_wrap=front_wrap)
        if front_wrap:
            for i in ends[0] & offsets.keys():
                weights[i] = FRONT_WRAP_WEIGHT

    end_ids = ends[0] | ends[1]
    buckles = hem_buckle_weights(obj, indices - end_ids) if end_ids else {}
    split = start + (end - start) // 2
    if buckles:
        weights = {i: weights[i] for i in end_ids}
        obj["cloth_buckle_start_frame"] = split
        obj["cloth_buckle_vertex_count"] = len(buckles)

    # All keys are additive spring goals. The paper rest lengths stay unchanged.
    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    grab = obj.shape_key_add(name=HEM_LIVE_KEY + "_GRAB", from_mix=False)
    pull = obj.shape_key_add(name=HEM_LIVE_KEY + "_PULL", from_mix=False)
    inverse = obj.matrix_world.inverted()
    local_z = inverse.to_3x3() @ Vector((0, 0, 1))
    for i in weights.keys() | buckles.keys():
        grab.data[i].co = inverse @ points[i]
    for i in weights:
        pull.data[i].co += local_z * (goals[i] - points[i].z)
    grab.driver_add("value").driver.expression = f"max(0,min(1,frame-({start-1})))"

    def ramp(key, first, last):
        t = f"max(0,min(1,(frame-({first}))/{last-first}))"
        key.driver_add("value").driver.expression = f"({t})*({t})*(3-2*({t}))"

    ramp(pull, start, split if buckles else end)
    if buckles:
        late = obj.shape_key_add(name=HEM_LIVE_KEY + "_BUCKLES", from_mix=False)
        for i, strength in buckles.items():
            z = points[i].z
            goal = max(floor_z + OBJECT_COLLISION_DISTANCE_MM / 1000,
                       z - BUCKLE_LIMIT_MM / 1000, goals[i] - BUCKLE_EXTRA_MM / 1000)
            late.data[i].co += local_z * (min(0, goal - z) * strength / BUCKLE_WEIGHT)
        ramp(late, split, end)
    if offsets:
        tuck = obj.shape_key_add(name=HEM_LIVE_KEY + "_TUCK", from_mix=False)
        for i, offset in offsets.items():
            tuck.data[i].co += inverse.to_3x3() @ offset
        # Let the hem descend before turning the corner. Leave the last
        # frame for settling, also when standard sewing starts two frames later.
        # With longer strokes, wait until the downward spring has almost
        # finished. Pulling inward too soon catches the hem on the bumper.
        tuck_start = end - 1 if front_wrap else start + 2
        tuck_end = bpy.context.scene.frame_start + SIMULATION_END_OFFSET - 1
        ramp(tuck, tuck_start, tuck_end)
        obj["cloth_hem_tuck_vertices"] = len(offsets)

    settings = cloth.settings
    roof = source_group_vertex_weights(obj, settings.vertex_group_mass) if settings.vertex_group_mass else []
    pin, _ = rebuild_rear_drag_pin_groups(obj, weights.items(), roof)
    for i, strength in buckles.items():
        pin.add([i], strength * REAR_DRAG_RELEASE_VERTEX_WEIGHT, "REPLACE")
    acquire = get_or_create_rear_drag_weight_modifier(obj, cloth)
    span = split - start if buckles else 3
    acquire.driver_add("mask_constant").driver.expression = f"max(0,min(1,(frame-({start}))/{span}))"
    # Without a roof contact, release only the roof weights. The common
    # stiffness must stay nonzero for the perimeter even with roof pins off.
    if not obj.get("cloth_roof_surface_contact"):
        if roof:
            release = get_or_create_roof_pin_release_modifier(obj, cloth)
            order_dynamic_pin_modifiers(obj, release, acquire, cloth)
        settings.driver_remove("pin_stiffness")
        settings.pin_stiffness = PIN_STIFFNESS
    if buckles:
        replace_weight_group(obj, BUCKLE_GROUP, buckles.items())
        mix = get_or_create_rear_drag_weight_modifier(obj, cloth, BUCKLE_MIX, BUCKLE_GROUP)
        mix.driver_add("mask_constant").driver.expression = f"max(0,min(1,(frame-({split}))/{end-split}))"
    settings.vertex_group_mass = pin.name
    obj["cloth_hem_target_z_world"] = target
    obj["cloth_hem_sample_spread_mm"] = (max(heights.values()) - min(heights.values())) * 1000
    count = len(weights) + len(buckles)
    obj["cloth_hem_level_vertex_count"] = count
    stages = f"ends {start}->{split}, buckles {len(buckles)} vertices {split}->{end} @ {BUCKLE_WEIGHT}" if buckles else f"ramp {start}->{end}"
    return (f"{count} vertices, goal {1000*(target-floor_z):.0f} mm above vehicle base, "
            f"weight {min(weights.values()):g}–{max(weights.values()):g}, {stages}, "
            f"tuck {len(offsets)} vertices, front wrap={front_wrap}")



# The same generators run synchronously in background jobs and between UI events
# in interactive operators. Blender data must stay on the main thread.
_JOB_KEY = "_cc_cloth_modal_job"


def _finish_steps(steps):
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def check_cloth_idle(context):
    if bpy.app.driver_namespace.get(_JOB_KEY):
        raise RuntimeError("已有车衣任务运行中，请等待完成或按 Esc 停止")
    if context.mode != "OBJECT":
        raise RuntimeError("请先切换到物体模式")
    if context.screen and context.screen.is_animation_playing:
        raise RuntimeError("请先暂停动画播放")


class ClothJob:
    def __init__(self, context, steps):
        self.steps = steps
        self.scene = context.scene
        self.layer = context.view_layer
        self.wm = context.window_manager
        self.timer = None
        self.started = False

    def start(self, operator, context):
        check_cloth_idle(context)
        if bpy.app.background:
            operator.report({"INFO"}, _finish_steps(self.steps))
            return {"FINISHED"}
        try:
            self.timer = self.wm.event_timer_add(0.06, window=context.window)
            self.wm.modal_handler_add(operator)
            bpy.app.driver_namespace[_JOB_KEY] = True
            return {"RUNNING_MODAL"}
        except Exception:
            self.close()
            raise

    def close(self):
        try:
            self.steps.close()  # unwind temporary modifier visibility and progress
        finally:
            if self.timer is not None:
                bpy.app.driver_namespace.pop(_JOB_KEY, None)
                self.wm.event_timer_remove(self.timer)
                self.timer = None

    def tick(self, operator, context, event):
        if event.type != "ESC" and event.type != "TIMER":
            return {"RUNNING_MODAL"}
        try:
            if event.type == "ESC":
                message = "车衣任务已停止"
            elif context.scene != self.scene or context.view_layer != self.layer:
                message = "场景或视图层已切换，车衣任务停止"
            else:
                self.started = True
                next(self.steps)
                return {"RUNNING_MODAL"}
        except StopIteration as done:
            self.close()
            operator.report({"INFO"}, done.value)
            return {"FINISHED"}
        except Exception as error:
            import traceback
            traceback.print_exc()
            message = f"车衣任务中止 · {error}"
        self.close()
        # CANCELLED discards Blender's undo step even after data has changed.
        if self.started:
            operator.report({"WARNING"}, message + "。可能保留部分修改，可用 Ctrl+Z 撤销本次操作")
            return {"FINISHED"}
        operator.report({"WARNING"}, message)
        return {"CANCELLED"}



@contextmanager
def cloth_progress():
    """One status bar for the entire operation, including nested setup."""
    ui = not bpy.app.background and bpy.context.window is not None
    percent, label = 0, ""

    def draw(header, context):
        row = header.layout.row(align=True)
        row.ui_units_x = 18
        row.progress(factor=percent / 100, text=f"车衣 {percent:.0f}%")
        header.layout.label(text="Esc 停止 · " + label)
        header.layout.separator_spacer()
        header.layout.template_running_jobs()

    def update(value, message):
        nonlocal percent, label
        percent, label = int(value), message
        if not ui:
            print(f"[CC PROGRESS] {percent}% {message}", flush=True)
            return
        wm.progress_update(value)
        workspace.status_text_set(draw)

    if ui:
        workspace = bpy.context.workspace
        wm = bpy.context.window_manager
        wm.progress_begin(0, 100)
    try:
        yield update
        update(100, "车衣处理完成")
    finally:
        if ui:
            workspace.status_text_set(None)
            wm.progress_end()


def main(progress=None):
    return _finish_steps(setup_steps(progress))


def dense_vehicle(obj):
    if not obj.get("cc_vehicle_only", True):
        return None
    vehicle = placement_vehicle(obj)
    if not vehicle or vehicle.type != "MESH" or vehicle.get(COLLISION_PROXY_TAG):
        return None
    mesh = vehicle.data
    if len(mesh.vertices) >= 50000 or len(mesh.loop_triangles) >= 100000:
        return vehicle
    return None


def _exterior_loader():
    from pathlib import Path
    import runpy
    source = globals().get("__file__")
    path = Path(source).with_name("200_collision_exterior.py") if source else None
    if not path or not path.is_file():
        raise RuntimeError("高面数车身需要 200_collision_exterior.py，请从车衣工具菜单运行")
    return runpy.run_path(str(path))["main"]


def _proxy_steps(objects, progress):
    context = bpy.context
    targets = {}
    for obj in objects:
        vehicle = dense_vehicle(obj)
        if vehicle and obj.get("cc_auto_proxy", True):
            targets.setdefault(vehicle, []).append(obj)
    if not targets:
        return
    build = _exterior_loader()
    active, selected = context.active_object, list(context.selected_objects)
    for i, (vehicle, covers) in enumerate(targets.items()):
        progress(5, f"轻量碰撞壳 {i+1}/{len(targets)} · {vehicle.name}")
        yield
        if not vehicle.visible_get() or vehicle.hide_select:
            raise RuntimeError(f"{vehicle.name} 不可见或不可选，请先显示车身并允许选择")
        try:
            bpy.ops.object.select_all(action="DESELECT")
            vehicle.select_set(True)
            context.view_layer.objects.active = vehicle
            if list(context.selected_objects) != [vehicle]:
                raise RuntimeError(f"无法单独选择 {vehicle.name} 生成碰撞壳")
            shell = build(mirror_mode="KEEP")
            shell.show_in_front = False
            for obj in covers:
                obj["cc_vehicle"] = shell
                obj["cloth_placement_vehicle"] = shell.name
        finally:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in selected:
                obj.select_set(True)
            context.view_layer.objects.active = active
        yield


def setup_steps(progress=None, candidates=None):
    if progress is None:
        with cloth_progress() as update:
            return (yield from setup_steps(update, candidates))
    if bpy.context.mode != "OBJECT":
        raise RuntimeError("请先切换到 Object Mode，再运行脚本。")

    objects, rejected = selected_cloth_meshes(candidates)
    for obj, reason in rejected:
        print(f"[CC CLOTH] skipped collider {obj.name}: {reason}")

    if not objects:
        rejected_names = ", ".join(obj.name for obj, _reason in rejected)
        detail = (
            f" 当前选中的 Mesh（{rejected_names}）是碰撞体。"
            if rejected_names
            else ""
        )
        raise RuntimeError(
            "请只选择实际车衣 Mesh，再运行布料脚本。"
            f"{detail} 碰撞体由 Collision 修改器识别，不再依赖集合名称；"
            "如果碰撞代理上已误加 Cloth，请先删除该 Cloth 修改器。"
        )

    hem_shrink_plans = {}
    for i, obj in enumerate(objects):
        progress(5 * i / len(objects), f"检查下摆 {i+1}/{len(objects)} · {obj.name}")
        yield
        hem_shrink_plans[obj.name] = prepare_hem_shrink(obj)

    # Capture every selected object before setup resets the frame/cache of any.
    hem_measurements = {obj.name: measure_settled_hem_difference(obj) for obj in objects}
    yield from _proxy_steps(objects, progress)

    required_end = bpy.context.scene.frame_start + SIMULATION_END_OFFSET
    bpy.context.scene.frame_end = required_end

    baked_objects = []

    print("")
    print("=" * 64)
    print(f"APPLY EMBEDDED PRESET: {PRESET_NAME}")
    print("=" * 64)
    if ENABLE_OBJECT_COLLISION and not resolve_collision_scope()[1]:
        print(
            "  [CC COLLISION WARNING] 当前场景没有带 Collision 修改器的 "
            "Mesh；车体碰撞不会生效。"
        )

    results = {}
    for i, obj in enumerate(objects):
        progress(5 + 15 * i / len(objects), f"设置布料 {i+1}/{len(objects)} · {obj.name}")
        yield
        results[obj] = apply_preset(obj, hem_measurements[obj.name], hem_shrink_plans[obj.name])
    yield from _feedback_steps(objects, progress)
    # Replace handlers left by V19 even when every generated field is disabled.
    if ensure_force_stage_handler():
        car_cover_force_stage_handler(bpy.context.scene)

    for obj, result in results.items():
        (
            was_baked,
            has_pin,
            top_down_object,
            top_down_status,
            expansion_objects,
            expansion_status,
            rear_drag_target,
            rear_drag_status,
        ) = result
        if was_baked:
            baked_objects.append(obj.name)

        print(
            f"{obj.name}: material={obj['cloth_material_preset']}, "
            f"quality={obj['cloth_quality_steps']}, mass={obj['cloth_mass']}, "
            f"bend={BENDING_STIFFNESS}, "
            f"sewing={obj['cloth_sewing_status']}, "
            f"bend={obj['cloth_bending_status']}, "
            f"post_weld={obj['cloth_post_seam_weld_status']}, "
            f"self_collision={obj['cloth_self_collision_status']}, "
            f"pin={obj['cloth_roof_pin_status']}, "
            f"seam_texture={obj['cloth_seam_texture_status']}, "
            f"collision={obj['cloth_collision_scope']}, "
            f"top_down={top_down_status}, expansion={expansion_status}, "

            f"hem pull={obj['cloth_hem_pull_status']}"
        )

        if top_down_object is None and ENABLE_TOP_DOWN_GUIDE:
            print(f"  [TOP Down skipped] {top_down_status}.")

        if not expansion_objects and ENABLE_STAGED_EXPANSION:
            print(
                f"  [Expansion skipped] {expansion_status}. "
                f"需要非空的 {PIN_GROUP_NAME}。"
            )

        if rear_drag_target is None and ENABLE_HEM_DRAG:
            print(
                f"  [Hem Drag skipped] {rear_drag_status}. "
                f"需要两个互不重叠的非空语义组 "
                f"{' / '.join(HEM_DRAG_GROUP_NAMES)}。"
            )

    print("=" * 64)
    print(f"完成：已应用到 {len(objects)} 个 Mesh 对象。")

    frames = staged_frames()
    print("")
    print("STAGED SIMULATION GUIDES:")
    if ENABLE_SEWING:
        print(
            f"  Gravity: {SEWING_GRAVITY_FACTOR:g} through "
            f"{frames['gravity_ramp_start']} -> 1 at "
            f"{frames['gravity_ramp_end']}"
        )
        print(
            f"  Roof pin: hold through {frames['roof_pin_hold_end']}, "
            f"then ease to surface grip (or release without contact) by {frames['roof_pin_release_end']}"
        )
        print(
            f"  Object collision: ON from {frames['start']}; "
            f"self-collision: ON from {frames['self_collision_start']}"
        )
        print(
            f"  Post-Cloth seam weld: ON from "
            f"{frames['start'] + SEAM_WELD_ENABLE_OFFSET}"
        )
    if ENABLE_TOP_DOWN_GUIDE:
        print(
            f"  TOP down Wind: {frames['start']} -> "
            f"{frames['top_down_ramp_end']} -> {frames['top_down_hold_end']} -> "
            f"OFF {frames['top_down_release_end']}"
        )
    if ENABLE_STAGED_EXPANSION:
        print(
            f"  Expand: {frames['expand_ramp_start']} -> "
            f"{frames['expand_ramp_end']} -> {frames['expand_hold_end']} -> "
            f"SUSTAIN {EXPANSION_SUSTAIN_STRENGTH:g} from "
            f"{frames['expand_sustain_start']} -> RELEASE "
            f"{frames['expand_release_start']} -> OFF "
            f"{frames['expand_release_end']}; centers "
            f"{EXPANSION_FORCE_ABOVE_TOP_MM:g} mm above cloth top"
        )
    else:
        print("  Expansion fields: OFF (old CC_EXPAND_* fields cleared)")
    if ENABLE_HEM_DRAG:
        print(
            f"  HEM base rest-tension: OFF through "
            f"{frames['hem_drag_start']} -> smooth {HEM_TENSION_DISTANCE_MM:g} mm "
            f"Z shift at {frames['hem_drag_end']}; level trim "
            f"{frames['hem_level_start']}->{frames['hem_level_end']} -> final "
            f"front/rear {HEM_FRONT_TENSION_DISTANCE_MM:g}/"
            f"{HEM_REAR_TENSION_DISTANCE_MM:g} mm -> hold through "
            f"{frames['hem_drag_settle_end']}; HEM Pin OFF; force fields OFF; "
            f"collision slide ON"
        )
    else:
        print(
            "  HEM: gravity and elastic bands; see per-object hem pull status"
        )
    if (
        ENABLE_HEM_DRAG
        and bpy.context.scene.frame_end < frames["hem_drag_settle_end"]
    ):
        print(
            f"  [Warning] Scene End={bpy.context.scene.frame_end}，"
            f"请至少设为 {frames['hem_drag_settle_end']}。"
        )

    if baked_objects:
        print("")
        print("[IMPORTANT] 以下对象存在已烘焙的 Cloth Cache：")
        for object_name in baked_objects:
            print(f"  - {object_name}")
        print(
            "请先执行 Physics > Cache > Delete Bake/Free Bake，再重新运行本脚本，"
            "然后回到第 1 帧模拟。"
        )

    print("")
    print(f"{PRESET_NAME}: {SIMULATION_END_OFFSET + 1}-frame weighted hem and roof grip.")
    print("Clear Cloth cache and replay sequentially from Scene Start. Rerun after geometry changes.")



class CC_OT_setup_cloth(bpy.types.Operator):
    """设置车罩 Cloth 预设"""

    bl_idname = "cc.setup_cloth"
    bl_label = f"车罩 Cloth 设置（{PRESET_NAME}）"
    bl_options = {"UNDO", "BLOCKING"}

    roof_pin: bpy.props.BoolProperty(
        name="车顶柔性防滑",
        description="只在探到车顶的位置施加柔性防滑，货斗上方自由垂落。关闭后只靠碰撞摩擦防滑",
        default=ENABLE_ROOF_PIN_DURING_SIMULATION,
    )
    fast: bpy.props.BoolProperty(name="快速预览", default=True,
        description="预览每帧 34 步，关闭后使用 52 或 68 步。新碰撞壳检测到展开的成对后视镜时，两档均提高至 80 步")
    vehicle_only: bpy.props.BoolProperty(name="仅碰撞当前车体", default=True)
    auto_proxy: bpy.props.BoolProperty(name="高面数车身自动建碰撞壳", default=True)
    level: bpy.props.BoolProperty(name="拼色线水平引导", default=True)
    hem_pull: bpy.props.BoolProperty(name="下摆分阶段下拉", default=True,
        description="先拉前后端，再加强下拉两侧卡扣附近。无卡扣标记时沿用整圈下拉。关闭则只保留配重与收口")
    reinforce_seams: bpy.props.BoolProperty(name="加强拼片缝合", default=True,
        description="拼片版型套车时提前拉合接缝，收下摆时保持拉力，最后仅焊接短缝合边。关闭可使用原参数")

    def _steps(self):
        global ENABLE_ROOF_PIN_DURING_SIMULATION
        ENABLE_ROOF_PIN_DURING_SIMULATION = self.roof_pin
        for obj in selected_cloth_meshes()[0]:
            obj["cc_fast"] = self.fast
            obj["cc_vehicle_only"] = self.vehicle_only
            obj["cc_auto_proxy"] = self.auto_proxy
            obj["cc_level"] = self.level
            obj["cc_hem_pull"] = self.hem_pull
            obj["cc_reinforce_seams"] = self.reinforce_seams
        yield from setup_steps()
        pin = "开启" if self.roof_pin else "关闭"
        return f"布料设置完成（车顶柔性防滑{pin}），请从起始帧播放"

    def execute(self, context):
        try:
            self._job = ClothJob(context, self._steps())
            return self._job.start(self, context)
        except Exception as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

    def modal(self, context, event):
        return self._job.tick(self, context, event)

    def cancel(self, context):
        if hasattr(self, "_job"):
            self._job.close()

    def invoke(self, context, event):
        obj = context.active_object
        if obj:
            self.fast = bool(obj.get("cc_fast", True))
            self.vehicle_only = bool(obj.get("cc_vehicle_only", True))
            self.auto_proxy = bool(obj.get("cc_auto_proxy", True))
            self.level = bool(obj.get("cc_level", True))
            self.hem_pull = bool(obj.get("cc_hem_pull", True))
            self.reinforce_seams = bool(obj.get("cc_reinforce_seams", True))
        return context.window_manager.invoke_props_dialog(self, width=420)


def launch_cloth_dialog():
    """Register safely on repeated Text Editor runs and open the settings dialog."""
    check_cloth_idle(bpy.context)
    previous = getattr(bpy.types, CC_OT_setup_cloth.__name__, None)
    if previous is not None:
        try:
            bpy.utils.unregister_class(previous)
        except RuntimeError:
            pass
    bpy.utils.register_class(CC_OT_setup_cloth)
    if bpy.app.background:
        return main()
    return bpy.ops.cc.setup_cloth("INVOKE_DEFAULT")


if __name__ == "__main__":
    launch_cloth_dialog()
