"""CLI checks that never launch Blender or contact the queue."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/studio"))
import fit


@pytest.fixture
def pair(tmp_path):
    d = tmp_path / "m-123"
    d.mkdir()
    car = d / "sample.blend"
    car.write_bytes(b"vehicle")
    meta = {
        "id": d.name,
        "mesh": {"name": "sample", "sha256": "abc"},
        "sha256": "abc",
        "label": "sample",
        "file_sha256": fit.fingerprint(car),
    }
    (d / "asset.json").write_text(json.dumps(meta))
    svg = tmp_path / "选择 1.svg"
    ids = "PANEL_LEFT PANEL_RIGHT PANEL_TOP S001_TOP S001_LEFT S002_TOP S002_RIGHT HEM_TOP_FRONT HEM_TOP_REAR HEM_LEFT HEM_RIGHT"
    svg.write_text(
        "<svg>"
        + "".join(f'<path id="{key}" d="M0,0L1,0L1,1Z"/>' for key in ids.split())
        + "</svg>"
    )
    return car, svg


def test_one_pair(pair):
    car, svg = pair
    job = fit.inputs(car, svg)
    assert job["pattern"]["seam_count"] == 2
    assert job["svg"] == fit.fingerprint(svg)
    assert job["model"]["file"] == str(car.resolve())
    assert job["pattern"]["file"] == str(svg.resolve())


def test_unregistered_edit(pair):
    car, svg = pair
    car.write_bytes(b"changed")
    with pytest.raises(ValueError, match="清单"):
        fit.inputs(car, svg)


def test_drawing_without_seams(pair):
    car, svg = pair
    svg.write_text('<svg><path d="M1,2L1,4Z"/></svg>')
    with pytest.raises(ValueError):
        fit.inputs(car, svg)


def test_cache_requires_same_pair(pair):
    car, svg = pair
    blend = svg.with_name("result.blend")
    blend.touch()
    fit.write(blend.with_name("input.json"), fit.inputs(car, svg))
    argv = ["--model", str(car), "--svg", str(svg), "--check", "--baked", str(blend)]
    fit.main(argv)
    fit.main([*argv, "--edge-mm", "50", "--oxford", "silver"])
    with pytest.raises(ValueError, match="牛津布刚度"):
        fit.main([*argv, "--drape", "crisp"])
    with pytest.raises(SystemExit):
        fit.main([*argv, "--triangles", "3"])
    with pytest.raises(ValueError, match="网格精度"):
        fit.main([*argv, "--edge-mm", "35"])
    with pytest.raises(ValueError, match="不一致"):
        fit.main([*argv, "--reverse"])
    svg.write_text(svg.read_text() + "\n")
    with pytest.raises(ValueError, match="不一致"):
        fit.main(argv)


def test_hail_fabric_mapping(pair):
    car, svg = pair
    xml = svg.read_text().replace('id="PANEL_TOP"', 'id="PANEL_TOP" data-fabric="firm"')
    svg.write_text(xml)
    with pytest.raises(ValueError, match="逐片"):
        fit.inputs(car, svg)
    for side in ["LEFT", "RIGHT"]:
        xml = xml.replace(f'id="PANEL_{side}"', f'id="PANEL_{side}" data-fabric="soft"')
    svg.write_text(xml)
    job = fit.inputs(car, svg)
    assert job["pattern"]["eva_bend"] == 16.0
    assert job["pattern"]["fabrics"] == {
        "PANEL_TOP": "firm",
        "PANEL_LEFT": "soft",
        "PANEL_RIGHT": "soft",
    }
    bake = svg.with_name("result.blend")
    bake.touch()
    fit.write(bake.with_name("input.json"), job)
    args = ["--model", str(car), "--svg", str(svg), "--baked", str(bake), "--check"]
    fit.main(args)
    with pytest.raises(SystemExit):
        fit.main([*args, "--eva-bend", "17"])
    with pytest.raises(ValueError, match="抗弯"):
        fit.main([*args, "--eva-bend", "1.35"])
    job["pattern"].pop("eva_bend")
    fit.write(bake.with_name("input.json"), job)
    with pytest.raises(ValueError, match="抗弯"):
        fit.main(args)
    fit.main([*args, "--eva-bend", "1.35"])
    job["pattern"].pop("fabrics")
    fit.write(bake.with_name("input.json"), job)
    with pytest.raises(ValueError, match="不一致"):
        fit.main(
            ["--model", str(car), "--svg", str(svg), "--baked", str(bake), "--check"]
        )


def test_oxford_seams_and_foam_edges(pair):
    car, svg = pair
    stats = {
        "seams": {"S001": 1, "S002": 1},
        "plain_seams": ["S001", "S002"],
        "blue_binding": [],
    }
    fit.validate_finish(fit.inputs(car, svg)["pattern"], stats)
    xml = svg.read_text()
    for side in ["LEFT", "RIGHT", "TOP"]:
        fabric = "firm" if side == "LEFT" else "soft"
        xml = xml.replace(
            f'id="PANEL_{side}"', f'id="PANEL_{side}" data-fabric="{fabric}"'
        )
    svg.write_text(xml)
    pattern = fit.inputs(car, svg)["pattern"]
    stats.update(
        fabric=pattern["fabrics"],
        eva_bend=pattern["eva_bend"],
        plain_seams=["S002"],
        blue_binding=["S001"],
    )
    fit.validate_finish(pattern, stats)
    with pytest.raises(RuntimeError, match="平缝"):
        fit.validate_finish(
            pattern, dict(stats, plain_seams=[], blue_binding=["S001", "S002"])
        )
    svg.write_text(xml + " ")
    with pytest.raises(RuntimeError, match="SVG 发生变化"):
        fit.validate_finish(pattern, stats)


@pytest.mark.parametrize(
    "option, value", [("--eva-bend", "0"), ("--creases", "2.5"), ("--gathers", "-1")]
)
def test_material_limits(pair, option, value):
    car, svg = pair
    with pytest.raises(SystemExit):
        fit.main(["--model", str(car), "--svg", str(svg), "--check", option, value])
