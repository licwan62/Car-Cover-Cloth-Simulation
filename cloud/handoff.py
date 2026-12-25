import cloud_store
"""Read-only F1 specification lookup and reviewed preview exchange."""

import io, json, zipfile
from urllib.parse import urlencode
from urllib.request import urlopen, Request
from flask import request, abort


def resolve(dimension, year):
    url = "http://127.0.0.1:8856/api/v1/vehicle-configs/specs/resolve?" + urlencode(
        dict(market="US", dimension_id=dimension, year=year)
    )
    try:
        with urlopen(
            Request(
                url, headers={"Authorization": request.headers.get("Authorization", "")}
            ),
            timeout=30,
        ) as f:
            result = json.load(f)
    except OSError:
        abort(503, "F1")
    matches = [
        x
        for x in result["items"]
        if x["dimension_id"] == dimension and int(x["year"]) == year
    ]
    if len(matches) != 1:
        abort(409)
    return dict(
        vehicle_id=matches[0]["vehicle_id"],
        year=year,
        source_version=result["source_version"],
    )


def package(db, j):
    out = io.BytesIO()
    folder = j["pattern"] + "/"
    meta = dict(
        project="Simulation 301",
        cloth_object=j["pattern"],
        vehicle_object=j["name"],
        size_hint=j.get("size"),
        frame=j["metrics"]["frame"],
        model_asset_id=j["mid"],
        geometry_sha256=j["geometry"],
        vehicle_id=j["review"].get("vehicle_id"),
        settings=dict(
            job=j["id"],
            svg_sha256=j["svg"],
            engine=j["engine"],
            reverse=j["reverse"],
            source="301_export_six_views.py",
            atlas=j["atlas"],
            script=j["script"],
            dimension_id=j["review"].get("dimension"),
        ),
    )
    with zipfile.ZipFile(out, "w") as z:
        for angle, name in zip(
            "left right front rear front-left rear-right".split(),
            "LEFT RIGHT FRONT REAR LEFT_FRONT_HIGH RIGHT_REAR_LOW".split(),
        ):
            raw = db.execute(
                "select body from images where job=? and angle=?", (j["id"], angle)
            ).fetchone()[0]
            z.writestr(zipfile.ZipInfo(folder + name + ".png"), cloud_store.unpack(raw))
        z.writestr(zipfile.ZipInfo(folder + "metadata.json"), json.dumps(meta))
    out.seek(0)
    return out
