import cloud_store
import secrets, time, base64, io, re
from PIL import Image
from flask import g, abort
from delta import sha


def new_job(data, history_id):
    h = next((h for h in data["history"] if h["id"] == history_id), None)
    if not h or not h["mid"]:
        abort(409)
    p = next(
        (
            x
            for x in data["patterns"].values()
            if x["sha256"] == h["svg"] and x["name"] == h["pattern"]
        ),
        {},
    )
    return dict(
        id=secrets.token_hex(16),
        kind="301",
        history_id=h["id"],
        mid=h["mid"],
        name=h["name"],
        pattern=h["pattern"],
        pid=p.get("id"),
        size=p.get("size"),
        svg=h["svg"],
        created=time.time(),
        actor=g.actor,
        attempt=0,
        state="等待",
        reverse=False,
        engine=data["engine"],
        a0=data["a0"],
    )


def part(db, j, d, angles):
    a = d["angle"]
    b = base64.b64decode(d["body"], validate=True)
    if a not in angles or len(b) > 10 * 1024**2 or sha(b) != d["sha"]:
        abort(400)
    with Image.open(io.BytesIO(b)) as im:
        if (
            im.format != "PNG"
            or im.width * im.height > 16000000
            or min(im.size) < 100
            or getattr(im, "n_frames", 1) != 1
        ):
            abort(400)
        im.load()
    db.execute("insert or replace into images values(?,?,?)", (j["id"], a, cloud_store.pack(b)))
    j.setdefault("parts", {})[a] = d["sha"]


def finish(db, j, d, data, angles):
    if set(d["hashes"]) != set(angles) or j.get("parts") != d["hashes"]:
        abort(409)
    for k in ["script", "atlas"]:
        if not re.fullmatch("[a-f0-9]{64}", d[k]):
            abort(400)
    h = next(x for x in data["history"] if x["id"] == j["history_id"])
    if d["metrics"] != h["metrics"]:
        abort(409)
    j.update(
        metrics=h["metrics"],
        geometry=d["geometry"],
        state="待审核",
        hashes=d["hashes"],
        atlas=d["atlas"],
        script=d["script"],
        log="301 · 已验证六个原始视角与合成图",
    )
