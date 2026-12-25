import cloud_store
"""One station. All mutations, including leases, serialize through SQLite."""

import base64, hashlib, hmac, io, json, os, re, secrets, sqlite3, time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from flask import Flask, request, g, abort, redirect, send_from_directory, send_file
from PIL import Image

import delta, gallery, exports, handoff, compare_oss

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024**2
ROOT = Path(__file__).resolve().parent
HOME = Path(os.getenv("FIT_HOME", "/var/lib/fit-cloud"))
DATA = json.loads((ROOT / "assets.json").read_bytes())
ANGLES = "left right front rear front-left rear-right six".split()
BASE = "/fit-cloud/"


def check(ok, code=409):
    if not ok:
        abort(code)


from contextlib import contextmanager


@contextmanager
def connect(test=False):
    db = sqlite3.connect(HOME / ("accept.db" if test else "queue.db"), timeout=15)
    db.executescript("""create table if not exists settings(id text primary key,doc text); create table if not exists previews(id text primary key,body blob); create table if not exists jobs(id text primary key,doc text);
 create table if not exists reviews(id text primary key,doc text);
 create table if not exists events(ts real,actor text,action text,doc text);
 create table if not exists receipts(id text primary key,doc text);
 create table if not exists station(id integer primary key,seen real);
 create table if not exists images(job text,angle text,body blob,primary key(job,angle));""")
    try:
        with db:
            yield db
    finally:
        db.close()


def get(db, t, k):
    row = db.execute("select doc from " + t + " where id=?", (k,)).fetchone()
    return json.loads(row[0]) if row else {}


def put(db, t, k, obj):
    db.execute("insert or replace into " + t + " values(?,?)", (k, json.dumps(obj)))


def event(db, a, d):
    db.execute(
        "insert into events values(?,?,?,?)", (time.time(), g.actor, a, json.dumps(d))
    )


def jobs(db):
    return [
        json.loads(r[0])
        for r in db.execute(
            "select doc from jobs order by json_extract(doc,'$.created') desc"
        )
    ]


def revision(m):
    return hashlib.sha256(
        json.dumps([DATA["a0"], m], sort_keys=True).encode()
    ).hexdigest()


def review(db, m):
    r = get(db, "reviews", m["id"])
    return (
        r
        if r.get("version") == revision(m)
        else dict(rev=r.get("rev", 0), status="待核")
    )


def create(db, d, test=False):
    check(re.fullmatch("[a-f0-9-]{32,36}", d["key"]), 400)
    key = g.actor + "/" + d["key"]
    receipt = get(db, "receipts", key)
    if receipt:
        check(receipt["input"] == d)
        return receipt
    check(0 < len(d["models"]) * len(d["patterns"]) <= 200, 400)
    ids = []
    active = {
        (j["mid"], j["pid"], j["reverse"])
        for j in jobs(db)
        if j["state"] in ("等待", "计算中", "待回传", "失联")
    }
    for mid in dict.fromkeys(d["models"]):
        m = DATA["models"][mid]
        r = review(db, m)
        check(test or (r.get("status") == "通过" and r["rev"] == d["revs"][mid]))
        for pid in dict.fromkeys(d["patterns"]):
            p = DATA["patterns"][pid]
            check(
                (p["ok"] or test and p["valid"]) and p["sha256"] == d["patterns"][pid]
            )
            reverse = d.get("reverse") is True
            check((mid, pid, reverse) not in active)
            i = secrets.token_hex(16)
            ids.append(i)
            j = dict(
                id=i,
                mid=mid,
                pid=pid,
                name=m["name"],
                pattern=p["name"],
                category=m["category"],
                model_sha=m["file_sha256"],
                geometry=m["sha256"],
                svg=p["sha256"],
                a0=DATA["a0"],
                engine=DATA["engine"],
                review=r,
                reverse=reverse,
                state="等待",
                actor=g.actor,
                created=time.time(),
                attempt=0,
            )
            put(db, "jobs", i, j)
    result = dict(input=d, ids=ids)
    put(db, "receipts", key, result)
    event(db, "create", result)
    return result


