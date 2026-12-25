"""Local-only refresh following a successful asset catalog scan."""

import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import batch, vehicle_library as lib
else:
    import batch
    import vehicle_library as lib

WEB = "garbage-compare.html"
LITE = "garbage-lite.blend"
MODES = {"glb": "", "high": "-high", "material": "-material"}


SIZE_CODES = {
    size: prefix + str(i)
    for prefix, group in (
        ("H", "2S 2M 2L 2XL 2XXL"),
        ("V", "5S 5M 5L 5XL 5XXL"),
        ("S", "3S 3M 3L 3XL 3XXL-520 3XXL-550"),
        ("C", "3S-0 3M-0 3L-0 3XL-0 3XXL-520-0 3XXL-550-0"),
        ("L", "4S-0 4M-0 4L-0 4XL-0 4XXL-0"),
        ("Y", "YS-380 YS YM YL YXL YXXL-525 YXXL-545 YXXL-585"),
        ("J", "JP-S"),
        ("P", "PK-S PK-M PK-L PK-XL PK-XXL-645 PK-XXL-680"),
    )
    for i, size in enumerate(group.split())
}


def coded_rows(rows):
    # Preserve existing parking rows, including the unmapped legacy size 2L+.
    extra = {"A": ("2M", "2L"), "B": ("3S", "3M"), "E": ("5S", "5M"),
             "G": ("YXXL-585", None)}
    result = []
    for letter, family, label, en, parts in rows:
        sizes = parts.split()
        if letter in extra:
            size, before = extra[letter]
            if size not in sizes:
                sizes.insert(sizes.index(before) if before in sizes else len(sizes), size)
        result.append([letter, family, label, en, " ".join(sizes)])
    return result


def plan_for(previous, assets):
    old = {p["id"]: p for p in previous["cars"]}
    if set(old) - assets.keys():
        raise ValueError("停车场已有模型缺失，请核对资产库")
    rows = coded_rows([row for row in previous["rows"] if row[0] != "J"])
    # Reserve a separate row above A only once a JP-S asset arrives.
    if any((old[mid].get("size") if mid in old and old[mid]["sha"] == asset["file_sha256"]
            else (asset.get("spec") or {}).get("size")) == "JP-S" for mid, asset in assets.items()):
        rows.insert(0, ["J", "JP", "JP-S", "JP-S", "JP-S"])
    by_size = {size: r[0] for r in rows for size in r[4].split()}
    items = []
    for mid, a in assets.items():
        m = a["mesh"]
        p = old.get(mid)
        if p and p["sha"] == a["file_sha256"]:
            p = dict(p)
        else:
            s = a.get("spec") or {}
            if s.get("size") not in by_size:
                raise ValueError(f"{mid} 缺少可用尺码，补充车型后重试停车场刷新")
            p = dict(
                id=mid,
                sha=a["file_sha256"],
                name=a["label"],
                file=f"blender/vehicle-library/{mid}/" + m["file"],
                size=s["size"],
                row=by_size[s["size"]],
                method="单车清单",
                market=s["market"],
                reference=s["id"],
                reference_size=s["size"],
                reference_mm=s["length_mm"],
                dims=[m[k + "_mm"] for k in ("length", "width", "height")],
                v=m["vertices"],
                f=m["faces"],
            )
        p["size_code"] = SIZE_CODES.get(p.get("size"), "")
        p.update(review=a["review"], note=a["note"])
        items.append(p)
    items.sort(key=lambda p: (p["row"], p["dims"], p["name"], p["id"]))
    for i, row in enumerate(rows):
        for j, p in enumerate(q for q in items if q["row"] == row[0]):
            p.update(
                slot=f"{row[0]}{j + 1:02}",
                x=j * 3.5,
                y=round((len(rows) - 1 - i) * 8.6, 2),
            )
    examples = previous.get("examples", ["B09", "F10", "H10"])
    slots = {p["id"]: p["slot"] for p in items}
    return dict(
        rows=rows,
        size_codes=SIZE_CODES,
        cars=items,
        examples=[slots[p["id"]] for p in old.values() if p["slot"] in examples],
    )


