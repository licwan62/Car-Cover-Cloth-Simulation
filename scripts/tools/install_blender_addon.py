"""First installation only. Run by Install.cmd in a closed Blender session."""

import hashlib
import sys
from pathlib import Path

import bpy

if bpy.app.version < (5, 2, 0) or hasattr(bpy.types, "CC_PT_vehicle_library"):
    raise RuntimeError("Requires Blender 5.2+ without the project startup scripts")
if any(
    (Path(path) / "addons/car_cover_suite").exists()
    for path in bpy.utils.script_paths()
):
    raise RuntimeError(
        "Already installed. Use the in-app updater or check your existing installation."
    )
archive = Path(__file__).with_name("CarCover-Tools.zip")
if hashlib.sha256(archive.read_bytes()).hexdigest() != sys.argv[-1]:
    raise ValueError("Archive checksum mismatch")
if bpy.ops.preferences.addon_install(filepath=str(archive)) != {"FINISHED"}:
    raise RuntimeError("Install failed")
if bpy.ops.preferences.addon_enable(module="car_cover_suite") != {"FINISHED"}:
    raise RuntimeError("Enable failed")
if bpy.ops.wm.save_userpref() != {"FINISHED"}:
    raise RuntimeError("Save preferences failed")
print("Car Cover Tools installed")