@app.before_request
def auth():
    if request.path == BASE + "device":
        check(
            request.method == "POST"
            and hmac.compare_digest(
                request.headers.get("X-Station", "").encode(),
                (HOME / "key").read_bytes().strip(),
            ),
            403,
        )
        g.actor = "station"
        return
    try:
        with urlopen(
            Request(
                "http://127.0.0.1:8779/account/me",
                headers={"Authorization": request.headers.get("Authorization", "")},
            ),
            timeout=4,
        ) as f:
            u = json.load(f)
    except HTTPError:
        abort(401)
    except OSError:
        abort(503)
    g.actor = u["name"]
    path = Path("/var/lib/cover-fits/roles.json")
    roles = json.loads(path.read_bytes()) if path.exists() else {}
    g.level = (
        3
        if u["role"] == "admin"
        else {"editor": 1, "reviewer": 2}.get(roles.get(g.actor), 0)
    )
    if request.method == "POST":
        check(
            request.headers.get("X-Fit-Request") == "1"
            and request.headers.get("Origin") == "https://" + request.host
            and request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin",
            403,
        )


@app.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get(BASE)
def index():
    from urllib.parse import urlencode
    args = urlencode(request.args, doseq=True)
    return redirect(BASE + "effects/" + ("?" + args if args else ""), 302)


@app.get(BASE + "effects/")
def effects():
    return send_from_directory(ROOT, "index.html")


@app.get(BASE + "shapes/")
def shape_book():
    return send_from_directory(ROOT / "shapes", "index.html")


@app.get(BASE + "shapes/links.js")
def shape_navigation():
    return send_from_directory(ROOT / "shapes", "links.js", mimetype="text/javascript")


def measurements(db):
    seed = ROOT / "shapes" / "measurements.json"
    rows = json.loads(seed.read_bytes()) if seed.exists() else {}
    rows.update(delta.state(db, "measurements"))
    return rows


@app.get(BASE + "shapes/data")
def shape_records():
    slots = json.loads((ROOT / "shapes" / "slots.json").read_bytes())
    with connect() as db:
        db.execute("begin")
        models = delta.catalog(db, DATA)["models"]
        stored = measurements(db)
        result = []
        requested = request.args.get("id")
        for mid, model in models.items():
            if requested and mid != requested:
                continue
            sha = model["file_sha256"]
            row = stored.get(mid, {})
            slot = slots.get(mid, {})
            if slot.get("file") != sha:
                slot = {}
            if row.get("file") != sha:
                row = {"reason": "等待工作站测量"}
            rev = review(db, model)
            approved = rev.get("status") == "通过"
            dimension = rev.get("dimension") if approved else model.get("vehicle_id")
            candidates = model.get("vehicle_candidates", [])
            if not approved and not dimension and len(candidates)==1:
                dimension = candidates[0]["id"]
            match = next((v for v in candidates if v["id"] == dimension), {})
            data = dict(id=mid, name=model["name"], sha=sha, category=model["category"],
                        dims=[model[k+"_mm"] for k in ("length","width","height")],
                        slot=slot.get("slot"), size=slot.get("size") or model.get("size"),
                        dimension=dimension, approved=approved, market=match.get("market"),
                        query=" ".join(filter(None,[match.get("make"),match.get("model")])),
                        shape=row)
            if request.args.get("brief") == "1":
                data["shape"] = {k:row.get(k) for k in ("front","offset","arc","body_pct","reason")}
                data.pop("sha")
            result.append(data)
    return dict(models=result)


@app.get(BASE + "compare/")
def vehicle_comparison():
    return send_from_directory(ROOT / "compare_site", "index.html")


@app.get(BASE + "compare/models/<name>")
def comparison_model(name):
    if re.fullmatch(r"[A-H][0-9]{2}-[0-9a-f]{16}\.glb", name):
        if request.method != "GET":
            abort(405)
        try:
            url = compare_oss.model_url(name)
        except Exception:
            app.logger.error("Comparison OSS signer unavailable")
            abort(503)
        if not url:
            abort(404)
        return "", 302, {"Location": url, "Referrer-Policy": "no-referrer"}
    elif re.fullmatch(r"viewer-[0-9a-f]{16}\.js", name):
        mime = "text/javascript"
    else:
        abort(404)
    return send_from_directory(ROOT / "compare_site" / "models", name, mimetype=mime)


