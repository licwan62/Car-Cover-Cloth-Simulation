# Blender Scripts

## Naming

Scripts are numbered by workflow stage, matching the Text block names used in
the lab `.blend` files (`000_clothing_from_svg`, `001_remesh`, ...), so Blender's
**Text > Open** dialog lists them in working order:

| Range | Stage |
| --- | --- |
| `0xx` | Main pipeline: SVG → cloth mesh → sewing → cloth setup |
| `1xx` | Non-physical comparison marks on a settled cover |
| `2xx` | Vehicle collision objects |
| `3xx` | Reports and exports |

A `config_driven/` script reuses the number of its standalone counterpart for
the same stage. Numbered files are run, not imported; `project_config.load_blender_script()`
loads one by path when a config-driven wrapper needs its implementation.

## Script index

| Script | Responsibility | Notes |
| --- | --- | --- |
| `000_svg_to_cloth.py` | Import a semantic SVG for one or more vehicles | One file dialog, embeds `001`–`004` (generated, see below) |
| `001_remesh.py` | Uniform sampling and constrained Delaunay cloth mesh | Embedded settings |
| `002_sew_from_svg.py` | Build Sewing directly from a semantic SVG | Creates PANEL/SEAM/HEM and automatic A/B vertex groups, then arc-length-matched loose edges |
| `003_cloth_setup.py` | Apply the self-contained cloth preset | Animated soft pin springs, object/self collision, and seam material |
| `100_marks.py` | Mirror-pocket (half ellipse + position label), charge-port, door-line and plate-opening marks | One `MARKS_CONFIG` dialog; each mark can be switched off |
| `101_reflective_strips.py` | Front and rear reflective-strip rectangles on PANEL_LEFT / PANEL_RIGHT | One `REFLECTIVE_CONFIG` dialog; each strip has its own settings and color; height measured from the local HEM |
| `102_hem_buckles.py` | Three buckle outlines per side panel | Uses the local hem and vehicle frame from 101 |
| `103_triangle_marks.py` | Hollow equilateral triangles at both ends and solid triangles on the sides | Apex positioned below the corresponding seam, with independent sizes and colors |
| `200_collision_exterior.py` | Exterior-only drape collider | Six-direction first-hit envelope, gap closing, cavity/island removal, closed-manifold validation |
| `300_export_three_views.py` | Real-size three-view SVG/PNG export | Auxiliary reporting tool |
| `301_export_six_views.py` | Four orthographic and two underside views | Six PNGs and an embedded SVG atlas |
| `302_export_current_view.py` | Actual-size orthographic material render from the current direction | Cycles, denoising and transparent PNG embedded in SVG |
| `303_batch_six_views.py` | Select cloths by scene and name, then export six-view atlases | Requires Blender 5.2 with background GPU initialization. See [操作说明](../../README.md#303-批量六视图) |
| `config_driven/000_repair_boundary.py` | Endpoint weld, small-gap bridge, boundary validation | Reads `boundary_repair` |
| `config_driven/001_remesh.py` | Same meshing stage as `001_remesh.py` | Reads `cloth_mesh` |
| `config_driven/002_sew_from_groups.py` | Create Sewing Springs from existing seam vertex groups | Semantic ID pairing, A/B direction, legacy pairs from `sewing` |
| `config_driven/003_cloth_setup.py` | Apply Oxford cloth settings | `config/cloth/oxford_210d.json` (SmoothDrape V2) |
| `config_driven/100_mirror_marks.py` | Mirror and charge-port marks of `100_marks.py` | Uses the last settings or the initial `mirror_markers` preset without a dialog |
| `../modules/project_config.py` | Load project JSON; load numbered scripts | Blender-independent shared module |
| `../modules/seam_naming.py` | Parse `S001_PANEL[_A\|_B]` names | Blender-independent shared module |
| `../tools/build_svg_to_cloth.py` | Refresh the payloads embedded in `000_svg_to_cloth.py` | Regular Python, not Blender |

Planned modules from `doc/AGENT.md` that do not yet have production
implementations are intentionally not represented by empty Python files. Add
them with tests as the pipeline grows: `import_pattern`, `validate_pattern`,
`parse_seams`, `arrange_panels`, `setup_pin`, `run_simulation`, `analyze_fit`,
and `export_report`.

## Script organization

303 uses `batch_views/snapshot.py` to capture one evaluated mesh pair at a time.
For a different frame the batch takes one temporary save-copy of the project.
Each worker appends only its scene, reads the bake or simulates from the start
of the cache, and matches the vehicle again at the requested frame.
The app timer in 303 advances `batch_views/job.py` while a separate Blender
process runs `batch_views/worker.py` with automatic script execution disabled.
The worker uses the 301 axes and shared `_fit_views.py` renderer. It verifies
that the six SVG images match their PNGs, then creates and verifies a ZIP by
default. The output name includes the frame number.
The source Blender window must stay open. Run these checks from the repository root.

```powershell
python -m pytest tests/unit/test_batch_six_views.py
blender --background --factory-startup --disable-autoexec -t 2 --python-exit-code 1 --python tests/blender/check_batch_six_views.py
```

For SVG seam pairing, edit `002_sew_from_svg.py` and run
`python scripts/tools/build_svg_to_cloth.py` to refresh the standalone
`000_svg_to_cloth.py`. Each stitch joins existing boundary vertices near
the same fraction of the two seam lengths. A joins A and B joins B. If
several sample positions snap to one vertex, the closest available pair
wins. Curved panels can therefore have angled stitches in a side view.

Add the project's `scripts` folder (not `scripts/blender`) to Blender
**Preferences > File Paths > Script Directories** once per Blender version
(3.6 or newer), save preferences and restart. In any scene, choose a script
from **3D Viewport → 车衣工具**. The startup menu reads the selected Python
file from disk on each click. Edit it in your external editor, save, and click
again. The complete SVG workflow is first. The remaining entries are grouped
by function. New standalone scripts appear under **其他脚本**.

- Scripts 100 and 101 run standalone, including in unsaved Text blocks.
  Scripts 102 and 103 load 101 from the same directory or through
  `project_config` when opened in the Text Editor.
- `scripts/blender/config_driven/*.py` read `config/*.json`. Choose a script
  marked **配置版** under **裁片与缝合**, **布料配置** or **车衣标记**. They import `project_config` and
  `seam_naming` from `scripts/modules`; they do not rely on `__file__`, which
  Blender sets to `<blend path>/<text name>` for Text blocks. Without the Script
  Directory they stop with `project_config not found`.
- `blender --python scripts/blender/config_driven/<name>.py` also works with
  `--factory-startup`: the scripts fall back to `../../modules` beside their
  real file path.
- `config_driven/100_mirror_marks.py` calls
  `project_config.load_blender_script("100_marks.py")`, which loads a
  fresh copy on every run so edits are never masked by a stale module.

Blender checks (factory settings; saved preferences and scenes are not changed):

```powershell
blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_script_directories.py
blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_collision_exterior.py
```

## 000: One-click SVG cloth workflow

Choose **车衣工具 → SVG 一键生成车衣** to run the workflow with the current
on-disk versions of stages 001–004.
**车头方向** defaults to **自动识别**. For a short cab with a distinctly
longer bed, placement checks the roof profile along each vehicle's length
and points the front hem toward the shorter hood. Ambiguous profiles retain
the model or proxy axis. **反转自动结果** rotates placement by 180° for this
import. **沿用模型轴向** skips detection. The Python equivalents are
`front_mode="AUTO"`, `"REVERSE"` and `"MODEL"`. Existing covers stay in place.

Choose one semantic `_sewing.svg` file. With multiple selected objects,
**多选时批量套车** creates a separate cloth for each matching vehicle in the selection.
A visible exterior proxy takes precedence over its source. Selecting both counts
once. The active vehicle's cover is active afterwards and all new covers are
selected. The default **仅碰撞当前车体** isolates each cover from the other cars.
Unmatched objects are listed in the console. If no selected vehicle matches,
batch placement stops. Turn off batch mode to use the original single-target search.

In Python, `run_workflow(path, batch=True, fast=True)` returns a list for the
selection. The default `run_workflow(path)` still returns one object.
Three-panel imports run `001_remesh.py` and `002_sew_from_svg.py` once, then copy
the folded mesh before fitting. Reconstructed patterns share the panel
triangulation in `004_reconstructed_cloth.py`. Each result has its own mesh,
groups, modifier stack and cache. The operator applies `003_cloth_setup.py`
to all new covers together. This is a single-file
standalone script: it can also be pasted into an unsaved Blender Text block and
does not need access to the repository or neighboring Python files.

For reconstructed sewing SVGs, Solid → Color → Texture shows panels tagged
`data-fabric="firm"` in deep blue (EVA) and `data-fabric="soft"` in black
(Oxford). Untagged panels keep the default color. The importer assigns slots
once per panel during mesh creation. The preview images stay disconnected
from the render shader and require no per-frame updates.

V37 derives two solver groups from the grey panel tag `CC_FABRIC_FIRM`.
Distance from the sewing stitches is measured along mesh edges on each panel.
Over the first 200 mm, `CC_FOAM_BEND` fades from full strength to 15% of
the difference between the Oxford and stitch limits. With the standard
settings, angular bending rises from 192 to 320 at stitches and from 39 to 65
in the panel interior over frames 3–6. The softer span can follow the windshield.

`CC_FOAM_TENSION` keeps the stitches at 200. The low end of the tension
range drops from 75 to 22 over frames 6–11 after the panels have closed.
Oxford is mapped to 75 at the end of this ramp. Its bending stays at 12–20.
Blender applies one particle mass to the whole object. Mixed covers use
1.2 times the mesh-dependent mass (0.30 at 50 mm), bend damping 0.6 and
air damping 3.6 at 50 mm (4.2 for preview, 3 at 35 mm). Oxford-only
covers retain the previous settings. These are visual simulation parameters.

`000_svg_to_cloth.py` is partly generated. Its sources of truth are
`001_remesh.py`, `002_sew_from_svg.py`, `003_cloth_setup.py` and `004_reconstructed_cloth.py`; the operator
code around `_EMBEDDED_SCRIPTS` is edited by hand. After changing any of the
four sources, regenerate from the project root with a regular Python
interpreter (not inside Blender) and commit both files:

```powershell
python scripts/tools/build_svg_to_cloth.py
```

`tests/unit/test_blender_script_paths.py` fails while the embedded copies are
stale.

## 000: SVG preview and automatic baking

**快速预览** is enabled in the SVG dialog. It runs 10 frames from Scene Start,
normally at 34 steps per frame. When script 200 detects a mirror pair in KEEP
mode, it marks the new shell with `cc_open_mirror_pair`. Both preview and
review then use at least 80 steps per frame. Preview damping and frame timing
are unchanged. Rebuild old shells and re-place side panels outside the mirrors
before baking. With a start of 1, reinforced covers sample frame 7 and
pull over frames 5–9. Standard covers sample frame 8 and pull over frames
6–9. The front/rear and side shrink factors are 0.29 and 0.12, with 13 mm
collision clearance and lighter hem springs. Disable preview for the
15-frame settings described below.

Enable **生成后自动烘焙** before confirming the SVG to bake each newly
created cover and show the final frame. The checkbox defaults to off.
For background runs use `run_workflow(path, fast=True, auto_bake=True)`.
Both keyword arguments default to false in Python.

Interactive SVG import, cloth setup and **布料配置 → 烘焙选中车衣** run in
steps. Esc stops between steps. A single mesh conversion or simulation frame
must finish first. Use Ctrl+Z to undo a partial operation. Selected baking
skips baked covers and advances the shared timeline once for matching
in-memory cache ranges. Other visible simulations can still evaluate.

In vehicle-only mode **高面数车身自动建碰撞壳** uses script 200 in KEEP mode
for raw vehicles with at least 50,000 vertices or 100,000 triangles. Existing
shells are preserved. Disable this option or pass `auto_proxy=False` to
`run_workflow` for raw geometry. The envelope approximates small features.
When baking old high-density fits, the dialog offers to rebuild those covers
using their 10- or 15-frame preset, replacing manual cloth settings.

## 002/003: Sewing and cloth setup

Select the car-cover mesh before running `003_cloth_setup.py`. Selecting a
collider as well is harmless because the cloth script recognizes and skips
meshes with Collision physics. Fitted multipanel covers use a single vehicle
collection by default. Unbound covers and explicit full-scene mode include
all collision meshes in the current scene. If an older run
added Cloth to a collider, remove that Cloth modifier.

The bottom status bar shows overall progress for 000 and 003. Percentages
are stage estimates. Setup displays the current cover and batch count, then
the shared frame during free drape. Automatic baking advances one cover at
a time. Background runs print the same updates with the [CC PROGRESS] prefix.

**下摆分阶段下拉** defaults to on in both 000 and 003. When SVG semicircles
or 102 buckle marks cross a side hem, the front and rear hems pull first
and hold. Then only the marked side regions pull down. With reinforced seams
the two ramps run over frames 8–10 and 10–13 (quick preview 5–7 and 7–9).
Standard seams use 10–12 and 12–14 (quick preview 6–7 and 7–9).
The CC_HEM_BUCKLES group peaks at weight 0.98 and fades over 250 mm along
the hem on either side. Its centre aims 120 mm below the ordinary goal,
limited to 340 mm of travel and the collision margin above the vehicle base.
After editing marks rerun 003. Without matching marks, the original full
perimeter pull and side weights described below apply.

Setup advances the
scene once for the entire batch and reads each cover's four HEM groups before
Weld at its own sample frame. It returns to Scene Start before installing
the individual goals. Each cover's common goal is
20 mm below the fifth percentile of the sampled heights, with a lower bound
10 mm above the vehicle base. The ordinary drop limit is 230 mm.
Points already below the goal stay at their sampled height. The cloth can
still resist the pull, so the goal is an estimate and the final hem can vary.

On unmarked foam covers, side-only hem vertices normally use 76% of the normal spring weight.
In the ordinary case, the script probes the underside along the
vehicle axis and lowers end goals where needed for 85 mm of clearance, subject
to the same 230 mm drop limit. A separate spring target moves inward up to
160 mm, fading at the corners. With reinforced seams this runs over frames
10–14. A blocked or missing underside limits or skips that motion. Check the
actual cloth against the collision shell after playback.

V38 also checks reinforced foam covers with automatic roof grip and perimeter
pull enabled. If the folded front hem sits at least 290 mm higher than the
rear and the centre panel exceeds the car length by 0 to less than 320 mm,
the automatic grip tries a 145 mm forward goal at weight 0.925. At least
half the grip samples must hit the roof within the normal drop limit.
The object flag `cloth_front_wrap` records whether that placement was used.
The spring targets then have up to 525 mm of downward travel at the front
and 350 mm at the rear, only where the underside probes allow it. The front
weight rises from 0.95 to 0.97 on reachable points. Unmarked sides use 92% of
the standard pull weight to limit lift over the windscreen. The inward motion runs
over frames 12–14, with 130 mm of front travel tapering to 60 mm at the
corners. The rear retains its 160 mm target. The rest pattern and material
settings are unchanged. Check stretch and windscreen clearance as well as
the hem position before judging whether a size fits.

With reinforced seams the script samples frame 10 and pulls over frames 8–13.
Standard seams use frame 12 and a softer pull over frames 10–14 to allow more
time for closure. These numbers assume Scene Start at 1. Setup skips the pull
without a bound vehicle or a single identifiable collider. Rerun after moving
the vehicle or changing the cut. Turn the option off or pass `hem_pull=False`
to `run_workflow` to keep the original gravity, ballast and elastic bands alone.

**加强拼片缝合** is on by default in 000 and 003 for reconstructed covers
with a center panel fitted to a vehicle. The sewing force cap rises from
4 to 32 by frame 6, then from 32 to 64 over frames 8–11 and stays at 64
through the final frame. The hem contraction targets stay unchanged.
From frame 12, the post-Cloth Weld merges only loose sewing edges up to
50 mm (one nominal mesh interval). This leaves the solver cache intact. Wider gaps
remain visible for inspection. Builds without loose-only Weld keep the
original 6 mm radius. Frame numbers are relative to Scene Start at 1.

For an existing cover, free its Cloth bake, return to Scene Start, select
the cover and rerun 003. Play all 15 frames in sequence. To compare with
the original 4 → 12 → 6 force schedule and 6 mm Weld, clear the cache and
turn the option off. Three-panel and unbound covers keep those settings.

The default animation spans 15 frames relative to Scene Start. Import the
original semantic SVG, place the folded panels around the intended vehicle
and replay sequentially from the start. TOP remains flat on import. Side
panels drape under gravity as the sewing springs close. **车顶柔性防滑** tests
two small patches near the center of the top piece. Only vertices within
350 mm of the surface receive automatic grip, normally with weight 0.75 and
at most 35 mm forward travel. The targets settle to the collision clearance over
frames 1–4. Unmatched points over a pickup bed drop freely. If both patches
miss, only friction resists sliding. Manual pin groups retain their own
schedule. Frame numbers here assume a start at frame 1.
From frames 7–12 the 150 mm hem bands ramp to 32% target contraction at the
ends and 14% on the sides. The importer inserts an interior cloth vertex in
each triangle touching a hem. These extra particles provide distributed hem
weight under scene gravity. Regenerate the mesh with `000_svg_to_cloth.py` to
apply the weighting to an earlier export. When replacing a previous 48-frame mesh, regenerate the
cloth from the SVG so the original panel geometry is used.

Both `002_sew_from_svg.py` and the cloth setup preflight reject a vertex
connected to more than two loose sewing edges. Such a many-to-one hub is a
topology error that creates the tail "black-hole" effect; increasing Sewing
force would make it worse rather than correct it.

## Mark dialog defaults

Tools 100–103 each store the last successfully applied settings under
`car_cover_marks/` in Blender's user configuration directory. They take precedence
over the active cloth's settings, even across files and restarts. Cancelled
dialogs and batches with no successful objects leave the last settings intact.

## 100: Comparison marks

`100_marks.py` sets every mark from one dialog (mirror pocket, charge port,
door line, plate openings) on every selected Cloth mesh; a switched-off mark
is removed. The mirror pocket
is a half ellipse, 430 mm along its straight bottom edge and 300 mm high, with
a `<cloth> Mirror Label L/R` Text object below it recording its position and size.

Artboard 1 of `AI/定制/TESLA-MODELX.ai` places the center of the
rectangle enclosing the mirror-pocket half ellipse 1600 mm behind the front-bottom endpoint and 1020 mm
above it. The left-side
charge-port center is 340 mm from the rear-bottom endpoint and 820 mm above it.
At the settled comparison frame, activate the Cloth mesh and run
`config_driven/100_mirror_marks.py`. This shortcut uses the last confirmed
mirror and charge-port settings, falling back to the JSON preset on first use.
The evaluated `PANEL_LEFT` and
`PANEL_RIGHT` vertex groups provide separate side-panel coordinate references,
so `PANEL_TOP` and vehicle Collision bounds cannot shift the marks. The script
paints small left/right mirror marks orange-red and the left charge-port mark
blue; door and plate marks are left as they are. It does not create a mirror-pocket mesh or affect Cloth, Collision, mass,
sewing, or Fit geometry. If the vehicle front axis differs from the Model X
scene's default -Y, set the axis in the marks dialog. The initial shortcut
axis comes from `mirror_markers.front_axis` in `config/simulation.json`.

## 101: Reflective strips

`101_reflective_strips.py` draws up to two reflective-strip rectangles on every
selected Cloth mesh: a front strip positioned from the front end of the side
panel and a rear strip positioned from the rear end. Each can be switched on
or off and has its own settings: `PANEL_LEFT`, `PANEL_RIGHT` or both;
orientation (HORIZONTAL: long side along the car; VERTICAL: upright); the
center's distance from its panel end; the center's height above the hem;
length and width (250 x 50 mm by default); and color (orange by default). The
hem height is the mean settled Z of that panel's `HEM` / `HEM_*` vertices next
to the strip, so a sloping hem moves the strip with it; a panel without HEM
vertices uses its lowest point. The strips are the overlay mark kinds
`reflective_front` and `reflective_rear`, so they survive reruns of
`100_marks.py` and `003_cloth_setup.py` (and the reverse); the single
`reflective` mark of the first version is removed on the next run. Settings
are stored in `cc_reflective_config`, positioning records in
`cc_reflective_marker_front_*` / `cc_reflective_marker_rear_*`. A strip that
leaves the panel's length, drops below the hem or reaches the panel top is
rejected, and the cloth is left unchanged.

## 103: Triangle marks

Run `103_triangle_marks.py` on a settled cover with 101 available alongside it.
Each triangle's apex starts at its panel's horizontal midpoint. The front and
rear hollow triangles have 220 mm outer edges and a 40 mm perpendicular inset.
Their apexes sit 150 mm and 100 mm below the respective roof-to-end seams.
Each 90 mm solid triangle sits 100 mm below its side-panel splice. The script
interpolates the local seam height at each apex using paired sewing groups.
For stacked end panels, the position check follows the active seam Weld
across sewn pairs within its merge distance. If the current pose fails the
placement check, a baked cover is retried at its final cached frame, then
the original frame and subframe are restored.
Missing reference seams and clipped tips leave the cloth unchanged. Three
switches independently replace or clear `triangle_top`, `triangle_rear` and
`triangle_side`. The cloth keeps its parameters in `cc_triangle_config`.

## 104. Illustrator artwork

The SVG workflow imports triangles and semicircles from the selected artboard.
The converter keeps the Deco and Dimension(s) vectors in a non-rendered SVG
definition. Script 104 reads dimensions in centimetres unless explicitly
labelled in millimetres. It matches witness lines to the drawn geometry.
It preserves the artwork when a dimension refers to a point inside the shape.

Use **车衣标记 → 从缝纫 SVG 读取图纸标记…** to refresh selected covers.
Reconstructed layouts use the 1:1 flat shape key. Three-panel meshes retain
the inverse sewing map in the point attribute `cc_pattern_xy`. Both use the
original panel coordinates before placement and simulation. The object stores
source measurements and mirror flags in `cc_pattern_marks`. The shader and
Solid preview place drawing marks above seam bands.

## 200: Exterior-only collision envelope

Run `200_collision_exterior.py` in Blender's Text Editor in Object Mode,
with the original vehicle meshes selected. Align the vehicle length with
world X or Y. The **外后视镜** menu controls the new shell only.

| Option | Python argument | Effect |
| --- | --- | --- |
| 保留原状 (default) | `mirror_mode="KEEP"` | Sample the original vehicle outline. |
| 模拟折叠 | `mirror_mode="FOLD"` | Compress each mirror toward the outer wheel arch on its own side, retaining a rounded support for the cover. |
| 完全去除 | `mirror_mode="REMOVE"` | Clip the mirror pair to the neighbouring door contours. |

The older `ignore_mirrors=True` argument now selects FOLD in both `main` and
the Blender operator. Batch and studio jobs default to KEEP so contact follows
the visible mirrors. Set `"mirror_mode": "FOLD"` in input.json to reproduce
the previous default. Existing shells and bakes require regeneration. FOLD estimates
width from both axle regions and preserves a small shoulder on flat doors.
The source mirrors remain in their original positions and may extend through
the simulated cover. This is an approximation of the folded collision shape.

The filter requires one clear pair of short protrusions. A single mirror,
multiple candidates or voxels larger than 80 mm leave the envelope unchanged.
Paired accessories may be mistaken for mirrors. Inspect the new wireframe.
The proxy stores the requested `mirror_mode` and the net `mirror_cells_removed`.
Select the new shell when fitting and rebake the cloth after changing modes.
The new `* Exterior Collision` mesh
is selected on completion. Sources and their modifiers remain unchanged.
Use vehicle-only collision to avoid duplicate contacts. In full-scene mode,
check whether the original and older proxies are also enabled.

The script samples the closest evaluated surface from both ends of world X/Y/Z
rays. It fills the spans between opposing exterior hits, closes small gaps, and
extracts/remeshes that envelope instead of remeshing or decimating the source
parts. Hidden interior surfaces do not change the first hits. Single-sided
panels are sampled too. Only the largest spatial component is retained;
enclosed cavity surfaces and detached islands are removed. Output must pass
closed-manifold and nonzero-volume checks before Collision is added.

Defaults: `VOXEL_SIZE_MM=40`, `GAP_CLOSE_CELLS=1`, `TARGET_TRIANGLES=12000`,
1 mm collision margin, double-sided collision. The local clearance control
defaults to 6 mm. It lifts nearby shell patches before decimation, then reports
source ray hits outside the final shell by more than 0.1 mm. This sampled
check cannot guarantee continuous clearance or prevent cloth tunnelling.
Set clearance to 0 to disable both correction and checking. Millimetres respect the scene
unit scale. High-poly input is used for BVH queries without pre-decimation;
grid and evaluated-triangle budgets reject excessive allocations. Reduce voxel
size for finer features at greater processing/memory cost. The triangle target
is approximate, not a hard cap. Progress is printed to Blender's console.

The envelope deliberately bridges concavities, wheel wells and under-wing gaps.
Open bodywork can expose interior parts to the rays; this is geometric exterior
sampling, not semantic part classification. Features thinner than the sampling
spacing may be missed, and detached mirrors can be discarded. Voxelization and
smoothing can shift dimensions by roughly the sampling scale; source bounds
are not forcibly restored. Inspect the result before baking, and use original
geometry for fit measurements.

## 300–302 fit inspection

In Blender's GUI, activate the draped cover and keep the vehicle visible in the
same viewport. The default fit mode uses `_fit_views.py` to draw the evaluated
mesh at the current frame. The nearest unsigned distance to one visible vehicle
mesh gives teal near the car (10 mm or less) and blue in gaps (150 mm or more).
Purple highlights local changes in surface normals, with light and dark fold flanks.
Vermilion shows estimated local elongation, ramping from 0.5% to 2.7%.
This is the smoothed RMS of positive edge strains relative to the flat pattern.
Welded seams and sewing springs are excluded. No flat reference means no strain
overlay. These display thresholds are visual aids. A gap may bridge a recess,
and elongation does not measure fabric force or pressure. Mesh resolution limits
the smallest fold that can be shown.
Orange marks the hem. Height ranges use the lowest vehicle vertex as zero.
In the LEFT plate, 300 and 301 render a snapshot of the evaluated cloth with
Cycles and blend it with the vehicle using the same orthographic projection.
Adjust **左侧车身透显** (default 60%) to check mirror and door alignment.
Colored marks retain extra opacity. Other plates keep the diagnostic wires.
Check the vehicle name on each plate. The distance does not detect penetration.
300 shows left, front and rear. 301 adds right, elevated front-left and low
rear-right. 302 uses the current orthographic framing. The file picker opens
the completed folder by default. Disable fit inspection to use the original
view presets described below.

## 301: Six-view atlas without fit inspection

In Object Mode, activate the cloth Mesh to highlight at the desired frame and run
`301_export_six_views.py` in Blender's Text Editor. The script
exports LEFT/TOP, FRONT/REAR and RIGHT_FRONT/RIGHT_REAR
as three paired rows in a two-column SVG atlas named `<object>_EIGHT_VIEWS.svg`
into an object-named subfolder of the parent you choose before rendering.
You can edit the subfolder name in the picker. The three-view exporter uses the
same convention. Cancel the picker to exit. The PNG filenames include
`THREE_VIEW` or `EIGHT_VIEWS` so both sets can share a folder. Reruns update
matching files. Calling `export_views()` directly uses the original default folder.
The active Mesh (including evaluated modifiers) defines the dimensions and
framing. Export uses the largest ordinary 3D Viewport in the same window, or
the current viewport when run from one. Keep that viewport open beside the
Text Editor; leave editor maximization and Quad View before running. Blender's
GUI and a working GPU context are required; `--background` is not supported.

All objects visible in that viewport's view layer/local view are exported,
including separate Text labels and markers, even if disabled for final
renders. Hide unrelated objects in the viewport before running. The active
Mesh must be visible there. Orthographic framing includes `ORTHO_MARGIN_MM`
(100 mm per edge by default) without changing the millimetre scale, so the
outline is not clipped at the image boundary. Framing remains based on the
active Mesh; increase the margin or reposition labels extending beyond it.

LEFT shading follows the reference preset: Solid, Studio lighting,
Texture color, theme background, green object outlines, specular highlights,
X-Ray enabled at 0.600, backface culling and shadows disabled. The viewport's
specific studio light and lighting parameters are retained. Cavity is set to
Screen but Blender disables this effect while X-Ray is active. PNG backgrounds
are opaque to preserve X-Ray's appearance against the theme background.
`VIEWPORT_XRAY_ALPHA` and `VIEWPORT_OUTLINE_COLOR` configure the preset.
TOP, FRONT, REAR and the two underside perspectives use wireframes. Selected
objects keep their Blender theme highlight. For the other meshes the exporter
blends the theme wire color toward the background. `UNSELECTED_WIRE_CONTRAST`
controls the remaining contrast (default 0.22). Theme and selection are
restored after export, including on failure. The bottom row looks up from
20 degrees and uses perspective. Output filenames retain the EIGHT_VIEWS
suffix for compatibility with existing project folders and links.

The four orthographic images retain millimetre dimensions in the SVG;
perspective images are visual references without a measurement scale. The
canvas grows as needed. Z is height and the longer world X/Y extent is length.
Adjust `LEFT_SIGN` and `FRONT_SIGN` for the model orientation; the perspective
views follow these same settings. Sampling density, perspective focal length
and elevation are configurable at the top of the script. Sampling defaults
to 0.25 px/mm. A 5000 mm wide image is 1250 px wide. The picker defaults to
8 samples with a 32-sample option. These quality
settings apply to all six PNGs and the PNGs embedded in the SVG. The SVG's
physical dimensions and measurement scale remain unchanged. Higher quality
increases export time and memory use. Viewport shading,
camera, view orientation, overlays and render settings are restored after
export, including render failures. Anti-aliasing preferences are temporarily
changed in memory and restored without saving user preferences. Object
visibility is left untouched.

The disposable GUI integration check is
`blender --factory-startup --python tests/blender/check_six_views.py`.
It creates a synthetic scene, exports six PNGs and the SVG atlas, verifies
viewport-only objects and state restoration on success/failure, then quits
its Blender instance. Run this command in a separate instance, not from a
working scene. Its console prints the temporary output folder and PASS or
the failure traceback. With `--background` it checks only the context guard.
