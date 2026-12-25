"""Outbound-only station for catalog deltas and previously baked projects."""

import base64, io, json, msvcrt, re, shutil, subprocess, threading, time, traceback
from PIL import Image
from assets import OUT, ROOT, batch, build
from station import beat, call, TEST
from delta import digest, sha
import requests

ANGLES = dict(
    left="LEFT",
    right="RIGHT",
    front="FRONT",
    rear="REAR",
    **{"front-left": "LEFT_FRONT_HIGH", "rear-right": "RIGHT_REAR_LOW"},
)


def sync(j):
    stage = OUT / "incoming"
    build(stage)
    cat = batch.read(stage / "bundle/assets.json")
    if cat["a0"] != j["a0"] or cat["engine"] != j["engine"]:
        raise ValueError("Baseline changed")
    from shape_measure import collect
    shapes = collect(cat["models"], tolerate_errors=True)
    change = {}
    pics = {}
    for k in ("models", "patterns"):
        change[k] = {}
        for i, x in cat[k].items():
            if k == "models":
                raw = (stage / "bundle/images" / x["image"]).read_bytes()
                h = sha(raw)
                if digest(x) == j["manifest"][k].get(i) and j["previews"].get(i) == h:
                    continue
                x.update(image=h + ".webp", preview_sha=h)
                if digest(x) != j["manifest"][k].get(i):
                    pics[h] = base64.b64encode(raw).decode()
            if digest(x) != j["manifest"][k].get(i):
                change[k][i] = x
    for h, b in pics.items():
        call("delta", id=j["id"], pics={h: b})
    receipt = call(
        "delta", id=j["id"], commit=True, a0=cat["a0"], engine=cat["engine"], shapes={i:r for i,r in shapes.items() if j.get("shape_keys",{}).get(i)!=digest(r)}, **change
    )
    if receipt.get("error"):
        raise ValueError("Sync refused")
    if not TEST:
        shutil.copyfile(OUT / "station.json", OUT / "station.previous.json")
        (stage / "station.json").replace(OUT / "station.json")
    return receipt


def render(j, folder):
    source = ROOT / "output/simulation/automation"
    (original,) = [
        p
        for p in source.iterdir()
        if p.name == j["history_id"] and p.resolve().parent == source.resolve()
    ]
    path = original / "result.blend"
    task = batch.read(
        next(p for p in [original / "task.json", original / "job.json"] if p.exists())
    )
    if (
        task["state"] != "done"
        or task["id"] != j["history_id"]
        or task["model"]["name"] != j["name"]
        or task["pattern"]["name"] != j["pattern"]
        or task.get("svg") != j["svg"]
        or path.resolve().parent != original.resolve()
    ):
        raise ValueError("History mismatch")
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, folder / "result.blend")
    with (folder / "301.log").open("wb") as log:
        subprocess.run(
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
                str(ROOT / "scripts/automation/atlas301.py"),
            ],
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=480,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    if not (folder / "301.svg").exists():
        raise ValueError("301 export incomplete")
    return task


def payload(folder):
    svg = (folder / "301.svg").read_bytes()
    canvas = Image.new("RGB", (1920, 1728), "#f6f8fa")
    images = {}
    for n, (angle, key) in enumerate(ANGLES.items()):
        (p,) = (folder / "atlas301").glob("*_VIEWS_" + key + ".png")
        b = p.read_bytes()
        if base64.b64encode(b) not in svg:
            raise ValueError("PNG differs from 301")
        images[angle] = b
        with Image.open(io.BytesIO(b)) as im:
            im.thumbnail((940, 550))
            im = im.convert("RGBA")
            canvas.paste(
                im,
                (
                    n % 2 * 960 + (960 - im.width) // 2,
                    n // 2 * 576 + (576 - im.height) // 2,
                ),
                im,
            )
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    images["six"] = out.getvalue()
    return images


def export(j):
    if not re.fullmatch("[0-9a-f]{32}", j["id"]) or type(j["attempt"]) != int:
        raise ValueError("Invalid ID")
    ref = dict(id=j["id"], lease=j["lease"])
    folder = (
        OUT
        / ("test301" if TEST else "exports301")
        / (j["id"] + "-" + str(j["attempt"]))
    )
    stop = threading.Event()
    threading.Thread(target=beat, args=(stop, ref), daemon=True).start()
    try:
        saved = folder / "ready.json"
        if not saved.exists():
            task = render(j, folder)
            batch_meta = dict(
                metrics=task["metrics"],
                geometry=task["model"].get("sha256"),
                atlas=sha((folder / "301.svg").read_bytes()),
                script=sha(
                    (ROOT / "scripts/blender/301_export_six_views.py").read_bytes()
                ),
            )
            saved.write_text(json.dumps(batch_meta), encoding="utf8")
        info = batch.read(saved)
        images = payload(folder)
        call("uploading", **ref)
        hashes = {a: sha(b) for a, b in images.items()}
        for a, b in images.items():
            if j.get("parts", {}).get(a) != hashes[a]:
                call(
                    "part",
                    **ref,
                    angle=a,
                    body=base64.b64encode(b).decode(),
                    sha=hashes[a],
                )
        return call("finish301", **ref, **info, hashes=hashes)
    finally:
        stop.set()


if __name__ == "__main__":
    lock = (OUT / "station.lock").open("a+b")
    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    while True:
        try:
            j = call("relay")
            if j:
                try:
                    print(
                        time.ctime(),
                        j["id"],
                        sync(j) if j["kind"] == "sync" else export(j),
                        flush=True,
                    )
                except (requests.Timeout, requests.ConnectionError):
                    raise
                except Exception as e:
                    traceback.print_exc()
                    if j["kind"] == "sync":
                        call("delta", id=j["id"], error=True)
                    else:
                        call(
                            "fail",
                            id=j["id"],
                            lease=j["lease"],
                            log="301 导出失败 · " + type(e).__name__,
                        )
                continue
            if TEST:
                break
        except Exception:
            traceback.print_exc()
        time.sleep(8)
