"""Use the project 303 worker on the saved bake, including the 301-compatible atlas."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

if __package__:
    from . import batch
else:
    import batch

WORKER = Path(__file__).resolve().parents[1] / "blender/batch_views/worker.py"
ANGLES = dict(left="LEFT", front="FRONT", right="RIGHT", rear="REAR",
              **{"front-left": "LEFT_FRONT_HIGH", "rear-right": "RIGHT_REAR_LOW"})


def publish(work, dest, vehicle):
    status = batch.read(work / "status.json")
    if not status.get("verified") or not vehicle or status.get("vehicle") != vehicle:
        raise ValueError("303 六视图与指定车身不符，已停止输出")
    output = work / "output"
    board = Image.new("RGB", (2400, 1800), "#f6f9fb")
    for i, (name, key) in enumerate(ANGLES.items()):
        src = output / f"SIX_VIEWS_{key}.png"
        with Image.open(src) as im:
            tile = ImageOps.contain(im.convert("RGBA"), (1180, 580))
            board.paste(tile, (i % 2 * 1200 + (1200 - tile.width) // 2,
                               i // 2 * 600 + (600 - tile.height) // 2), tile)
        shutil.copyfile(src, dest / (name + ".png"))
    board.save(dest / "six.png")
    shutil.copyfile(dest / "left.png", dest / "overlay.png")
    shutil.copyfile(output / "SIX_VIEWS.svg", dest / "301.svg")


def render(folder):
    info = batch.read(folder / "metrics.json")
    item = {k: info[k] for k in ("scene", "layer", "cloth", "vehicle", "frame")}
    item.update(subframe=0, baked=[True])
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        request = dict(source=str(folder / "result.blend"), root=str(folder), item=item,
                       options=dict(mode="OVERWRITE", quality="8", visibility=60, zip_output=False))
        (work / "request.json").write_text(json.dumps(request), encoding="utf8")
        subprocess.run([batch.blender(), "-b", "--factory-startup", "--disable-autoexec",
                        "-t", "2", "--python-exit-code", "1", "-P", WORKER, "--", work],
                       check=True, timeout=1800)
        publish(work, folder, item["vehicle"])


if __name__ == "__main__":
    render(Path.cwd())
