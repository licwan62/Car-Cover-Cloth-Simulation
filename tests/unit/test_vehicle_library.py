import json
import sqlite3

import pytest

from scripts.automation import batch, catalog
from scripts.automation import sketchfab_import as sf
from scripts.automation import vehicle_library as lib

UID = "9" * 32
CAR = {
    "market": "US",
    "years": "2015-2018",
    "make": "Ford",
    "model": "F-150",
    "body": "Pickup",
    "cab": "SuperCrew",
    "bed": "5.5",
    "version": "",
    "length_mm": 5890,
    "height_mm": 1953,
    "width_mm": 2029,
    "size": "PK-L",
    "id": "Ford F-150 Pickup 2015-2018 SuperCrew 5.5 US",
}
SOURCE = {"uid": UID, "title": "2018 Ford F150 Lariat", "file": "original.glb"}


def write(p, v):
    p.write_text(json.dumps(v), encoding="utf-8")


@pytest.fixture
def library(tmp_path):
    a = sf.make_job(SOURCE, CAR, 2018, "a0")
    base = tmp_path / lib.LIBRARY
    folder = base / a["id"]
    folder.mkdir(parents=True)
    f = folder / "new-name.blend"
    f.write_bytes(b"blender")
    a.update(
        mesh={
            "name": a["label"],
            "length_mm": 5890,
            "width_mm": 2450,
            "height_mm": 1953,
            "warnings": [],
            "sha256": "mesh",
        },
        file_sha256=lib.sha(f),
        sha256="mesh",
    )
    write(
        base / "library.json", {"schema": 1, "baseline": [a["id"]], "source_issues": []}
    )
    write(folder / "asset.json", a)
    return tmp_path, a, f


def test_new_import_pending_and_rename(library, monkeypatch):
    root, a, f = library
    monkeypatch.setattr(batch, "ROOT", root)
    first = lib.scan(root)["models"][0]
    assert (
        first["asset_id"] == a["id"]
        and first["name"] == "2018 Ford F-150 SuperCrew 5.5ft"
    )
    options, automatic, _ = lib.match(first, {CAR["id"]: CAR}, "US")
    assert options == [CAR] and automatic is None
    assert first["suggested_id"] == CAR["id"]
    f.rename(f.with_name("other.blend"))
    m = lib.scan(root)["models"][0]
    assert m["asset_id"] == first["asset_id"] and m["file"].endswith("/other.blend")
    a["review"] = "自动候选"
    write(f.parent / "asset.json", a)
    m = lib.scan(root)["models"][0]
    assert lib.match(m, {CAR["id"]: CAR}, "US")[1] == CAR["id"]
    assert lib.match(m, {CAR["id"]: CAR | {"bed": "6.5"}}, "US")[1] is None
    assert lib.match(m, {}, "EU")[1] is None
    m["id"] = a["id"]
    assert batch.fingerprint(m, "blender/collection")
    (root / m["file"]).write_bytes(b"changed")
    with pytest.raises(ValueError):
        lib.scan(root)
    with pytest.raises(ValueError):
        batch.fingerprint(m, "blender/collection")


def test_legacy_id_conflict(library):
    root, a, f = library
    a["origins"].append(a["origins"][0])
    write(f.parent / "asset.json", a)
    with pytest.raises(ValueError, match="别名冲突"):
        lib.scan(root)


def test_missing_model(library):
    root, _, f = library
    f.rename(f.with_suffix(".missing"))
    with pytest.raises(ValueError, match="需要一个"):
        lib.scan(root)


def test_url_and_year():
    assert (
        sf.uid_from_url("https://sketchfab.com/3d-models/truck-" + UID + "?x=y") == UID
    )
    for url in [
        "https://sketchfab.com.example.org/models/" + UID,
        "https://sketchfab.com/" + UID,
        "https://other.com/models/" + UID,
        "http://sketchfab.com/models/" + UID,
    ]:
        with pytest.raises(ValueError):
            sf.uid_from_url(url)
    with pytest.raises(ValueError):
        sf.make_job(SOURCE, CAR, 2021, "a0")


def test_link_tables_and_review(library, monkeypatch):
    root, a, _ = library
    monkeypatch.setattr(catalog, "ROOT", root)
    monkeypatch.setattr(
        catalog,
        "scan_patterns",
        lambda *args: [
            {
                "id": "p",
                "name": "none",
                "valid": True,
                "archive": False,
                "draft": False,
                "kind": "standard",
                "token": "xyz",
                "size_candidates": [],
                "conflict": False,
            }
        ],
    )
    vehicles = {CAR["id"]: CAR}
    data = catalog._build(
        lib.scan(root), vehicles, [], {"market": "US", "version": "a0"}, {}
    )
    m = data["models"][0]
    assert m["id"] == a["id"] and not m["vehicle_id"]
    dest = root / "out"
    lib.export(data, dest, vehicles)
    db = sqlite3.connect(dest / "vehicles.sqlite")
    assert db.execute("select count(*) from linked").fetchone() == (0,)
    db.close()
    catalog._resolve(
        m, data["patterns"], {"vehicle": {"row": CAR, "model_sha256": "mesh"}}
    )
    assert m["vehicle_status"] == "confirmed" and not lib.needs_review(m)
    lib.export(data, dest, vehicles)
    db = sqlite3.connect(dest / "vehicles.sqlite")
    assert db.execute("select model_asset_id from linked").fetchone() == (m["id"],)
    db.close()
