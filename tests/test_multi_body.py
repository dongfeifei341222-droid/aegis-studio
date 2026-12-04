"""Multi-body results: a concept model may be several solids, not one."""
from uuid import uuid4

import pytest

from backend.generative_engine import build_generated

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "multi-body-test",
        "parameters": {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


DISJOINT = [
    node("body", "box", {"width": 100, "depth": 200, "height": 40}),
    node("wheelL", "cylinder", {"diameter": 40, "height": 20, "axis": "Y", "position": [-30, 110, 20]}),
    node("wheelR", "cylinder", {"diameter": 40, "height": 20, "axis": "Y", "position": [30, 110, 20]}),
    node("all", "union", {}, ["body", "wheelL", "wheelR"]),
]


def test_disjoint_bodies_are_rejected_by_default_with_positions():
    result = build_generated(doc(DISJOINT))
    assert result["status"] == "error"
    diagnostic = result["diagnostics"][0]
    assert diagnostic["code"] == "FINAL_MULTI_SOLID"
    assert "当前 3 个实体" in diagnostic["message"]
    assert "独立实体尺寸/位置" in diagnostic["message"]
    assert result["parts"] == []


def test_multi_body_returns_each_solid_with_a_mesh_and_exports_a_compound():
    result = build_generated(doc(DISJOINT), exports=("mesh", "step"), multi_body=True)
    assert result["status"] == "ok", result["diagnostics"]
    assert result["stats"]["solidCount"] == 3
    assert len(result["parts"]) == 3
    assert all(part["mesh"]["faces"] for part in result["parts"])
    assert result["mesh"]["faces"], "the combined viewport mesh is still produced"
    assert "step" in result["files"]
    from backend.engine import EXPORT_DIR

    step = EXPORT_DIR / f"{result['id']}.step"
    try:
        text = step.read_text(errors="ignore")
        assert "MANIFOLD_SOLID_BREP" in text or "CLOSED_SHELL" in text
        assert step.stat().st_size > 1000
    finally:
        step.unlink(missing_ok=True)


def test_multi_body_leaves_single_solid_results_unchanged():
    single = doc([node("plate", "box", {"width": 50, "depth": 50, "height": 10})])
    result = build_generated(single, multi_body=True)
    assert result["status"] == "ok"
    assert result["stats"]["solidCount"] == 1
    assert result["parts"] == []
