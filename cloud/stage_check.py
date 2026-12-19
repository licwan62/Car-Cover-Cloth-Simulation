"""Run in ECS staging only. Real F1 implementation with disposable storage."""

import os, sys, tempfile, json, io, base64, hashlib
from urllib.parse import urlsplit
from pathlib import Path


def run(home):
    os.environ.update(FIT_HOME=str(home), FIT_DATA=str(home / "gallery"))
    (home / "key").write_bytes(b"test")
    import service as s

    sys.path.insert(0, "/opt/cover-fits/current")
    import server as f

    assert f.HOME == home / "gallery" and s.HOME == home

    def account(*a, **kw):
        return io.BytesIO(b'{"name":"fixture","role":"admin"}')

    f.urlopen = s.urlopen = account

    def local(req, **kw):
        u = urlsplit(req.full_url)
        response = f.app.test_client().open(
            u.path + "?" + u.query,
            method=req.get_method(),
            headers=dict(req.header_items()),
            data=req.data,
        )
        assert response.status_code == 200, (response.status_code, response.data[:200])
        return io.BytesIO(response.data)

    s.gallery.urlopen = s.handoff.urlopen = local
    client = s.app.test_client()

    def post(route, **d):
        r = client.post(
            "https://example.test/fit-cloud/" + route,
            json=d,
            headers={
                "Origin": "https://example.test",
                "X-Fit-Request": "1",
                "X-Station": "test",
            },
        )
        assert r.status_code == 200, (route, r.status_code, r.data[:200])
        return r.json

    data = client.get("/fit-cloud/data").json
    (h,) = [x for x in data["history"] if "2022 Mercedes" in x["name"]]
    (m,) = [x for x in data["models"] if x["id"] == h["mid"]]
    post(
        "edit",
        action="review",
        id=m["id"],
        rev=0,
        version=m["version"],
        dimension=m["vehicle_id"],
        year=2022,
        note="test",
        status="通过",
    )
    post("edit", action="export", id=h["id"])
    j = post("device", action="relay")
    ref = dict(id=j["id"], lease=j["lease"])
    hashes = {}
    for angle in s.ANGLES:
        b = Path("verify", angle + ".png").read_bytes()
        hashes[angle] = hashlib.sha256(b).hexdigest()
        post(
            "device",
            action="part",
            **ref,
            angle=angle,
            sha=hashes[angle],
            body=base64.b64encode(b).decode(),
        )
    post(
        "device",
        action="finish301",
        **ref,
        hashes=hashes,
        metrics=h["metrics"],
        geometry=m["sha256"],
        **json.loads(Path("verify/info.json").read_bytes()),
    )
    approve = dict(action="approve", id=j["id"], attempt=1)
    result = post("edit", **approve)
    assert post("edit", **approve)["fit_id"] == result["fit_id"]
    with f.closing(f.connect()) as db:
        (fit,) = f.all_docs(db, "fit")
        v = fit["versions"][0]
        assert (
            v["complete"]
            and fit["road_status"] == "未验证"
            and len(f.all_docs(db, "job")) == 1
        )
        print(
            "F1 sandbox",
            fit["id"],
            v["snapshot"][0]["vehicle_id"],
            v["complete"],
            fit["road_status"],
            list(v["assets"]),
        )
    f.executor.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        run(Path(d))
