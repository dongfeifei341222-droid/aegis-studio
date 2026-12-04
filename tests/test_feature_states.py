"""A failed stage keeps its completed prefix and identifies the real failure."""

import pytest

from backend import engine
from backend.schema import make_document


@pytest.mark.contract
@pytest.mark.parametrize("template", ["bracket", "flange", "gearbox"])
def test_success_states_follow_document_order(template):
    template, model, actions, _ = engine.make_plan("", template)
    document = make_document(template, model, actions)
    result = engine.build(template, model, exports=["mesh"], document=document)
    assert result["status"] == "ok", result["diagnostics"]
    assert [s["id"] for s in result["featureStates"]] == [str(f.id) for f in document.features]
    assert all(s["state"] == "succeeded" for s in result["featureStates"])


@pytest.mark.contract
def test_failed_fillet_retains_previous_stages_and_recovers():
    template, model, actions, _ = engine.make_plan("", "gearbox", {"wallThicknessBox": 15, "radius": 3})
    document = make_document(template, model, actions)
    result = engine.build(template, model, exports=["mesh", "step", "stl"], document=document)
    assert result["status"] == "error"
    assert not result["files"] and not result["mesh"]["vertices"]
    states = result["featureStates"]
    assert [s["id"] for s in states] == [str(f.id) for f in document.features]
    assert [s["state"] for s in states] == ["succeeded"] * 4 + ["failed"]
    diagnostic = next(d for d in result["diagnostics"] if d["severity"] == "error")
    assert diagnostic["featureId"] == states[-1]["id"]
    assert diagnostic["operation"] == "fillet"
    # A failed OCCT operation must not poison the next build or its states.
    recovered = engine.build("box", {"width": 20, "depth": 30, "height": 40}, exports=["mesh"])
    assert recovered["status"] == "ok"
    assert recovered["featureStates"][0]["state"] == "succeeded"


@pytest.mark.contract
def test_unavailable_kernel_keeps_all_features_pending(monkeypatch):
    from backend.kernel.base import KernelError

    def unavailable(*_args, **_kwargs):
        raise KernelError("KERNEL_UNAVAILABLE", "内核不可用", operation="build")

    monkeypatch.setattr(engine.adapter, "build", unavailable)
    template, model, actions, _ = engine.make_plan("", "bracket")
    document = make_document(template, model, actions)
    result = engine.build(template, model, exports=["mesh"], document=document)
    assert result["status"] == "error"
    assert [s["state"] for s in result["featureStates"]] == ["pending"] * len(document.features)
    assert not result["files"] and not result["mesh"]["vertices"]

