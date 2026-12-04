import copy

import pytest


def test_parametric_contract_is_explicit_about_A_scope(client):
    response=client.get("/api/parametric/contract")
    assert response.status_code==200
    payload=response.json()
    assert len(payload["features"])==17 and payload["schemaVersion"]=="2.1"
    assert "legacy.external_thread" in payload["features"]
    # loft / sweep / offset are 2.0 generation operators, exposed here as legacy
    # pass-through nodes so the parametric contract stays a superset.
    assert "legacy.loft" in payload["features"]
    assert "legacy.sweep" in payload["features"]
    assert "legacy.offset" in payload["features"]
    assert payload["capabilities"]["sketchSolving"] is True
    assert payload["capabilities"]["topologyResolution"] is False


def test_validate_compile_and_migrate_api(client,plate_document):
    valid=client.post("/api/parametric/validate",json=plate_document)
    assert valid.status_code==200 and valid.json()["valid"] is True
    compiled=client.post("/api/parametric/compile",json=plate_document)
    assert compiled.status_code==200
    assert {n["sourceFeatureId"] for n in compiled.json()["nodes"]}=={f["id"] for f in plate_document["features"]}
    exported=client.post("/api/parametric/export-v2",json=plate_document)
    assert exported.status_code==200 and exported.json()["document"]["schemaVersion"]=="2.0"
    migrated=client.post("/api/parametric/migrate",json=exported.json()["document"])
    assert migrated.status_code==200 and migrated.json()["document"]["documentId"]==plate_document["documentId"]


def test_changes_api_is_stateless_and_never_executes_geometry(client,branch_document,monkeypatch):
    import backend.parametric.execution as execution
    monkeypatch.setattr(execution,"execute_graph",lambda *a,**k:pytest.fail("changes API entered kernel"))
    changed=copy.deepcopy(branch_document); changed["parameters"]["width"]=50
    response=client.post("/api/parametric/changes",json={"previous":branch_document,"document":changed})
    assert response.status_code==200
    payload=response.json(); cutter=next(f["id"] for f in branch_document["features"] if f["legacyNodeId"]=="cutter")
    assert payload["reusable"]==[cutter]


@pytest.mark.parametrize("input",[[], "sk-private", {"secret_key":"sk-private"}])
def test_parametric_request_rejection_does_not_echo_secrets(client,input):
    response=client.post("/api/parametric/validate",json=input)
    assert response.status_code==422 and "sk-private" not in response.text
    diagnostic=response.json()["diagnostics"][0]
    assert diagnostic["code"]=="DOCUMENT_INVALID" and "phase" in diagnostic


def test_unknown_type_rejected_before_kernel(client,plate_document,monkeypatch):
    import backend.generative_engine as engine
    monkeypatch.setattr(engine,"_operation",lambda *a:pytest.fail("invalid schema entered kernel"))
    plate_document["features"][0]["type"]="unknown"
    response=client.post("/api/parametric/compile",json=plate_document)
    assert response.status_code==422 and response.json()["diagnostics"][0]["code"]=="UNKNOWN_FEATURE"