@app.get(BASE + "compare/<name>")
def comparison_preview(name):
    if not re.fullmatch(r"[A-H][0-9]{2}\.webp", name):
        abort(404)
    h=cloud_store.lookup("compare_site",name)
    if h:
        return send_file(io.BytesIO(cloud_store.fetch("compare_site/"+h,h)),download_name=name,etag=h)
    return send_from_directory(ROOT / "compare_site", name, mimetype="image/webp")


@app.get(BASE + "images/<name>")
def pic(name):
    if re.fullmatch(r"[a-f0-9]{64}\.webp", name):
        with connect() as db:
            row = db.execute(
                "select body from previews where id=?", (name[:-5],)
            ).fetchone()
            check(row, 404)
            return send_file(io.BytesIO(cloud_store.unpack(row[0])), mimetype="image/webp")
    h=cloud_store.lookup("images",name)
    if h:
        return send_file(io.BytesIO(cloud_store.fetch("images/"+h,h)),download_name=name,etag=h)
    return send_from_directory(ROOT / "images", name)


@app.get(BASE + "result/<i>/<angle>")
def result(i, angle):
    with connect() as db:
        row = db.execute(
            "select body from images where job=? and angle=?", (i, angle)
        ).fetchone()
        check(row, 404)
        return send_file(io.BytesIO(cloud_store.unpack(row[0])), mimetype="image/png")


@app.get(BASE + "data")
def data():
    with connect() as db:
        db.execute("begin")
        current = delta.catalog(db, DATA)
        seen = db.execute("select max(seen) from station").fetchone()[0] or 0
        items = jobs(db)
        for j in items:
            j.pop("lease", None)
            if j["state"] in ("计算中", "待回传") and j["expires"] < time.time():
                j["state"] = "失联"
        return dict(
            current,
            sync=delta.state(db, "sync"),
            paused=True,
            models=[
                dict(m, version=revision(m), review=review(db, m))
                for m in current["models"].values()
            ],
            patterns=list(current["patterns"].values()),
            jobs=items,
            level=g.level,
            online=time.time() - seen < 90,
        )


@app.post(BASE + "edit")
def edit():
    d = request.json
    a = d["action"]
    check(g.level >= (1 if a in ("export", "cancel", "retry") else 2), 403)
    check(
        a in ("sync", "export", "cancel", "retry", "review", "approve", "archive"), 409
    )
    if a == "approve":
        return approve(d)
    spec = {}
    if a == "review" and d["status"] == "通过":
        check(str(d["year"]).isdigit() and 0 < len(d["dimension"]) <= 300)
        year = int(d["year"])
        check(1885 <= year <= 2100)
        spec = handoff.resolve(d["dimension"], year)
    with connect() as db:
        db.execute("begin immediate")
        current = delta.catalog(db, DATA)
        if a == "sync":
            receipt = delta.request_sync(db, g.actor)
            event(db, a, receipt)
            return receipt
        if a == "export":
            j = exports.new_job(current, d["id"])
            for x in jobs(db):
                if x.get("history_id") == d["id"] and x["state"] != "取消":
                    return {"id": x["id"]}
            put(db, "jobs", j["id"], j)
            event(db, a, j["id"])
            return {"id": j["id"]}
        i = d["id"]
        if a == "review":
            m = current["models"][i]
            r = review(db, m)
            check(r["rev"] == d["rev"] and d["version"] == revision(m))
            check(
                d["status"] in ("通过", "撤销")
                and d["note"].strip()
                and len(d["note"]) <= 500
            )
            check(d["status"] == "撤销" or spec.get("vehicle_id"))
            put(
                db,
                "reviews",
                i,
                dict(
                    **spec,
                    status=d["status"],
                    dimension=d["dimension"],
                    note=d["note"],
                    actor=g.actor,
                    rev=r["rev"] + 1,
                    version=revision(m),
                ),
            )
        else:
            j = get(db, "jobs", i)
            old, new = {
                "cancel": ("等待", "取消"),
                "retry": ("失败", "等待"),
                "archive": ("完成", "归档"),
            }[a]
            check(j["state"] == old and j["attempt"] == d["attempt"])
            if a == "retry":
                check(
                    j.get("kind") == "301"
                    and not any(
                        x["mid"] == j["mid"]
                        and x["pid"] == j["pid"]
                        and x["reverse"] == j["reverse"]
                        and x["state"] in ("等待", "计算中", "待回传")
                        for x in jobs(db)
                    )
                )
            j.update(state=new, updated_by=g.actor)
            put(db, "jobs", i, j)
        event(db, a, d)
        return {"ok": True}