def web_data(file):
    text = file.read_text("utf8")
    line = next(l for l in text.splitlines() if l.startswith("const cars="))
    return text, line, {v["id"]: v for v in json.loads(line[11:-1])}


def write_web(root, stage, plan, changed, *, replay=False):
    page, line, existing = web_data(root / "blender" / WEB)
    entries = []
    rows = {r[0]: r for r in plan["rows"]}
    for p in plan["cars"]:
        c = existing.get(p["id"], {}).copy()
        if p["slot"] in changed:
            photo = (root / p["file"]).with_name("side.webp").read_bytes()
            c = dict(
                matchQuery="",
                shape={k: None for k in next(iter(existing.values()))["shape"]},
                photo="data:image/webp;base64," + base64.b64encode(photo).decode(),
            )
            for key, suffix in MODES.items():
                path = stage / ("web3d" + suffix) / (p["slot"] + ".glb")
                meta = lib.read(path.with_suffix(".json"))
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if digest != meta["digest"] or meta["source"] != p["sha"]:
                    raise ValueError(path)
                name = p["slot"] + "-" + digest[:16] + ".glb"
                c[key] = name
                buf = (
                    b'window.vehicleModel("'
                    + name.encode()
                    + b'","'
                    + base64.b64encode(data)
                    + b'");'
                )
                target = root / "blender/garbage-models" / (name + ".js")
                if target.exists():
                    if target.read_bytes() != buf:
                        raise ValueError(target)
                else:
                    temp = stage / target.name
                    temp.write_bytes(buf)
                    if not replay:
                        temp.rename(target)
        c.update(
            {
                k: p[k]
                for k in "slot name dims size method market reference reference_mm reference_size id review".split()
            }
        )
        c["series"], c["type"] = rows[p["row"]][1:3]
        c["profiles"] = lib.read(stage / "fast/profiles" / (p["slot"] + ".json"))
        entries.append(c)
    replacement = (
        "const cars="
        + json.dumps(entries, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        )
        + ";"
    )
    (stage / WEB).write_text(page.replace(line, replacement), encoding="utf8")
    actual = web_data(stage / WEB)[2]
    if len(actual) != len(entries) or any(
        actual[p["id"]]["slot"] != p["slot"] for p in plan["cars"]
    ):
        raise ValueError("对比页车位不一致")


def replace_all(files, backup):
    backup.mkdir()
    saved = []
    try:
        for src, dst in files:
            old = backup / f"{len(saved)}-{dst.name}"
            if dst.exists():
                shutil.copy2(dst, old)
            os.replace(src, dst)
            saved.append((old, dst))
    except BaseException:
        for old, dst in reversed(saved):
            if old.exists():
                os.replace(old, dst)
            else:
                dst.unlink(missing_ok=True)
        raise


