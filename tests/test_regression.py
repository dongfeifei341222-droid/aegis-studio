"""Tests for the repair regression report (what a repair must not change)."""
import pytest

from backend.concept import concept_build
from backend.regression import compare_invariants, describe, snapshot

pytestmark = pytest.mark.unit


def result(volume=1000.0, bbox=None, solids=1, free_edges=0, holes=None):
    measurements = {"volumeMm3": volume, "solidCount": solids, "freeEdges": free_edges}
    if holes is not None:
        measurements["circleRadii"] = holes
    return {
        "status": "ok",
        "stats": {"volumeMm3": volume, "bboxMm": bbox or {"x": 100.0, "y": 50.0, "z": 10.0}, "solidCount": solids},
        "dimensionChecks": {"status": "pass", "checks": [], "measurements": measurements},
    }


def test_snapshot_reads_build_numbers():
    saved = snapshot(result(volume=1234.5, holes={"3.300": 4}))
    assert saved["volumeMm3"] == 1234.5
    assert saved["bboxMm"] == {"x": 100.0, "y": 50.0, "z": 10.0}
    assert saved["solidCount"] == 1
    assert saved["freeEdges"] == 0
    assert saved["holeDiameters"] == {"3.300": 4}


def test_identical_results_are_kept():
    report = compare_invariants(snapshot(result()), snapshot(result()))
    assert report["status"] == "kept"
    assert all(change["status"] == "kept" for change in report["changes"])
    assert "均未变化" in describe(report)


def test_volume_drift_beyond_one_percent_is_reported():
    report = compare_invariants(snapshot(result(volume=1000.0)), snapshot(result(volume=1000.0 * (1 + 0.02))))
    volume = next(change for change in report["changes"] if change["id"] == "volumeMm3")
    assert report["status"] == "changed"
    assert volume["status"] == "changed"
    assert volume["delta"] == "+2.00%"
    assert "体积" in describe(report)


def test_small_volume_drift_within_tolerance_is_kept():
    report = compare_invariants(snapshot(result()), snapshot(result(volume=1005.0)))
    assert report["status"] == "kept"


def test_bbox_shift_is_measured_in_millimetres():
    moved = result(bbox={"x": 100.5, "y": 50.0, "z": 10.0})
    report = compare_invariants(snapshot(result()), snapshot(moved))
    bbox = next(change for change in report["changes"] if change["id"] == "bboxMm.x")
    assert bbox["status"] == "changed"
    assert bbox["delta"] == "+0.500 mm"


def test_new_free_edges_and_hole_loss_count_as_changes():
    report = compare_invariants(
        snapshot(result(free_edges=0, holes={"3.300": 4})),
        snapshot(result(free_edges=2, holes={"3.300": 2})),
    )
    ids = {change["id"]: change for change in report["changes"]}
    assert ids["freeEdges"]["status"] == "changed"
    assert ids["holeDiameters"]["status"] == "changed"
    assert report["status"] == "changed"


def test_a_failed_build_is_not_comparable():
    failed = {"status": "error", "stats": {}, "dimensionChecks": {}}
    report = compare_invariants(snapshot(result()), snapshot(failed))
    assert report["status"] == "unknown"
    assert "无法比较" in describe(report)


def test_concept_flow_reports_what_a_repair_changed(monkeypatch):
    accepted = result(volume=1000.0)
    repaired = result(volume=1200.0)
    builds = [accepted, repaired]

    def fake_build(document, exports=("mesh",), **kwargs):
        return builds.pop(0)

    # First build "fails" its acceptance so the loop repairs; second build passes.
    first = result(volume=1000.0)
    first["dimensionChecks"] = {
        "status": "issues",
        "checks": [
            {"id": "wall", "label": "壁厚/最小间距", "status": "fail", "detail": "2 mm 小于声明壁厚 3 mm"}
        ],
        "measurements": first["dimensionChecks"]["measurements"],
    }
    builds = [first, repaired]

    def fake_plan(prompt, **kwargs):
        return {"document": {"schemaVersion": "2.0", "features": [], "outputId": "x"}}

    def fake_repair(prompt, document=None, diagnostics=None, **kwargs):
        return {"document": {"schemaVersion": "2.0", "features": [], "outputId": "x"}}

    outcome = concept_build("一个测试件", plan=fake_plan, repair=fake_repair, build=fake_build)
    assert outcome["status"] == "ok"
    assert outcome["regression"]["status"] == "changed"
    assert any(stage.get("stage") == "regression" for stage in outcome["trace"])
    assert any("体积" in warning for warning in outcome["result"].get("warnings") or [])