def approve(d):
    i = d["id"]
    with connect() as db:
        db.execute("begin immediate")
        j = get(db, "jobs", i)
        check(j.get("kind") == "301" and j["attempt"] == d["attempt"])
        if j.get("fit_id"):
            return {"fit_id": j["fit_id"]}
        check(j["state"] == "待审核" and j.get("atlas") and j["svg"])
        model = delta.catalog(db, DATA)["models"][j["mid"]]
        r = review(db, model)
        check(r["status"] == "通过" and model["sha256"] == j["geometry"])
        check(j.get("reviewer", g.actor) == g.actor and j.get("review", r) == r)
        j.update(reviewer=g.actor, review=r)
        put(db, "jobs", i, j)
        raw = handoff.package(db, j).getvalue()
    response = gallery.publish(j, raw)
    with connect() as db:
        db.execute("begin immediate")
        saved = get(db, "jobs", i)
        if not saved.get("fit_id"):
            saved.update(**response, state="完成", updated_by=g.actor)
            put(db, "jobs", i, saved)
            event(db, "approve", dict(id=i, **response))
    return response


@app.post(BASE + "device")
def device():
    d = request.json
    a = d["action"]
    test = d.get("test") is True
    now = time.time()
    with connect(test) as db:
        db.execute("begin immediate")
        db.execute("insert or replace into station values(1,?)", (now,))
        if a == "poll":
            return {}
        current = delta.catalog(db, DATA)
        if a == "delta":
            sync = delta.state(db, "sync")
            result = delta.push(db, current, d)
            if d.get("commit") and sync.get("pending") and not result.get("error"):
                incoming = d.get("shapes", {})
                updated = delta.catalog(db, DATA)["models"]
                for mid, row in incoming.items():
                    check(mid in updated and row.get("file") == updated[mid]["file_sha256"], 409)
                    check(len(json.dumps(row)) < 65536 and row.get("version"), 400)
                if incoming:
                    delta.save(db, "measurements", {**delta.state(db, "measurements"), **incoming})
            if d.get("commit"):
                event(db, "synced", result)
            return result
        if a == "relay":
            pending = delta.plan(db, current, ROOT)
            if pending:
                pending["shape_keys"] = {i: delta.digest(r) for i,r in measurements(db).items()}
                return pending
            items = [j for j in jobs(db) if j.get("kind") == "301"]
            for j in items:
                if j["state"] in ("计算中", "待回传"):
                    return j
            for j in reversed(items):
                if j["state"] != "等待":
                    continue
                j.pop("parts", None)
                j.update(
                    state="计算中",
                    lease=secrets.token_hex(24),
                    expires=now + 90,
                    attempt=j["attempt"] + 1,
                )
                put(db, "jobs", j["id"], j)
                event(db, "claim", j["id"])
                return j
            return {}
        j = get(db, "jobs", d["id"])
        check(j.get("kind") == "301" and j.get("lease") and j["lease"] == d["lease"])
        if j["state"] in ["失败", "待审核", "完成", "归档"]:
            return {"ack": True}
        check(j["state"] in ("计算中", "待回传"))
        j["expires"] = now + 90
        if a == "uploading":
            j["state"] = "待回传"
        elif a == "part":
            exports.part(db, j, d, ANGLES)
        elif a == "finish301":
            exports.finish(db, j, d, current, ANGLES)
            event(db, a, j["id"])
        elif a == "fail":
            j.update(state="失败", log=d["log"][:500])
            event(db, a, j["id"])
        else:
            check(a == "beat", 400)
        put(db, "jobs", j["id"], j)
        return {"ack": True}


@app.get(BASE + "handoff/<i>")
def handoff_zip(i):
    with connect() as db:
        j = get(db, "jobs", i)
        check(g.level >= 1 and j.get("state") in ("完成", "归档"), 403)
        return send_file(
            handoff.package(db, j), as_attachment=True, download_name=i + ".zip"
        )
