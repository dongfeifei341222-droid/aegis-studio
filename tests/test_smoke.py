"""Public legacy endpoints stay usable during the document/engine refactor."""

import math

import pytest


@pytest.mark.smoke
def test_health_reports_authoritative_kernel(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["cadquery"] is True
    assert payload["engine"] == "cadquery-occt"


@pytest.mark.smoke
@pytest.mark.parametrize("template", ["bracket", "flange", "gearbox"])
def test_legacy_plan_contract(client, template):
    response = client.post("/api/plan", json={"template": template, "model": {}})
    assert response.status_code == 200
    payload = response.json()
    assert payload["template"] == template
    assert payload["actions"]
    assert all("op" in feature and "params" in feature for feature in payload["actions"])


@pytest.mark.contract
def test_unknown_export_is_404(client):
    assert client.get("/api/export/nonexistent?format=step").status_code == 404


@pytest.mark.contract
def test_export_format_is_whitelisted(client):
    assert client.get("/api/export/nonexistent?format=exe").status_code == 422


@pytest.mark.contract
@pytest.mark.parametrize("build_id", ["..%5C..%5CWindows%5Cwin.ini", "..%2Fsecret", "C:%5CWindows%5Cwin.ini", "%2Fetc%2Fpasswd"])
def test_export_path_traversal_is_rejected(client, build_id):
    response = client.get(f"/api/export/{build_id}?format=step")
    assert response.status_code in (404, 422)


@pytest.mark.contract
@pytest.mark.parametrize("payload_input", [
    {"template": "bracket", "model": {"width": -1}},
    {"template": "bracket", "model": {"height": 0}},
    {"template": "bracket", "model": {"width": "NaN"}},
    {"template": "bracket", "model": {"depth": "Infinity"}},
    {"template": "bracket", "actions": [{"op": "execute_python", "params": {"code": "print(1)"}}]},
])
def test_illegal_legacy_inputs_are_rejected_before_kernel(client, payload_input):
    response = client.post("/api/build", json=payload_input)
    assert response.status_code == 422, response.text


@pytest.mark.contract
def test_mesh_only_export_writes_no_files(client, monkeypatch, tmp_path):
    from backend import engine

    monkeypatch.setattr(engine, "EXPORT_DIR", tmp_path)
    response = client.post("/api/build", json={"template": "bracket", "model": {"radius": 0}, "export": ["mesh"]})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["files"] == {}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.contract
def test_missing_kernel_never_exports_fake_geometry(client, monkeypatch, tmp_path):
    from backend import engine
    from backend.kernel import cadquery_occt

    monkeypatch.setattr(cadquery_occt, "cq", None)
    monkeypatch.setattr(engine, "EXPORT_DIR", tmp_path)
    response = client.post("/api/build", json={"template": "bracket", "export": ["mesh", "step", "stl"]})
    assert response.status_code in (200, 503), response.text
    payload = response.json()
    assert payload["status"] == "error"
    assert payload["files"] == {}
    assert any(diagnostic["code"] == "KERNEL_UNAVAILABLE" for diagnostic in payload["diagnostics"])
    assert list(tmp_path.iterdir()) == []




@pytest.mark.golden
def test_authoritative_build_contract(client, golden_case):
    response = client.post("/api/build", json=golden_case["request"])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "ok", payload.get("diagnostics", payload.get("warnings"))
    assert payload["engine"] == "cadquery-occt"
    stats = payload["stats"]
    for name in ("valid", "solidCount", "volumeMm3", "bboxMm", "viewportBBoxMm", "buildMs"):
        assert name in stats, f"missing authoritative stats field: {name}"
    assert stats["valid"] is True
    assert stats["solidCount"] == golden_case["expected"]["solidCount"]
    assert math.isfinite(stats["volumeMm3"]) and stats["volumeMm3"] > 0
    if "volumeMm3" in golden_case["expected"]:
        assert abs(stats["volumeMm3"] - golden_case["expected"]["volumeMm3"]) <= golden_case["expected"]["volumeAbsoluteToleranceMm3"]
    assert stats["buildMs"] >= 0
    assert "document" in payload and payload["document"]
    assert "diagnostics" in payload and isinstance(payload["diagnostics"], list)
    assert {"step", "stl"}.issubset(payload["files"])
    vertices, faces = payload["mesh"]["vertices"], payload["mesh"]["faces"]
    assert vertices and faces
    assert all(len(vertex) == 3 and all(math.isfinite(v) for v in vertex) for vertex in vertices)
    assert all(len(face) == 3 and all(0 <= i < len(vertices) for i in face) for face in faces)

