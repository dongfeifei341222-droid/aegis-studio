"""Safety properties at the document/API boundary."""

import copy

import pytest


@pytest.mark.contract
def test_document_rejects_stale_feature_parameters(client):
    planned = client.post("/api/plan", json={"template": "bracket", "model": {"radius": 0}})
    assert planned.status_code == 200, planned.text
    document = copy.deepcopy(planned.json()["document"])
    document["model"]["width"] += 20
    # The sketch/extrude features still describe the previous model.
    response = client.post("/api/build", json={"document": document, "export": ["mesh"]})
    assert response.status_code == 422, response.text


@pytest.mark.contract
def test_document_rejects_unsupported_units(client):
    planned = client.post("/api/plan", json={"template": "bracket", "model": {"radius": 0}})
    assert planned.status_code == 200, planned.text
    document = copy.deepcopy(planned.json()["document"])
    document["units"] = "furlong"
    response = client.post("/api/build", json={"document": document})
    assert response.status_code == 422, response.text
