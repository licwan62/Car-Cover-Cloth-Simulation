import cloud_store
"""Versioned, additive catalog exchange. No filesystem paths in device messages."""

import json, hashlib, base64, io, re, time, secrets
from PIL import Image
from flask import abort


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(obj):
    return sha(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode())


def state(db, key):
    row = db.execute("select doc from settings where id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def save(db, key, obj):
    db.execute("insert or replace into settings values(?,?)", (key, json.dumps(obj)))


def manifest(data):
    return {
        k: {i: digest(v) for i, v in data[k].items()} for k in ("models", "patterns")
    }


def request_sync(db, actor):
    s = state(db, "sync")
    if s.get("pending"):
        return s
    s = dict(id=secrets.token_hex(16), pending=True, actor=actor, started=time.time())
    save(db, "sync", s)
    return s


def plan(db, data, root):
    s = state(db, "sync")
    if s.get("pending"):
        return dict(
            kind="sync",
            id=s["id"],
            manifest=manifest(data),
            previews={
                i: x.get("preview_sha")
                or cloud_store.lookup("images",x["image"])
                or sha((root / "images" / x["image"]).read_bytes())
                for i, x in data["models"].items()
            },
            a0=data["a0"],
            engine=data["engine"],
        )


def push(db, data, d):
    s = state(db, "sync")
    if d["id"] != s.get("id"):
        abort(409)
    if not s["pending"]:
        return s
    if d.get("error"):
        s.update(pending=False, error="本地扫描或校验失败，请检查工作站日志")
    elif not d.get("commit"):
        for key, raw in d["pics"].items():
            b = base64.b64decode(raw, validate=True)
            if sha(b) != key or len(b) > 3 * 1024**2:
                abort(400)
            with Image.open(io.BytesIO(b)) as im:
                if im.format != "WEBP" or im.width * im.height > 12000000:
                    abort(400)
                im.load()
            db.execute("insert or ignore into previews values(?,?)", (key, cloud_store.pack(b)))
        return dict(ok=True)
    else:
        if d["a0"] != data["a0"] or d["engine"] != data["engine"]:
            abort(409)
        patch = state(db, "patch")
        for k in ["models", "patterns"]:
            changes = d[k]
            for i, x in changes.items():
                if x["id"] != i or not re.fullmatch(
                    "m-[a-f0-9]{20,32}" if k == "models" else "p-[a-f0-9]{20,64}", i
                ):
                    abort(400)
                if k == "models":
                    if (
                        x["image"] != x["preview_sha"] + ".webp"
                        or not db.execute(
                            "select 1 from previews where id=?", (x["preview_sha"],)
                        ).fetchone()
                    ):
                        abort(409)
                elif x["ok"] != bool(
                    x["valid"]
                    and not any(
                        x.get(f)
                        for f in ["archive", "conflict", "draft", "duplicate_of"]
                    )
                ):
                    abort(400)
            patch.setdefault(k, {}).update(changes)
            s[k] = len(changes)
        save(db, "patch", patch)
        s.update(pending=False, finished=time.time())
    save(db, "sync", s)
    return s


def catalog(db, base):
    patch = state(db, "patch")
    if not patch:
        return base
    return dict(base, **{k: {**base[k], **patch[k]} for k in ["models", "patterns"]})
