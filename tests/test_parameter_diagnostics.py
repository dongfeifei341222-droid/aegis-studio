"""Parameter failures identify a field and stable feature before touching OCCT."""

import pytest

from backend import engine


@pytest.mark.contract
@pytest.mark.parametrize("template,model,field,op", [
    ("gearbox", {"wallThicknessBox": 1.5}, "wallThicknessBox", "shell"),
    ("flange", {"keyLength": 170}, "keyLength", "keyway"),
    ("bracket", {"spacingX": 119}, "spacingX", "hole_wizard"),
    ("bracket", {"ribCount": 1.5}, "ribCount", "rib"),
])
@pytest.mark.parametrize("path", ["/api/plan", "/api/build"])
def test_parameter_failure_locates_canonical_feature(client, monkeypatch, template, model, field, op, path):
    planned = client.post("/api/plan", json={"template": template}).json()
    expected_id = next(f["id"] for f in planned["document"]["features"] if f["op"] == op)
    monkeypatch.setattr(engine.adapter, "build", lambda *_a, **_k: pytest.fail("invalid parameter reached OCCT"))
    response = client.post(path, json={"template": template, "model": model})
    assert response.status_code == 422
    diagnostic = response.json()["diagnostics"][0]
    assert diagnostic["code"] == "PARAM_OUT_OF_RANGE"
    assert diagnostic["field"] == "model." + field
    assert diagnostic["operation"] == op
    assert diagnostic["featureId"] == expected_id


@pytest.mark.contract
@pytest.mark.parametrize("bad_payload", [
    {"document": "invalid"}, {"plan": [1, 2]}, {"plan": {"template": ["gearbox"]}},
])
def test_bad_envelopes_remain_structured_validation_errors(client, bad_payload):
    response = client.post("/api/build", json=bad_payload)
    assert response.status_code == 422
    assert all(d["code"] == "DSL_INVALID" for d in response.json()["diagnostics"])
