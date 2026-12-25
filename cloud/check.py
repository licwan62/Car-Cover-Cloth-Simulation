"""No production writes. Stub only the account and single-year service."""

from assets import OUT, HERE, ROOT, batch
import tempfile, shutil, json, io, sys, zipfile, os
from pathlib import Path
from playwright.sync_api import sync_playwright
from unittest.mock import patch
import station

with tempfile.TemporaryDirectory() as t:
    home = Path(t)
    os.environ["FIT_HOME"] = t
    (home / "key").write_text("fixture")
    for n in ["service.py", "cloud_store.py", "index.html"]:
        shutil.copy(HERE / n, OUT / "bundle" / n)
    sys.path.insert(0, str(OUT / "bundle"))
    import service as s

    with zipfile.ZipFile(ROOT / "output/parking/release/release.zip") as release:
        for item in ("slots.json", "measurements.json"):
            release.extract("shapes/" + item, home)
    shutil.copytree(s.ROOT / "images", home / "images", dirs_exist_ok=True)
    s.ROOT = home
    shutil.copy(HERE / "index.html", home)
    s.app.testing = True
    nav = ROOT.parent / "web-platform/dist/web-platform-0.3.0-a6ff58984b1e"
    user = dict(name="fixture", role="admin")
    s.urlopen = lambda *a, **kw: io.BytesIO(json.dumps(user).encode())
    s.handoff.resolve = lambda dimension, year: dict(
        vehicle_id="fixture-year", year=year, source_version="fixture"
    )
    client = s.app.test_client()
    base = "https://example.test/fit-cloud/"

    def edit(**d):
        return client.post(
            base + "edit",
            json=d,
            headers={"X-Fit-Request": "1", "Origin": "https://example.test"},
        )

    def device(action, **d):
        return client.post(
            base + "device",
            json=dict(action=action, **d),
            headers={"X-Station": "fixture"},
        )

    assert client.post(base + "device", json={}).status_code == 403
    assert client.post(base + "edit", json={}).status_code == 403
    user["role"] = "viewer"
    assert edit(action="create").status_code == 403
    user["role"] = "admin"
    data = client.get(base + "data").json
    (m,) = [
        x for x in data["models"] if "2022 Mercedes-Benz S-Class Maybach" in x["name"]
    ]
    (p,) = [x for x in data["patterns"] if x["name"] == "3XXL_0915_sewing"]
    review = dict(
        action="review",
        id=m["id"],
        version=m["version"],
        dimension=m["vehicle_id"],
        year=2022,
        rev=0,
        status="通过",
        note="fixture",
    )
    assert edit(**review).status_code == 200 and edit(**review).status_code == 409
    import relay, types, importlib.util

    assert edit(action="create").status_code == 409
    assert device("poll").json == {}
    user["role"] = "viewer"
    assert edit(action="sync").status_code == 403
    user["role"] = "admin"
    assert edit(action="sync").status_code == 200
    sync = device("relay").json
    extra = dict(p, id="p-" + "f" * 20)
    extra_model = dict(m, id="m-" + "f" * 20)
    for k in ["review", "version"]:
        extra_model.pop(k)
    preview = (OUT / "bundle/images" / m["image"]).read_bytes()
    import base64

    h = relay.sha(preview)
    extra_model.update(image=h + ".webp", preview_sha=h)
    assert (
        device(
            "delta", id=sync["id"], pics={h: base64.b64encode(preview).decode()}
        ).status_code
        == 200
    )
    change = dict(
        id=sync["id"],
        commit=True,
        a0=sync["a0"],
        engine=sync["engine"],
        patterns={extra["id"]: extra},
        models={extra_model["id"]: extra_model},
    )
    assert device("delta", **change).json["patterns"] == 1
    assert device("delta", **change).json["models"] == 1
    new = client.get(base + "data").json
    assert (
        len(new["models"]) == len(data["models"]) + 1
        and len(new["patterns"]) == len(data["patterns"]) + 1
    )
    assert client.get(base + "images/" + extra_model["image"]).data == preview
    history = next(x for x in data["history"] if x["mid"] == m["id"])
    req = dict(action="export", id=history["id"])
    j = edit(**req).json
    assert edit(**req).json == j and device("poll").json == {}
    job = device("relay").json
    assert job["attempt"] == 1 and job == device("relay").json
    assert device("fail", id=job["id"], lease="old").status_code == 409

    def local(action, **d):
        response = device(action, **d)
        assert response.status_code == 200, (action, response.status_code)
        return response.json

    def render(j, folder):
        shutil.copytree(OUT / "atlas-test" / "atlas301", folder / "atlas301")
        shutil.copy(OUT / "atlas-test" / "301.svg", folder / "301.svg")
        return batch.read(
            ROOT / "output/simulation/automation" / history["id"] / "task.json"
        )

    with (
        patch.object(relay, "OUT", home),
        patch.object(relay, "call", local),
        patch.object(relay, "render", render),
        patch.object(batch, "execute", side_effect=AssertionError),
    ):
        assert relay.export(job) == {"ack": True}
    assert device("relay").json == {}
    f1 = next((ROOT.parent / "all_cars_data/nodes").glob("F1.*/src/service"))
    sys.path.insert(0, str(f1))

    class Catalog:
        version = "fixture"

        def search(self, q):
            return dict(total=0)

        def get(self, vid):
            return dict(vehicle_id=vid, market="US", dimension_id=m["vehicle_id"])

    s.handoff.resolve = lambda dimension, year: dict(
        vehicle_id="fixture-year", year=year, source_version="fixture"
    )
    sys.modules["specs"] = types.SimpleNamespace(specs=Catalog)
    os.environ["FIT_DATA"] = str(home / "gallery")
    spec = importlib.util.spec_from_file_location("real_gallery", f1 / "server.py")
    f = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(f)
    f.urlopen = s.urlopen

    def http(req, **kw):
        from urllib.parse import urlsplit

        u = urlsplit(req.full_url)
        res = f.app.test_client().open(
            u.path + "?" + u.query,
            method=req.method,
            headers=dict(req.header_items()),
            data=req.data,
        )
        assert res.status_code == 200, (res.status_code, res.data[:180])
        return io.BytesIO(res.data)

    s.gallery.urlopen = http
    approve = dict(action="approve", id=j["id"], attempt=1)
    user["role"] = "viewer"
    assert edit(**approve).status_code == 403
    user["role"] = "admin"
    out = edit(**approve)
    assert out.status_code == 200, out.data[:300]
    assert edit(**approve).json["fit_id"] == out.json["fit_id"]
    with f.closing(f.connect()) as db:
        (fit,) = f.all_docs(db, "fit")
        assert fit["road_status"] == "未验证" and fit["versions"][0]["complete"]
        assert fit["versions"][0]["snapshot"][0]["vehicle_id"] == "fixture-year"
        assert len(f.all_docs(db, "job")) == 1
    f.executor.shutdown()
    assert client.get(base + "handoff/" + j["id"]).status_code == 200
    print("delta, replay, 301, F1 import, review, duplicate suppression OK")

    def route(r):
        u = r.request.url
        if u.startswith(base):
            resp = client.get(u)
            raw = resp.data
            if u.startswith(base+"effects/"):
                raw = raw.replace(
                    b"</title>",
                    b'</title><link rel="stylesheet" href="/ecs-quick-nav.css"><script async src="/ecs-quick-nav.js"></script>',
                )
            r.fulfill(status=resp.status_code, body=raw, content_type=resp.content_type)
        elif "ecs-quick-nav" in u:
            r.fulfill(path=str(nav / u.split("/")[-1]))
        else:
            r.fulfill(status=404)

    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome")
        for w in (1440, 390):
            page = b.new_page(
                viewport={"width": w, "height": 880},
                is_mobile=w < 500,
                has_touch=w < 500,
            )
            page.set_default_timeout(4000)
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.route("**/*", route)
            page.goto(base+"effects/?tab=models")
            page.wait_for_selector("tr[data-id]")
            page.locator("#q" if w > 760 else "#sx input:visible").fill("Maybach")
            assert page.locator("tr[data-id]").count() == 3
            row = page.locator("tr[data-id]").first
            row.press("Enter")
            page.locator("#detail h2").click()
            assert page.locator("#panel").is_visible()
            page.screenshot(path=str(OUT / f"panel{w}.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            assert row.evaluate("e=>document.activeElement===e")
            row.click()
            page.mouse.click(4, 4)
            assert not page.locator("#panel").is_visible()
            if w > 760:
                page.locator("#tabs button").last.click()
            else:
                page.locator(".sx-title").first.click()
                page.get_by_text("历史试套").locator("visible=true").first.click()
            page.locator("tbody input").nth(0).check()
            page.locator("tbody input").nth(1).check()
            if w > 760:
                page.locator("#compare").click()
            else:
                page.locator(".sx-more").first.click()
                page.locator(".sx-action:visible").filter(has_text="对比").last.click()
            assert page.locator("article").count() == 2
            page.go_back()
            page.wait_for_timeout(150)
            assert not page.locator("#panel").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.screenshot(path=str(OUT / f"page{w}.png"))
            assert not errors, errors
            print("browser", w, "OK")
        b.close()
