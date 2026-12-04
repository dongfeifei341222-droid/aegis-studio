import copy
import time

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.model_provider import _session_settings


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value


def graph():
    return {"schemaVersion": "2.0", "documentId": "00000000-0000-4000-8000-000000000009", "name": "自定义台阶", "parameters": {"width": 80}, "features": [{"id": "base", "op": "box", "inputs": [], "params": {"width": "$width", "depth": 40, "height": 10}}, {"id": "boss", "op": "cylinder", "inputs": [], "params": {"diameter": 20, "height": 10, "position": [0, 0, 10]}}, {"id": "joined", "op": "union", "inputs": ["base", "boss"], "params": {}}], "outputId": "joined"}


def test_generic_graph_build_and_export(client):
    response = client.post("/api/build", json={"document": graph(), "export": ["mesh", "step", "stl"]})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "ok"
    assert result["document"]["schemaVersion"] == "2.0"
    assert result["stats"]["bboxMm"] == {"x": 80, "y": 40, "z": 20}
    assert len(result["featureStates"]) == 3
    assert client.get(result["files"]["step"]).status_code == 200


def test_generic_validation_and_reopen(client):
    response = client.post("/api/document/validate", json=graph())
    assert response.status_code == 200, response.text
    assert response.json()["valid"]
    assert client.post("/api/build", json={"document": response.json()["document"]}).json()["status"] == "ok"


def test_unsupported_generic_operation_is_rejected(client):
    value = graph()
    value["features"][1]["op"] = "python_exec"
    response = client.post("/api/build", json={"document": value})
    assert response.status_code == 422
    assert response.json()["diagnostics"]


def test_generic_document_does_not_ignore_legacy_fields(client):
    response = client.post("/api/build", json={"document": graph(), "template": "box"})
    assert response.status_code == 422


def test_local_generation_has_no_template(client):
    response = client.post("/api/generate/plan", json={"prompt": "三段阶梯轴：Ø40×25、Ø24×80、Ø18×20，同轴", "provider": "local"})
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["document"]["schemaVersion"] == "2.0"
    assert "template" not in plan["document"]
    assert not plan["needsClarification"]
    assert client.post("/api/build", json={"document": plan["document"]}).json()["status"] == "ok"


def test_missing_dimensions_never_fake_success(client):
    response = client.post("/api/generate/plan", json={"prompt": "做一个复杂机械零件", "provider": "local"})
    assert response.status_code == 200
    assert response.json()["needsClarification"]
    assert response.json()["document"] is None


def test_connection_key_kept_out_of_output_and_origin_restricted(client):
    try:
        response = client.post("/api/generation/config", json={"provider": "deepseek", "apiKey": "test-key-only", "model": "deepseek-flash"}, headers={"Origin": "http://127.0.0.1:4173"})
        assert response.status_code == 200
        assert response.json()["providers"]["deepseek"]["available"]
        assert "test-key-only" not in response.text
        assert "test-key-only" not in client.get("/api/generation/config").text
        assert client.post("/api/generation/config", json={"provider": "deepseek", "apiKey": "another-test-key", "model": "deepseek-flash"}, headers={"Origin": "https://evil.example"}).status_code == 403
    finally:
        _session_settings.clear()


def test_unavailable_deepseek_is_explicit(client, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    response = client.post("/api/generate/plan", json={"prompt": "100 mm机器壳", "provider": "deepseek"})
    assert response.status_code == 503
    assert response.json()["diagnostics"][0]["code"] == "MODEL_UNAVAILABLE"


def test_jobs_http_contract_real_process(client, monkeypatch, tmp_path):
    from backend.jobs import JobManager, TERMINAL
    manager = JobManager(runtime_dir=tmp_path / "jobs", exports_dir=tmp_path / "exports")
    monkeypatch.setattr("backend.main.get_job_manager", lambda: manager)
    try:
        submitted = client.post("/api/jobs", json={"document": graph(), "export": ["mesh", "step", "stl"]})
        assert submitted.status_code == 200, submitted.text
        identifier = submitted.json()["id"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            response = client.get("/api/jobs/" + identifier)
            assert response.status_code == 200
            record = response.json()
            if record["state"] in TERMINAL:
                break
            time.sleep(.05)
        assert record["state"] == "succeeded", record
        assert record["result"]["status"] == "ok"
        assert record["result"]["stats"]["bboxMm"] == {"x": 80, "y": 40, "z": 20}
        assert len(list((tmp_path / "exports").glob("*.step"))) == 1
        assert client.post("/api/jobs/" + identifier + "/cancel").json()["state"] == "succeeded"
        assert client.get("/api/jobs/" + "a" * 32).status_code == 404
        assert client.post("/api/jobs", json={"document": graph(), "export": ["exe"]}).status_code == 422
        assert client.post("/api/jobs", json={"document": graph(), "timeoutSeconds": .1}).status_code == 422
    finally:
        manager.shutdown()


def test_cross_site_build_and_actual_chunked_body_limit(client):
    assert client.post("/api/jobs", json={"document": graph()}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/generate/plan", json={"prompt": "width100"}, headers={"Content-Length": str(13 * 1024**2)}).status_code == 413
    # No Content-Length: enforce the bytes actually received, not the header alone.
    response = client.post("/api/generate/plan", content=(b"x" * (1024**2) for _ in range(13)))
    assert response.status_code == 413
    assert response.json()["diagnostics"][0]["code"] == "INPUT_TOO_LARGE"
