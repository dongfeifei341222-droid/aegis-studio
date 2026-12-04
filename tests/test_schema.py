"""Meaningful input-boundary and saved-document regression checks."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.dsl import BuildRequest, BuildResponse, PlanResponse
from backend.schema import (
    CadDocument, Diagnostic, Feature, MODEL_DEFAULTS, canonical_json,
    design_hash, load_document, make_document, save_document, validate_model,
)


def box_document(**model):
    values = {"width": 40, "depth": 30, "height": 20, **model}
    return make_document("box", values, [{"op": "create_box", "params": values}])


def test_canonical_document_round_trip_and_stable_hash(tmp_path):
    document = box_document()
    duplicate = box_document()
    assert canonical_json(document) == canonical_json(duplicate)
    assert design_hash(document) == design_hash(duplicate)
    assert document.features[0].id == duplicate.features[0].id
    saved = tmp_path / "design.aegis.json"
    save_document(document, saved)
    reloaded = load_document(saved.read_text(encoding="utf-8"))
    assert canonical_json(reloaded) == canonical_json(document)


def test_parameter_edit_preserves_feature_ids_and_document_id_when_supplied():
    old = box_document()
    changed = make_document("box", {"width": 60, "depth": 30, "height": 20},
                            [{"op": "create_box", "params": {"width": 60, "depth": 30, "height": 20}}],
                            document_id=old.documentId)
    assert changed.documentId == old.documentId
    assert changed.features[0].id == old.features[0].id
    assert design_hash(changed) != design_hash(old)


@pytest.mark.parametrize("value", [-1, 0, 2001, float("nan"), float("inf"), True])
def test_bad_dimension_rejected(value):
    with pytest.raises(ValueError):
        box_document(width=value)


def test_unknown_document_and_model_fields_rejected():
    payload = box_document().model_dump(mode="json")
    payload["runPython"] = "import os"
    with pytest.raises(ValidationError):
        load_document(payload)
    payload.pop("runPython")
    payload["model"]["unknown"] = 1
    with pytest.raises(ValidationError):
        load_document(payload)


def test_missing_or_future_schema_rejected():
    payload = box_document().model_dump(mode="json")
    payload.pop("schemaVersion")
    with pytest.raises(ValidationError):
        load_document(payload)
    payload["schemaVersion"] = "2.0"
    with pytest.raises(ValidationError):
        load_document(payload)


def test_illegal_operation_and_operation_parameters_rejected():
    with pytest.raises(ValidationError):
        make_document("box", {}, [{"op": "exec", "params": {"code": "pass"}}])
    with pytest.raises(ValidationError):
        Feature(id=uuid4(), op="fillet", parameters={"radius": 2, "python": "pass"})
    with pytest.raises(ValidationError):
        Feature(id=uuid4(), op="fillet", parameters={"radius": float("nan")})
    with pytest.raises(ValidationError):
        Feature(id=uuid4(), op="create_sketch", parameters={"profile": ["rectangle"]})


def test_dependencies_reject_unknown_duplicate_and_cyclic_ids():
    payload = box_document().model_dump(mode="json")
    payload["features"][0]["parentIds"] = [str(uuid4())]
    with pytest.raises(ValidationError, match="unknown parent"):
        load_document(payload)
    payload["features"][0]["parentIds"] = [payload["features"][0]["id"]]
    with pytest.raises(ValidationError, match="cyclic"):
        load_document(payload)
    payload["features"][0]["parentIds"] = []
    payload["features"].append(deepcopy(payload["features"][0]))
    with pytest.raises(ValidationError, match="duplicate"):
        load_document(payload)


def test_feature_chain_references_the_previous_operation():
    document = make_document("bracket", {}, [
        {"op": "create_sketch", "params": {"profile": "rectangle", "width": 120, "depth": 80}},
        {"op": "extrude", "params": {"distance": 8}},
        {"op": "hole_wizard", "params": {"diameter": 10, "count": 4, "depth": "through", "spacingX": 80, "spacingY": 40}},
    ])
    assert document.features[0].parentIds == []
    assert document.features[1].parentIds == [document.features[0].id]
    assert document.features[2].parentIds == [document.features[1].id]


def test_model_filters_frontend_mixed_parameters_but_persisted_document_is_strict():
    mixed = {"width": 120, "flangeDiameter": 45, "gearTeeth": 18, "selected": "body-1"}
    document = make_document("bracket", mixed, [{"op": "extrude", "params": {"distance": 8}}])
    assert "flangeDiameter" not in document.model
    assert "gearTeeth" not in document.model
    assert document.model["width"] == 120
    assert BuildRequest(model=mixed, actions=[{"op": "extrude", "params": {"distance": 8}}]).model == mixed


@pytest.mark.parametrize("template,params", [
    ("bracket", {"holeCount": 3}),
    ("bracket", {"holeCount": 4, "spacingX": 119}),
    ("bracket", {"wallThickness": 120}),
    ("flange", {"flangeDiameter": 45}),
    ("flange", {"pitchDiameter": 31}),
    ("flange", {"keyLength": 180}),
    ("flange", {"holeCount": 17}),
    ("gearbox", {"wallThicknessBox": 60}),
    ("gearbox", {"radius": 80}),
])
def test_cross_field_constraints(template, params):
    with pytest.raises(ValueError):
        validate_model(template, params)


def test_radius_zero_and_holes_disabled_are_valid():
    assert validate_model("bracket", {"radius": 0, "holeCount": 0})["radius"] == 0
    assert validate_model("gearbox", {"radius": 0})["radius"] == 0
    assert validate_model("flange", {"holeCount": 0})["holeCount"] == 0


def test_defaults_are_finite_and_valid_for_all_templates():
    for template, model in MODEL_DEFAULTS.items():
        assert validate_model(template, model) == model


def test_json_nonstandard_nan_and_nonfinite_nested_request_rejected():
    with pytest.raises(ValueError, match="non-finite"):
        load_document('{"model":{"width":NaN}}')
    with pytest.raises(ValidationError):
        BuildRequest(model={"arbitrary": {"number": float("inf")}})
    with pytest.raises(ValidationError):
        BuildRequest(actions=[{"op": "fillet", "params": {"radius": float("nan")}}])


def test_new_contract_fields_have_backward_compatible_defaults():
    request = BuildRequest(prompt="L型支架", template="bracket", model={}, actions=[], plan=None, export=["mesh"])
    assert request.document is None
    response = PlanResponse(template="bracket", actions=[])
    assert response.document is None and response.model is None and response.diagnostics == []
    result = BuildResponse(id="id", template="box", engine="cadquery-occt", status="ok", mesh={"vertices": [], "faces": []})
    assert result.document is None and result.diagnostics == []


def test_diagnostic_operation_field_and_uuid_are_explicit():
    diagnostic = Diagnostic(code="FEATURE_FAILED", severity="error", featureId=uuid4(), operation="fillet", message="Failed", suggestion="Reduce R")
    assert diagnostic.model_dump(mode="json")["operation"] == "fillet"
    with pytest.raises(ValidationError):
        Diagnostic(code="FEATURE_FAILED", op="fillet", message="Failed")


def test_canonical_json_revalidates_mutated_documents():
    document = box_document()
    document.model["width"] = float("nan")
    with pytest.raises(ValidationError):
        canonical_json(document)


def test_unknown_request_fields_rejected():
    with pytest.raises(ValidationError):
        BuildRequest(runPython="import os")
