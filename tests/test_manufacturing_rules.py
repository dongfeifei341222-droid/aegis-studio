"""Gearbox manufacturing threshold rejects thin walls before OCCT runs."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from backend import engine
from backend.schema import ModelParameterError, load_document, make_document, validate_model


@pytest.mark.parametrize("wall", [0.1, 1, 1.999])
def test_gearbox_wall_below_two_has_value_unit_and_threshold(wall):
    with pytest.raises(ValueError) as failure:
        validate_model("gearbox", {"wallThicknessBox": wall})
    message = str(failure.value)
    assert f"{wall:g} mm" in message
    assert "2 mm" in message
    assert "至少" in message
    assert isinstance(failure.value, ModelParameterError)
    assert failure.value.field == "wallThicknessBox"
    assert failure.value.code == "PARAM_OUT_OF_RANGE"


@pytest.mark.parametrize("wall", [2, 2.001])
def test_gearbox_two_mm_boundary_is_valid(wall):
    model = validate_model("gearbox", {"wallThicknessBox": wall})
    assert model["wallThicknessBox"] == wall
    template, model, actions, _ = engine.make_plan("", "gearbox", model)
    assert make_document(template, model, actions).model["wallThicknessBox"] == wall


def test_small_bracket_and_flange_thickness_do_not_inherit_gearbox_rule():
    assert validate_model("bracket", {"height": 1.5, "wallThickness": 1.5})["wallThickness"] == 1.5
    assert validate_model("flange", {"flangeThickness": 1.5})["flangeThickness"] == 1.5


def test_upper_cavity_constraint_is_still_enforced():
    with pytest.raises(ValueError, match="positive inner cavity"):
        validate_model("gearbox", {"wallThicknessBox": 60})


def test_saved_document_rejects_thin_wall():
    template, model, actions, _ = engine.make_plan("", "gearbox", {})
    document = make_document(template, model, actions).model_dump(mode="json")
    document["model"]["wallThicknessBox"] = 1.999
    shell = next(feature for feature in document["features"] if feature["op"] == "shell")
    shell["parameters"]["thickness"] = 1.999
    with pytest.raises(ValidationError, match="2 mm"):
        load_document(document)


def test_pydantic_error_context_retains_typed_parameter_error():
    template, model, actions, _ = engine.make_plan("", "gearbox", {})
    document = make_document(template, model, actions).model_dump(mode="json")
    document["model"]["wallThicknessBox"] = 1.999
    with pytest.raises(ValidationError) as failure:
        load_document(document)
    parameter_error = failure.value.errors()[0]["ctx"]["error"]
    assert isinstance(parameter_error, ModelParameterError)
    assert parameter_error.field == "wallThicknessBox"


@pytest.mark.parametrize("path", ["/api/plan", "/api/build", "/api/document/validate"])
def test_three_api_paths_block_thin_wall_before_kernel(client, monkeypatch, path):
    template, model, actions, _ = engine.make_plan("", "gearbox", {})
    document = make_document(template, model, actions).model_dump(mode="json")

    def forbidden_kernel(*_args, **_kwargs):
        pytest.fail("Thin manufacturing wall reached OCCT")

    monkeypatch.setattr(engine.adapter, "build", forbidden_kernel)
    if path == "/api/document/validate":
        payload = deepcopy(document)
        payload["model"]["wallThicknessBox"] = 1.999
        next(f for f in payload["features"] if f["op"] == "shell")["parameters"]["thickness"] = 1.999
    else:
        payload = {"template": "gearbox", "model": {"wallThicknessBox": 1.999}}
    response = client.post(path, json=payload)
    assert response.status_code == 422, response.text
    diagnostics = response.json()["diagnostics"]
    assert any("1.999 mm" in item["message"] and "2 mm" in item["message"] for item in diagnostics)


def test_document_build_path_blocks_thin_wall_before_kernel(client, monkeypatch):
    template, model, actions, _ = engine.make_plan("", "gearbox", {})
    document = make_document(template, model, actions).model_dump(mode="json")
    document["model"]["wallThicknessBox"] = 1.999
    next(f for f in document["features"] if f["op"] == "shell")["parameters"]["thickness"] = 1.999
    monkeypatch.setattr(engine.adapter, "build", lambda *_a, **_k: pytest.fail("Thin document reached OCCT"))
    response = client.post("/api/build", json={"document": document})
    assert response.status_code == 422, response.text
    assert any("2 mm" in d["message"] for d in response.json()["diagnostics"])
