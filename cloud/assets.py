"""Build a private station manifest and an allowlisted ECS release."""

import hashlib, json, sys, shutil, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FROZEN = ROOT / "output/fit-release/frozen"
sys.path.insert(0, str(FROZEN / "scripts/automation"))
import batch, catalog as c

c.ROOT = ROOT
c.CARS = ROOT.parent / "all_cars_data"
c.LINKS = ROOT / "config/automation/catalog_links.json"

OUT = ROOT / "output/fit-release"
KEY = Path.home() / ".fit-station"


def engine():
    h = hashlib.sha256()
    for p in sorted(
        [
            *FROZEN.glob("scripts/blender/**/*.py"),
            *FROZEN.glob("scripts/modules/**/*.py"),
            *(
                FROZEN / "scripts/automation" / f
                for f in ["batch.py", "simulate.py", "views.py", "catalog_blender.py"]
            ),
        ]
    ):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


def pick(obj, fields):
    return {k: obj.get(k) for k in fields.split()}


def write(p, x):
    p.write_text(json.dumps(x, ensure_ascii=False), encoding="utf8")


def build(dest=OUT):
    public = dest / "bundle"
    pics = public / "images"
    pics.mkdir(parents=True, exist_ok=True)
    cat = c._build(c._scan(None), *c.read_reference(c.CARS, "US"), c._links())
    cat["drawings"], cat["sources"]["f0"] = c.registry.drawings(c.CARS, ROOT)
    c.registry.attach(cat, c._links())
    data = dict(
        engine=engine(),
        a0=cat["sources"]["a0"]["version"],
        f0=cat["sources"]["f0"]["version"],
        models={},
        patterns={},
        history=[],
        drawings=[],
    )
    for m in cat["models"]:
        batch.fingerprint(m, "blender/collection")
        x = pick(
            m,
            "id name original_name alias_ids category size length_mm width_mm height_mm length_axis sha256 file_sha256 vehicle_status vehicle_id vehicle_candidates vehicle_reason warnings pattern_id drawing_ids",
        )
        x["image"] = m["id"] + ".webp"
        shutil.copy((ROOT / m["file"]).with_name("side.webp"), pics / x["image"])
        data["models"][m["id"]] = x
    for p in cat["patterns"]:
        x = pick(
            p,
            "id name size category sha256 valid archive draft conflict duplicate_of panel_count seam_count",
        )
        x["ok"] = bool(
            p["valid"]
            and not any(x[k] for k in ["archive", "draft", "conflict", "duplicate_of"])
        )
        data["patterns"][p["id"]] = x
    for d in cat["drawings"]:
        data["drawings"].append(
            pick(d, "id vehicle pattern_code category edition pdf_sha256 year_ranges")
        )
    for f in (ROOT / "output/simulation/automation").glob("*/*.json"):
        if f.name not in ("task.json", "job.json"):
            continue
        j = batch.read(f)
        if j["state"] != "done":
            continue
        matches = [
            m
            for m in cat["models"]
            if j["model"].get("id") == m["id"]
            or m["original_name"] == j["model"]["name"]
        ]
        image = j["id"] + ".png"
        shutil.copy(f.with_name("six.png"), pics / image)
        data["history"].append(
            dict(
                id=j["id"],
                name=j["model"]["name"],
                mid=matches[0]["id"] if len(matches) == 1 else None,
                pattern=j["pattern"]["name"],
                svg=j.get("svg"),
                metrics=j["metrics"],
                image=image,
                state="历史",
            )
        )
    write(dest / "station.json", cat)
    write(public / "assets.json", data)
    print(
        len(data["models"]),
        len(data["patterns"]),
        sum(p["ok"] for p in data["patterns"].values()),
        len(data["history"]),
        len(data["drawings"]),
        data["engine"],
    )


def pack():
    with zipfile.ZipFile(OUT / "release.zip", "w", 8) as z:
        for p in (OUT / "bundle").rglob("*"):
            if p.is_file() and (
                p.name == "assets.json" or p.suffix in [".png", ".webp"]
            ):
                z.write(p, p.relative_to(OUT / "bundle"))
        for n in [
            "service.py", "cloud_store.py",
            "index.html",
            "install.sh",
            "accept.py",
            "handoff.py",
            "exports.py",
            "gallery.py",
            "delta.py",
        ]:
            z.write(HERE / n, n)


if __name__ == "__main__":
    if "pack" in sys.argv:
        pack()
    else:
        build()
