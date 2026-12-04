from backend.generative_engine import build_generated
from backend.model_editing import plan_selection_edit


def base_document():
    return {
        "schemaVersion": "2.0",
        "documentId": "00000000-0000-4000-8000-000000000001",
        "name": "selection edit",
        "units": "mm",
        "coordinateSystem": "RH_Z_UP",
        "tolerance": 0.01,
        "parameters": {},
        "parameterExpressions": {},
        "readOnlyParameters": [],
        "features": [{"id": "base", "op": "box", "label": "base", "inputs": [],
                       "params": {"width": 100, "depth": 60, "height": 20}, "suppressed": False}],
        "outputId": "base",
    }


def test_selection_edit_auto_chamfer_returns_real_preview():
    document = base_document()
    built = build_generated(document)
    edge = built["mesh"]["edges"][1]
    result = plan_selection_edit({"document": document, "selection": {"kind": "edge", "edgeKey": edge["key"]},
                                  "prompt": "帮我这里添加个倒角"})
    assert result["status"] == "ok"
    assert result["operation"] == "chamfer"
    assert result["preview"]["valid"] is True
    assert result["document"]["features"][-1]["params"]["edgeKey"] == edge["key"]


def test_selection_edit_explicit_fillet_size_is_preserved():
    document = base_document()
    edge = build_generated(document)["mesh"]["edges"][1]
    result = plan_selection_edit({"document": document, "selection": {"kind": "edge", "edgeKey": edge["key"]},
                                  "prompt": "这里做 R2 圆角"})
    assert result["operation"] == "fillet"
    assert result["preview"]["size"] == 2

