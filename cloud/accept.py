"""Run on ECS with the isolated acceptance database only."""

from service import *
import sys

with app.app_context(), connect(True) as db:
    g.actor = "acceptance"
    if "seed" in sys.argv:
        db.execute("begin immediate")
        for n, (car, svg) in enumerate(
            [
                ("2022 Mercedes-Benz S-Class Maybach", "3XXL_0915_sewing"),
                ("2015 Ford F-150 SuperCab", "PKL_HAIL-"),
                ("2018 Ford F-150 SuperCrew", "PKXL_HAIL-"),
            ]
        ):
            (m,) = [x for x in DATA["models"].values() if x["name"].startswith(car)]
            (p,) = [
                x
                for x in DATA["patterns"].values()
                if x["name"].startswith(svg) and not x["archive"]
            ]
            d = dict(key=str(n) * 32, models=[m["id"]], patterns={p["id"]: p["sha256"]})
            a = create(db, d, True)
            assert create(db, d, True) == a
    for j in jobs(db):
        print(
            j["id"],
            j["name"],
            j["pattern"],
            j["state"],
            j["attempt"],
            j.get("metrics"),
            j.get("log", "")[-120:],
        )
    print(db.execute("select count(*) from images").fetchone())
