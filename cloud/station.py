"""Outbound-only station. Persist completion before attempting delivery."""

import base64, hashlib, sys, threading, time, re, msvcrt
import requests
from assets import OUT, KEY, batch, engine
import export301

TEST = "--accept" in sys.argv
URL = "https://47.118.61.79/fit-cloud/device"
batch.RUNS = OUT / ("accept" if TEST else "runs")
# Mesh previews only. Interactive 301 remains a local operation.
export301.render = lambda folder: False


def call(action, **data):
    r = requests.post(
        URL,
        json=dict(action=action, test=TEST, **data),
        headers={"X-Station": KEY.read_text().strip()},
        timeout=50,
        allow_redirects=False,
    )
    r.raise_for_status()
    return r.json()


def prepare(j):
    cat = batch.read(OUT / "station.json")
    (task,) = batch.plan(cat, [j["mid"]], [j["pid"]])
    if (j["engine"], j["a0"], j["geometry"], j["model_sha"], j["svg"]) != (
        engine(),
        task["a0"]["version"],
        task["model"]["sha256"],
        task["model"]["file_sha256"],
        task["svg"],
    ):
        raise ValueError("SHA or version mismatch")
    if j["review"].get("dimension"):
        task["model"]["vehicle_id"] = j["review"]["dimension"]
    task.update(
        id=j["id"] + "-" + str(j["attempt"]), reverse=j["reverse"], review=j["review"]
    )
    return task


def beat(stop, ref):
    while not stop.wait(20):
        try:
            call("beat", **ref)
        except requests.RequestException:
            pass


def process(j):
    if not re.fullmatch("[0-9a-f]{32}", j["id"]) or type(j["attempt"]) is not int:
        raise ValueError("Invalid job")
    ref = dict(id=j["id"], lease=j["lease"])
    folder = batch.RUNS / (j["id"] + "-" + str(j["attempt"]))
    path = folder / "task.json"
    if not path.exists():
        stop = threading.Event()
        threading.Thread(target=beat, args=(stop, ref), daemon=True).start()
        try:
            task = prepare(j)
            batch.save(task)
            batch.execute(task)
        except Exception as e:
            print(type(e).__name__, str(e)[:150], flush=True)
            batch.save(dict(id=folder.name, state="failed", error=type(e).__name__))
        finally:
            stop.set()
    task = batch.read(path)
    lines = (
        (folder / "run.log").read_text(encoding="utf8", errors="replace").splitlines()
        if (folder / "run.log").exists()
        else []
    )
    log = "\n".join(
        s
        for s in lines
        if re.fullmatch(r"(Blender [\d.]+|bake: frame [\d :]+|Blender quit)", s)
    )
    if task["state"] != "done":
        return call(
            "fail",
            **ref,
            log=log
            + " "
            + task.get("error", "interrupted")
            + " · 请查本机 "
            + folder.name,
        )
    call("uploading", **ref)
    if TEST and "--disconnect" in sys.argv and not (folder / "offline").exists():
        (folder / "offline").touch()
        raise requests.ConnectionError("offline exercise")
    images = {}
    hashes = {}
    for v in batch.VIEWS:
        if v == "overlay":
            continue
        raw = (folder / (v + ".png")).read_bytes()
        images[v] = base64.b64encode(raw).decode()
        hashes[v] = hashlib.sha256(raw).hexdigest()
    return call(
        "finish", **ref, metrics=task["metrics"], images=images, hashes=hashes, log=log
    )


if __name__ == "__main__":
    lock = (OUT / "station.lock").open("a+b")
    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    while True:
        try:
            j = call("poll")
            if j:
                print(time.ctime(), j["id"], j["attempt"], flush=True)
                print(process(j), flush=True)
                continue
            if TEST:
                break
        except Exception as exc:
            print(time.ctime(), type(exc).__name__, str(exc)[:180], flush=True)
        time.sleep(10)
