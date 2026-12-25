"""Config-driven entry point for non-physical mirror-position marks."""

from pathlib import Path
import sys


# Shared helpers live in scripts/modules, which Blender puts on sys.path once
# the project's scripts folder is listed in Preferences > File Paths > Script
# Directories. The fallback serves `blender --factory-startup --python <file>`.
try:
    import project_config  # noqa: F401
except ImportError:
    MODULES_DIR = Path(__file__).resolve().parent.parent.parent / "modules"
    if not (MODULES_DIR / "project_config.py").is_file():
        raise ImportError(
            "project_config not found. Add <project>/scripts to Blender "
            "Preferences > File Paths > Script Directories and restart Blender."
        ) from None
    sys.path.append(str(MODULES_DIR))

from project_config import load_blender_script, load_json


CONFIG = load_json("simulation.json")["mirror_markers"]


if __name__ == "__main__":
    # Reuse the last confirmed mirror and charge-port settings. The project
    # JSON supplies the initial settings before the first dialog confirmation.
    marker_impl = load_blender_script("100_marks.py")
    last = marker_impl.mark_last_config(marker_impl.CONFIG_PROPERTY, CONFIG)
    for cloth in marker_impl.target_cloths():
        marker_impl.apply_mirror_markers(cloth, last)
