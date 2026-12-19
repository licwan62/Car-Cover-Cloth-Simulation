"""Export via Blender 301. Keep the generated mesh preview if no graphics context is available."""

import subprocess
from pathlib import Path

import batch


def render(folder):
    with (folder / "301.log").open("wb") as log:
        try:
            proc = subprocess.run(
                [
                    batch.blender(),
                    "--factory-startup",
                    "--disable-autoexec",
                    "--window-geometry",
                    "0",
                    "0",
                    "900",
                    "640",
                    str(folder / "result.blend"),
                    "-P",
                    str(Path(__file__).with_name("atlas301.py").resolve()),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=480,
                check=False,
            )
            return proc.returncode == 0 and (folder / "301.svg").is_file()
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.write(str(exc).encode())
            return False


if __name__ == "__main__":
    for folder in batch.RUNS.iterdir():
        if (folder / "result.blend").is_file() and not (folder / "301.svg").exists():
            print(folder, render(folder), flush=True)
