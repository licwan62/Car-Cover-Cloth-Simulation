"""Run from the Simulator root with pytest."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/automation"))
import batch


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "ROOT", tmp_path)
    monkeypatch.setattr(batch, "RUNS", tmp_path / "jobs")
    m = {
        "id": "A",
        "file": "blender/collection/a.blend",
        "name": "Car",
        "pattern_id": "1",
        "pattern_status": "automatic",
    }
    p = {"id": "1", "file": "SVG/缝纫版型/a.svg", "name": "Test", "valid": True}
    for item in (m, p):
        path = tmp_path / item["file"]
        path.parent.mkdir(parents=True)
        path.write_bytes(b"test")
    return {
        "models": [m, m | {"id": "B", "pattern_status": "review"}],
        "patterns": [p, p | {"id": "2"}],
    }


def test_matrix(inventory):
    jobs = batch.plan(inventory, ["A", "B", "A"], ["1", "2"])
    assert len(jobs) == 4
    for job in jobs:
        assert job["mode"] == "trial"
        batch.save(job)
    assert len(batch.history()) == 4
    batch.save(jobs[0], state="cancelled")
    assert sum(j["state"] == "queued" for j in batch.history()) == 3


def test_no_implicit_fallback(inventory):
    assert batch.plan(inventory, ["A"], [])[0]["mode"] == "matched"
    with pytest.raises(ValueError):
        batch.plan(inventory, ["A", "B"], [])
    inventory["patterns"][0]["valid"] = False
    with pytest.raises(ValueError):
        batch.plan(inventory, ["A"], ["1"])


def test_changed_input(inventory):
    j = batch.plan(inventory, ["A"], [])[0]
    (batch.ROOT / j["pattern"]["file"]).write_bytes(b"new")
    with pytest.raises(ValueError, match="输入已变化"):
        batch.execute(j)
    inventory["models"][0]["library_stamp"] = [0, 0]
    with pytest.raises(ValueError, match="刷新索引"):
        batch.plan(inventory, ["A"], [])


def test_escape(inventory):
    inventory["patterns"][0]["file"] = "scripts/automation/server.py"
    with pytest.raises(ValueError):
        batch.plan(inventory, ["A"], ["1"])


def test_multi_assignments(inventory):
    inventory["models"][0]["pattern_ids"] = ["1", "2", "1"]
    jobs = batch.plan(inventory, ["A"], [])
    assert [j["pattern"]["id"] for j in jobs] == ["1", "2"]
    assert len(batch.plan(inventory, ["A"], ["2"])) == 1
