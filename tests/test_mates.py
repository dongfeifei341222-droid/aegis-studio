"""Assembly mates: placement derivation and measured verification."""
from uuid import uuid4

import pytest

from backend.assembly import build_assembly

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "mate-test",
        "parameters": {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


def plate(width, depth, height):
    return doc([node("plate", "box", {"width": width, "depth": depth, "height": height})])


def build(*, mates=None, clearance=None, bodies=None):
    return build_assembly(
        bodies or [
            {"id": "base", "document": plate(100, 80, 10)},
            {"id": "block", "document": plate(40, 30, 20)},
        ],
        mates=mates or [],
        clearance_mm=clearance,
    )


def test_coincident_stacks_b_and_centres_it_on_the_other_axes():
    result = build(mates=[{"kind": "coincident", "a": "base", "b": "block", "axis": "z"}])
    assert result["status"] == "ok", result["diagnostics"]
    block = next(body for body in result["bodies"] if body["id"] == "block")
    bounds = block["stats"]["cadBoundsMm"]
    assert bounds["min"][2] == pytest.approx(10.0, abs=0.01)
    assert (bounds["min"][0] + bounds["max"][0]) / 2 == pytest.approx(0.0, abs=0.01)
    assert (bounds["min"][1] + bounds["max"][1]) / 2 == pytest.approx(0.0, abs=0.01)
    assert block["placementDerived"] is True
    mate = result["mates"][0]
    assert mate["status"] == "pass"
    assert mate["measured"] == pytest.approx(0.0, abs=0.01)


def test_distance_leaves_an_explicit_gap():
    result = build(mates=[{"kind": "distance", "a": "base", "b": "block", "axis": "z", "value": 12.5}])
    mate = result["mates"][0]
    assert mate["status"] == "pass"
    assert mate["measured"] == pytest.approx(12.5, abs=0.01)
    assert result["acceptance"]["matesOk"] is True


def test_concentric_aligns_both_perpendicular_axes():
    bodies = [
        {"id": "plate", "document": plate(100, 80, 10)},
        {"id": "boss", "document": plate(20, 20, 30), "placement": {"translation": [77, -55, 10]}},
    ]
    result = build_assembly(bodies, mates=[{"kind": "concentric", "a": "plate", "b": "boss"}])
    boss = next(body for body in result["bodies"] if body["id"] == "boss")
    bounds = boss["stats"]["cadBoundsMm"]
    assert (bounds["min"][0] + bounds["max"][0]) / 2 == pytest.approx(0.0, abs=0.01)
    assert (bounds["min"][1] + bounds["max"][1]) / 2 == pytest.approx(0.0, abs=0.01)
    assert result["mates"][0]["residualMm"] == pytest.approx(0.0, abs=0.01)


def test_declared_mate_that_geometry_contradicts_reports_fail():
    bodies = [
        {"id": "base", "document": plate(100, 80, 10)},
        {"id": "block", "document": plate(40, 30, 20)},
    ]
    result = build_assembly(
        bodies,
        mates=[{"kind": "distance", "a": "base", "b": "block", "axis": "z", "value": 0.0}],
    )
    mate = result["mates"][0]
    assert mate["status"] == "pass"  # derivation placed it exactly at 0 gap
    # Now ask for a gap the derivation cannot satisfy because b is pinned by a later mate.
    moved = build_assembly(
        bodies,
        mates=[
            {"kind": "coincident", "a": "base", "b": "block", "axis": "z"},
            {"kind": "distance", "a": "base", "b": "block", "axis": "z", "value": 5.0},
        ],
    )
    assert moved["mates"][0]["status"] == "fail"
    assert moved["acceptance"]["status"] == "fail"
    assert moved["acceptance"]["failedMates"] == [moved["mates"][0]["id"]]


def test_angle_mate_is_recorded_but_not_claimed_as_verified():
    result = build(mates=[{"kind": "angle", "a": "base", "b": "block", "axis": "z", "value": 30}])
    mate = result["mates"][0]
    assert mate["status"] == "unverified"
    assert "未从几何反解" in mate["detail"]


def test_clearance_threshold_reports_the_closest_pair():
    result = build(clearance=3.0)
    assert result["acceptance"]["clearanceMm"] == 3.0
    assert result["acceptance"]["minClearanceMm"] is not None
    assert result["acceptance"]["clearanceOk"] is False  # bodies overlap at the origin
    assert result["acceptance"]["status"] == "fail"


def test_mate_referring_to_a_missing_body_is_rejected():
    result = build(mates=[{"kind": "coincident", "a": "base", "b": "ghost"}])
    assert result["status"] == "error"
    assert result["bodies"] == []
    assert "不存在的零件" in result["diagnostics"][0]["message"]
