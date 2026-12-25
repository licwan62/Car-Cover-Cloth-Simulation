"""Local, single-pair Blender fit and product render. No server or queue."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
AUTO = ROOT / "scripts/automation"
sys.path.insert(0, str(AUTO))
import batch
from catalog_patterns import _inspect_svg
from seam_naming import pair_seam_paths, parse_seam_name

LIBRARY = ROOT / "blender/vehicle-library"
SVG_ROOT = ROOT / "SVG/缝纫版型"
DEFAULT_CAR = (
    LIBRARY / "m-6e12c94bff37f63e5449/2022 Mercedes-Benz S-Class Maybach Sedan.blend"
)
EVA_BEND = 16.0


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inputs(model, svg, reverse=False, eva_bend=EVA_BEND):
    model = model.resolve(strict=True)
    svg = svg.resolve(strict=True)
    if model.suffix.lower() != ".blend" or not (model.parent / "asset.json").is_file():
        raise ValueError("请选择带 asset.json 的单车库工程")
    a = batch.read(model.parent / "asset.json")
    if (
        model.parent.name != a["id"]
        or a["mesh"]["sha256"] != a["sha256"]
        or a["mesh"]["name"] != a["label"]
        or fingerprint(model) != a["file_sha256"]
    ):
        raise ValueError("车辆文件、几何标识或永久 ID 与单车清单不符")
    if svg.suffix.lower() != ".svg":
        raise ValueError("请选择带裁片、配对缝线和下摆信息的缝纫 SVG")
    raw = svg.read_bytes()
    checked = _inspect_svg(raw)
    fabrics = {
        node.get("id"): node.get("data-fabric")
        for node in ET.fromstring(raw).iter()
        if node.get("id", "").startswith("PANEL_") and node.tag.split("}")[-1] == "path"
    }
    if "firm" in fabrics.values():
        if set(fabrics.values()) != {"firm", "soft"}:
            raise ValueError("混合版型必须逐片标注 firm / soft 材质")
        checked["fabrics"] = fabrics
        checked["eva_bend"] = eva_bend
    car = dict(
        a["mesh"],
        id=a["id"],
        asset_id=a["id"],
        file_sha256=a["file_sha256"],
        file=str(model),
        vehicle_id=(a.get("spec") or {}).get("id"),
    )
    pattern = dict(
        checked, file=str(svg), name=svg.stem, sha256=hashlib.sha256(raw).hexdigest()
    )
    return {
        "model": car,
        "pattern": pattern,
        "reverse": reverse,
        "svg": pattern["sha256"],
    }


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def validate_finish(pattern, stats):
    """Cross-check the rendered mesh adjacency against the original SVG paths."""
    fabrics = pattern.get("fabrics", {})
    if fabrics and stats["fabric"] != fabrics:
        raise RuntimeError("工程的分片材质与当前 SVG 不一致，请核对缓存")
    if fabrics and stats.get("eva_bend") != pattern["eva_bend"]:
        raise RuntimeError("工程中的 EVA 抗弯刚度与请求不同")
    raw = Path(pattern["file"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != pattern["sha256"]:
        raise RuntimeError("渲染过程中 SVG 发生变化")
    names = [
        e.get("id", "")
        for e in ET.fromstring(raw).iter()
        if e.tag.split("}")[-1] == "path"
    ]
    plain, blue = set(), set()
    for pair in pair_seam_paths(names):
        a, b = map(parse_seam_name, pair)
        has_foam = any(fabrics.get("PANEL_" + side.panel) == "firm" for side in (a, b))
        (blue if has_foam else plain).add(a.seam_id)
    if set(stats["seams"]) != blue | plain or not all(stats["seams"].values()):
        raise RuntimeError("缝线路线与 SVG 不一致")
    if set(stats["blue_binding"]) != blue or set(stats["plain_seams"]) != plain:
        raise RuntimeError("蓝色包边或牛津布平缝与 SVG 分片不一致")


def run_blender(folder, label, arguments):
    log = folder / (label + ".log")
    cmd = [
        batch.blender(),
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        *map(str, arguments),
    ]
    with log.open("w", encoding="utf8") as f:
        rc = subprocess.run(
            cmd,
            check=False,
            cwd=folder,
            stdout=f,
            stderr=subprocess.STDOUT,
            timeout=3600,
            env={**os.environ, "PYTHONUTF8": "1"},
        ).returncode
    if rc:
        tail = log.read_text(encoding="utf8", errors="replace")[-1000:]
        raise RuntimeError(f"{label} 失败，日志在 {log}\n{tail}")


def select_files():
    from tkinter import Tk, filedialog

    tk = Tk()
    tk.withdraw()
    try:
        car = filedialog.askopenfilename(
            parent=tk,
            title="1 / 2　选择单车库 Blender 工程",
            filetypes=[("Blender", "*.blend")],
            initialdir=LIBRARY,
        )
        if not car:
            return None
        svg = filedialog.askopenfilename(
            parent=tk,
            title="2 / 2　选择缝纫 SVG",
            filetypes=[("缝纫 SVG", "*.svg")],
            initialdir=SVG_ROOT,
        )
        if svg:
            return Path(car), Path(svg)
    finally:
        tk.destroy()


def main(argv=None):
    ap = argparse.ArgumentParser(description="本地单车套版与商品图渲染")
    ap.add_argument("--model", type=Path, default=DEFAULT_CAR)
    ap.add_argument("--svg", type=Path)
    ap.add_argument("--reverse", action="store_true", help="车头反转 180°")
    ap.add_argument("--width", type=int, default=2400)
    ap.add_argument("--samples", type=int, default=64)
    ap.add_argument("--angle", type=float, default=48)
    ap.add_argument("--elevation", type=float, default=8)
    ap.add_argument("--tape-mm", type=float, default=23)
    ap.add_argument("--smooth", type=int, default=0)
    ap.add_argument("--edge-mm", type=int, choices=(30, 35, 40, 50))
    ap.add_argument(
        "--drape", choices=("crisp", "soft"), help="牛津布硬挺或柔软，复用时自动读取"
    )
    ap.add_argument("--device", choices=["OPTIX", "CPU", "CUDA"], default="OPTIX")
    ap.add_argument("--no-reflectors", action="store_true")
    ap.add_argument("--creases", type=float, default=0, help="EVA 收纳折痕强度 0–2")
    ap.add_argument(
        "--eva-bend",
        type=float,
        default=EVA_BEND,
        help=f"泡沫抗弯刚度相对基准值 20 的倍数 1–{EVA_BEND:g}",
    )
    ap.add_argument("--gathers", type=float, default=0, help="下摆展示褶皱强度 0–2")
    ap.add_argument("--triangles", type=float, help="牛津布三角折面 0–2，0 关闭")
    ap.add_argument(
        "--oxford", choices=("graphite", "silver", "black"), default="graphite"
    )
    ap.add_argument("--white", action="store_true", help="使用白色背景")
    ap.add_argument("--open", action="store_true", help="结束后打开输出文件夹")
    ap.add_argument(
        "--baked", type=Path, help="复用同一车、同一版次的既有 result.blend"
    )
    ap.add_argument("--check", action="store_true", help="仅检查输入")
    args = ap.parse_args(argv)
    legacy = args.smooth or args.gathers or args.creases
    if args.triangles is None:
        args.triangles = 0 if legacy else 1
    if args.triangles and legacy:
        ap.error("三角形态键以原始模拟为基底，请将 smooth、gathers 和 creases 设为 0")
    if args.svg is None:
        selection = select_files()
        if not selection:
            return
        args.model, args.svg = selection
    if not (
        480 <= args.width <= 8192
        and 1 <= args.samples <= 2048
        and 0 <= args.creases <= 2
        and 1 <= args.eva_bend <= EVA_BEND
        and 0 <= args.gathers <= 2
        and 0 <= args.triangles <= 2
        and 0 <= args.smooth <= 40
        and 3 <= args.tape_mm <= 50
        and -180 <= args.angle <= 180
        and 0 < args.elevation < 85
    ):
        ap.error(f"请检查渲染参数、泡沫抗弯倍数（1–{EVA_BEND:g}）或褶皱强度（0–2）")
    job = inputs(args.model, args.svg, args.reverse, args.eva_bend)
    job["edge_mm"] = args.edge_mm or 35
    job["drape"] = args.drape or "crisp"
    car = job["model"]
    pattern = job["pattern"]
    print(
        f"{car['name']}  ×  {pattern['name']} · {pattern['panel_count']} 片 / {pattern['seam_count']} 对缝线",
        flush=True,
    )
    if args.baked:
        bake = args.baked.resolve(strict=True)
        old = batch.read(bake.with_name("input.json"))
        job["drape"] = args.drape or old.get("drape", "soft")
        if job["drape"] != old.get("drape", "soft"):
            raise ValueError("牛津布刚度与缓存不一致，请重新模拟")
        job["edge_mm"] = args.edge_mm or old.get("edge_mm", 50)
        if job["edge_mm"] != old.get("edge_mm", 50):
            raise ValueError("缓存网格精度不一致，请重新烘焙")
        if (
            pattern.get("fabrics")
            and old["pattern"].get("eva_bend", 1.35) != args.eva_bend
        ):
            raise ValueError("旧工程的 EVA 抗弯刚度不一致，请去掉 --baked 重新模拟")
        if (
            bake.name != "result.blend"
            or any(
                car[k] != old["model"].get(k) for k in ("id", "sha256", "file_sha256")
            )
            or old.get("svg") != job["svg"]
            or old["pattern"].get("fabrics") != pattern.get("fabrics")
            or bool(old.get("reverse")) != args.reverse
        ):
            raise ValueError("旧工程的单车、几何、朝向或 SVG 版本不一致，不能复用")
    if pattern.get("fabrics"):
        print("EVA / Oxford", pattern["fabrics"], flush=True)
    if args.check:
        return
    dest = (
        ROOT
        / "output/studio"
        / (
            datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-")
            + uuid.uuid4().hex[:6]
        )
    )
    dest.mkdir(parents=True)
    print("输出目录", dest, flush=True)
    write(dest / "input.json", job)
    if not args.baked:
        print("1 / 2   生成碰撞外壳、建立缝合、烘焙布料…", flush=True)
        bake = dest / "result.blend"
        run_blender(dest, "physics", ["-P", HERE / "bake.py", "--", dest])
        if (
            fingerprint(args.model) != car["file_sha256"]
            or fingerprint(args.svg) != job["svg"]
        ):
            raise RuntimeError("计算期间源文件发生变化，请重新计算")
    else:
        print("1 / 2   复用已验证的模拟工程", flush=True)
    print("2 / 2   生成包边、织物细节和影棚场景…", flush=True)
    out = dest / "hero.png"
    render = [
        bake,
        "-P",
        HERE / "render.py",
        "--",
        out,
        "--width",
        args.width,
        "--samples",
        args.samples,
        "--smooth",
        args.smooth,
        "--tape-mm",
        args.tape_mm,
        "--angle",
        args.angle,
        "--elevation",
        args.elevation,
        "--creases",
        args.creases,
        "--gathers",
        args.gathers,
        "--triangles",
        args.triangles,
        "--oxford",
        args.oxford,
        "--save",
    ]
    if args.white:
        render.append("--white")
    if not args.no_reflectors:
        render.append("--reflectors")
    device = args.device
    try:
        run_blender(dest, "render", render + ["--device", device])
    except RuntimeError:
        if device == "CPU":
            raise
        print("GPU 渲染未完成，切到 CPU 重试", flush=True)
        device = "CPU"
        run_blender(dest, "render-cpu", render + ["--device", device])
    for f in [out, out.with_suffix(".blend"), out.with_suffix(".json")]:
        if not f.stat().st_size:
            raise RuntimeError("缺少输出 " + str(f))
    stats = batch.read(out.with_suffix(".json"))
    validate_finish(pattern, stats)
    write(
        dest / "report.json",
        {
            "inputs": job,
            "physics": str(bake),
            "metrics": batch.read(bake.with_name("metrics.json")),
            "render": stats,
            "device": device,
            "settings": vars(args)
            | {"model": str(args.model), "svg": str(args.svg), "baked": str(bake)},
            "image_sha256": fingerprint(out),
        },
    )
    print("商品效果图", out)
    if stats["over_20mm"]:
        print(
            "注意：原始模拟有未合拢针位，商品图已对展示网格做合缝处理，不能作为适配证据。"
        )
    if args.open:
        os.startfile(dest)


if __name__ == "__main__":
    main()
