"""Build an offline interaction study using only local, non-live data."""

import base64
import json
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parents[1]


def read(p):
    return json.loads(p.read_bytes())


def img(p):
    return (
        "data:image/"
        + p.suffix[1:]
        + ";base64,"
        + base64.b64encode(p.read_bytes()).decode()
    )


data = read(root / "output/automation/catalog.json")
models = []
pictures = {}
for m in data["models"]:
    v = m["vehicle"] or {}
    pictures[m["id"]] = img((root / m["file"]).with_name("side.webp"))
    models.append(
        dict(
            id=m["id"],
            name=m["name"],
            group=m["category"],
            size=m["size"],
            pid=m.get("pattern_id"),
            spec=m["vehicle_id"],
            old=m["original_name"],
            dims=[m[k + "_mm"] for k in ("length", "width", "height")],
            check=bool(
                m["vehicle_status"] != "confirmed"
                and (not v or m["warnings"] or v.get("cab"))
            ),
            why=" · ".join([m["vehicle_reason"], *m["warnings"]]),
            options=[x["id"] for x in m["vehicle_candidates"]],
        )
    )
patterns = [
    dict(
        id=p["id"],
        name=p["name"],
        size=p["size"],
        ok=bool(
            p["valid"]
            and not p["archive"]
            and not p["draft"]
            and not p["conflict"]
            and not p.get("duplicate_of")
        ),
        rev=p["sha256"][:10],
        group=p["category"],
    )
    for p in data["patterns"]
]
cases = []
for file in sorted(
    (root / "output/simulation/automation").glob("*/*.json"), reverse=True
):
    if file.name not in ("job.json", "task.json"):
        continue
    j = read(file)
    if j["state"] != "done":
        continue
    m = next(
        (
            m
            for m in models
            if m["id"] == j["model"].get("id") or m["old"] == j["model"]["name"]
        ),
        None,
    )
    if not m:
        continue
    for angle in ["front-left", "six", "left"]:
        pictures[j["id"] + angle] = img(file.with_name(angle + ".png"))
    cases.append(
        dict(
            id=j["id"],
            mid=m["id"],
            name=m["name"],
            group=m["group"],
            pattern=j["pattern"]["name"],
            hem=list(j["metrics"]["hem"].values()),
            frame=j["metrics"].get("frame", 15),
        )
    )
cases.sort(
    key=lambda j: (
        j["id"].startswith("verify"),
        "2022 Mercedes" not in j["name"],
        "F-150" not in j["name"],
        j["pattern"],
    )
)
out = root / "output/automation/ECS预览.html"
s = (here / "index.html").read_text(encoding="utf-8-sig")
out.write_text(
    s.replace(
        "__PAYLOAD__",
        json.dumps([models, patterns, cases, pictures], ensure_ascii=False).replace(
            "<", r"\u003c"
        ),
    ),
    encoding="utf8",
)
print(out, len(models), len(patterns), len(cases))