def refresh(root, blender=None, *, replay=None):
    state = root / "output/parking-single"
    b = root / "blender"
    if not (state / "plan.json").is_file():
        raise ValueError(
            "单车已登记，缺少 output/parking-single/plan.json，请恢复停车场清单后刷新"
        )
    previous = lib.read(state / "plan.json")
    old = {p["id"]: p for p in previous["cars"]}
    assets = {
        f.parent.name: lib.read(f)
        for f in (b / "vehicle-library").glob("m-*/asset.json")
    }
    current = {mid: a["file_sha256"] for mid, a in assets.items()}
    if (
        not replay
        and current == {mid: p["sha"] for mid, p in old.items()}
        and (b / WEB).is_file()
        and (b / LITE).is_file()
    ):
        return False
    if not (b / WEB).is_file():
        raise ValueError("缺少本机对比页模板")
    if replay:
        if replay not in old:
            raise ValueError(replay)
        previous["cars"] = [p for p in previous["cars"] if p["id"] != replay]
        del old[replay]
    plan = plan_for(previous, assets)
    existing = web_data(b / WEB)[2]
    changed = []
    with tempfile.TemporaryDirectory(dir=root / "output", prefix="single-") as tmp:
        r = Path(tmp)
        fast = r / "fast"
        workers = root / "scripts/blender/performance/parking"
        fast.mkdir()
        for f in workers.glob("*.py"):
            shutil.copy2(f, r if f.name == "signs.py" else fast)
        for k in ["shells", "profiles"]:
            (fast / k).mkdir()
        (r / "plan.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf8"
        )
        with (r / "garbage-车位表.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            w = csv.writer(stream)
            w.writerow(
                "车位,尺码集合,尺码代码,车型分区,车辆,模型长 mm,模型宽 mm,模型高 mm,分组依据,尺码市场,原库审核,参考车型（候选）,参考尺码,参考长 mm,原库说明,X m,Y m,车底 Z m,永久 ID,关联路径".split(
                    ","
                )
            )
            for p in plan["cars"]:
                mid = p["id"]
                slot = p["slot"]
                q = old.get(mid)
                c = existing.get(mid)
                w.writerow(
                    [
                        slot,
                        p["size"],
                        p["size_code"],
                        next(row[2] for row in plan["rows"] if row[0] == p["row"]),
                        p["name"],
                        *p["dims"],
                        p["method"],
                        p["market"],
                        p["review"],
                        p["reference"],
                        p["reference_size"],
                        p["reference_mm"],
                        p["note"],
                        p["x"],
                        p["y"],
                        0,
                        mid,
                        p["file"],
                    ]
                )
                if (
                    not q
                    or p["sha"] != q["sha"]
                    or not c
                    or not all(
                        (b / "garbage-models" / (c[k] + ".js")).exists() for k in MODES
                    )
                ):
                    changed.append(slot)
                    continue
                shell = state / "fast/shells" / (mid + ".npz")
                if shell.exists():
                    shutil.copy2(shell, fast / "shells" / shell.name)
                    for ext in [".json", ".npz"]:
                        f = state / "fast/profiles" / (q["slot"] + ext)
                        if f.exists():
                            shutil.copy2(f, fast / "profiles" / (slot + ext))
        import PIL

        env = dict(
            os.environ, VEHICLE_PIL=str(Path(PIL.__file__).parents[1]), PYTHONUTF8="1"
        )
        env.pop("PYTHONOPTIMIZE", None)

        def run(script, *args, file=None):
            cmd = [
                blender or batch.blender(),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
            ]
            if file:
                cmd.append(file)
            cmd.extend(["--python-exit-code", "1", "-P", script, "--", *args])
            proc = subprocess.run(
                cmd,
                cwd=root,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=1800,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode:
                raise RuntimeError(proc.stdout.decode("utf8", "replace")[-1800:])

        for name in ["make_shells.py", "project_blender.py"]:
            run(fast / name, sys.executable)
        run(r / "signs.py")
        run(fast / "build.py")
        run(root / "tests/blender/check_parking_compare.py", file=r / LITE)
        if changed:
            for suffix in MODES.values():
                run(
                    root / "cloud/compare/viewer/export.py",
                    "--parking-stage",
                    str(r),
                    *changed,
                    *(["-" + suffix] if suffix else []),
                )
        write_web(root, r, plan, changed, replay=bool(replay))
        print(
            "停车场及本机对比页核验", len(assets), "辆，重建车位", changed, flush=True
        )
        if replay:
            return True
        if {
            f.parent.name: lib.read(f)["file_sha256"]
            for f in (b / "vehicle-library").glob("m-*/asset.json")
        } != current:
            raise ValueError("构建时资产库已变动，请重试")
        from PIL import Image

        with Image.open(fast / "lite.png") as overview:
            overview.thumbnail((950, 700))
            overview.save(r / "preview.png")
        files = [
            (r / "preview.png", state / "preview.png"),
            (r / WEB, b / WEB),
            (r / LITE, b / LITE),
            (r / "garbage-车位表.csv", state / "garbage-车位表.csv"),
            (fast / "lite.png", state / "fast/lite.png"),
        ]
        for k in ["shells", "profiles"]:
            for f in (fast / k).iterdir():
                files.append((f, state / "fast" / k / f.name))
        files.append((r / "plan.json", state / "plan.json"))
        replace_all(files, r / "backup")
    return True
