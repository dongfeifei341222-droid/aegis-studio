"""Assembly placement and interference checks over existing generic documents."""
import math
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
        "name": "assembly-test",
        "parameters": {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


def block(width, depth, height):
    return doc([node("base", "box", {"width": width, "depth": depth, "height": height})])


def test_two_bodies_are_placed_without_touching():
    result = build_assembly(
        [
            {"id": "left", "document": block(20, 20, 10)},
            {
                "id": "right",
                "document": block(20, 20, 10),
                "placement": {"translation": [40, 0, 0]},
            },
        ]
    )
    assert result["status"] == "ok", result["diagnostics"]
    assert [body["id"] for body in result["bodies"]] == ["left", "right"]
    assert result["interferences"] == []
    assert result["assemblyBBoxMm"]["size"] == [60.0, 20.0, 10.0]
    assert result["volumeMm3"] == pytest.approx(2 * 20 * 20 * 10, rel=1e-9)


def test_overlapping_bodies_report_the_exact_common_volume():
    result = build_assembly(
        [
            {"id": "a", "document": block(20, 20, 10)},
            {"id": "b", "document": block(20, 20, 10), "placement": {"translation": [10, 0, 0]}},
        ]
    )
    assert result["status"] == "ok"
    assert len(result["interferences"]) == 1
    collision = result["interferences"][0]
    assert {collision["a"], collision["b"]} == {"a", "b"}
    assert collision["volumeMm3"] == pytest.approx(10 * 20 * 10, rel=1e-6)


def test_touching_faces_are_not_reported_as_interference():
    result = build_assembly(
        [
            {"id": "a", "document": block(20, 20, 10)},
            {"id": "b", "document": block(20, 20, 10), "placement": {"translation": [20, 0, 0]}},
        ]
    )
    assert result["status"] == "ok"
    assert result["interferences"] == []


def test_rotation_is_applied_before_translation():
    result = build_assembly(
        [
            {
                "id": "tilted",
                "document": block(40, 10, 10),
                "placement": {"rotation": [0, 0, 90], "translation": [100, 50, 0]},
            }
        ]
    )
    assert result["status"] == "ok"
    bounds = result["bodies"][0]["stats"]["cadBoundsMm"]
    assert bounds["max"][0] - bounds["min"][0] == pytest.approx(10, abs=1e-6)
    assert bounds["max"][1] - bounds["min"][1] == pytest.approx(40, abs=1e-6)
    assert bounds["min"] == pytest.approx([95, 30, 0], abs=1e-6)


def test_duplicate_body_ids_are_rejected():
    with pytest.raises(ValueError):
        build_assembly([{"id": "same", "document": block(10, 10, 10)}, {"id": "same", "document": block(10, 10, 10)}])


def test_invalid_body_document_fails_without_partial_success():
    result = build_assembly(
        [
            {"id": "ok", "document": block(10, 10, 10)},
            {"id": "bad", "document": {"schemaVersion": "9.9", "features": [], "outputId": "x"}},
        ]
    )
    assert result["status"] == "error"
    assert result["bodies"] == []
    assert result["diagnostics"]


def test_assembly_step_export_contains_one_compound():
    import cadquery as cq

    from backend.engine import EXPORT_DIR

    result = build_assembly(
        [
            {"id": "a", "document": block(20, 20, 10)},
            {"id": "b", "document": block(20, 20, 10), "placement": {"translation": [40, 0, 0]}},
        ],
        exports=("step",),
    )
    assert result["status"] == "ok", result["diagnostics"]
    assert result["files"]["step"].endswith("?format=step")
    path = EXPORT_DIR / f"{result['id']}.step"
    try:
        assert path.stat().st_size > 0
        imported = cq.importers.importStep(str(path)).val()
        assert len(imported.Solids()) == 2
        assert imported.Volume() == pytest.approx(2 * 20 * 20 * 10, rel=1e-6)
    finally:
        path.unlink(missing_ok=True)


def test_reported_volume_matches_sum_of_bodies():
    result = build_assembly([{"id": "solo", "document": block(12, 8, 5)}])
    assert result["status"] == "ok"
    assert math.isclose(result["volumeMm3"], 12 * 8 * 5, rel_tol=1e-9)
    assert result["bodies"][0]["mesh"]["faces"]
