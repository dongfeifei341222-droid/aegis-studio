"""C-stage design feature tests: sketch -> real B-Rep extrusion."""
import copy

import pytest

from backend.parametric import new_id
from backend.parametric.compiler import compile_document
from backend.parametric.diagnostics import ParametricError
from backend.parametric.execution import build_document


def _line(start, end, *, construction=False):
    return {"id": new_id(), "kind": "line", "construction": construction,
            "geometry": {"start": start, "end": end}}


def _circle(center, radius):
    return {"id": new_id(), "kind": "circle", "geometry": {"center": center, "radius": radius}}


def _rectangle(width=40, depth=20):
    points = [[0, 0], [width, 0], [width, depth], [0, depth]]
    entities = [_line(points[i], points[(i + 1) % 4]) for i in range(4)]
    constraints = []
    for i, entity in enumerate(entities):
        constraints.append({"id": new_id(), "kind": "horizontal" if i % 2 == 0 else "vertical", "entities": [entity["id"]]})
        constraints.append({"id": new_id(), "kind": "coincident", "entities": [entity["id"], entities[(i + 1) % 4]["id"]], "subElements": ["end", "start"]})
    return entities, constraints


def _document(entities, constraints, *, length=10, parameters=None, length_value=None):
    sketch_id, feature_id, document_id = new_id(), new_id(), new_id()
    sketch = {"id": sketch_id, "name": "Base Sketch", "units": "mm",
              "support": {"kind": "plane", "plane": "XY", "offset": 0},
              "entities": entities, "constraints": constraints,
              "solver": {"status": "not_solved", "iterations": 0}}
    value = length if length_value is None else length_value
    return {"schemaVersion": "2.1", "documentId": document_id, "name": "Extrude",
            "units": "mm", "coordinateSystem": "RH_Z_UP", "tolerance": .01,
            "revision": 0, "parameters": parameters or {}, "parameterExpressions": {},
            "readOnlyParameters": [], "sketches": [sketch],
            "features": [{"id": feature_id, "type": "sketch.extrude", "name": "Pad",
                          "params": {"length": value}, "inputFeatureIds": [],
                          "inputSketchIds": [sketch_id], "inputReferenceIds": [],
                          "suppressed": False}], "references": [], "history": [],
            "retiredIds": [], "outputFeatureId": feature_id}


def test_rectangle_sketch_extrudes_to_one_real_solid():
    entities, constraints = _rectangle()
    result = build_document(_document(entities, constraints, length=12))
    assert result.stats["valid"] is True
    assert result.stats["solidCount"] == 1
    assert result.stats["volumeMm3"] == pytest.approx(40 * 20 * 12, rel=1e-7)
    assert result.featureStates[-1]["featureId"]


def test_extrude_length_parameter_rebuilds_geometry():
    entities, constraints = _rectangle()
    source = _document(entities, constraints, parameters={"height": 8}, length_value="$height")
    first = build_document(source)
    source["parameters"]["height"] = 18
    second = build_document(source)
    assert first.stats["volumeMm3"] == pytest.approx(40 * 20 * 8, rel=1e-7)
    assert second.stats["volumeMm3"] == pytest.approx(40 * 20 * 18, rel=1e-7)


def test_circle_in_sketch_becomes_a_through_hole():
    entities, constraints = _rectangle()
    hole = _circle([20, 10], 4)
    result = build_document(_document(entities + [hole], constraints, length=10))
    assert result.stats["solidCount"] == 1
    assert result.stats["volumeMm3"] == pytest.approx((40 * 20 - 3.141592653589793 * 16) * 10, rel=1e-5)


def test_open_profile_fails_before_kernel_and_arc_is_explicitly_unsupported():
    entities, constraints = _rectangle()
    removed = entities.pop()["id"]
    constraints = [item for item in constraints if removed not in item["entities"]]
    with pytest.raises(ParametricError) as error:
        build_document(_document(entities, constraints, length=10))
    assert error.value.diagnostic.code == "SKETCH_PROFILE_INVALID"
    entities, constraints = _rectangle()
    old_id = entities[0]["id"]
    entities[0] = {"id": old_id, "kind": "arc", "geometry": {"center": [20, 0], "radius": 20, "startAngle": 180, "endAngle": 270}}
    constraints = [item for item in constraints if item["kind"] != "horizontal" or old_id not in item["entities"]]
    with pytest.raises(ParametricError) as error:
        build_document(_document(entities, constraints, length=10))
    assert error.value.diagnostic.code == "SKETCH_PROFILE_UNSUPPORTED"


def test_compile_preserves_source_feature_id_for_lowered_nodes():
    entities, constraints = _rectangle()
    document = _document(entities, constraints, length=10)
    compiled = compile_document(document)
    source_id = document["features"][0]["id"]
    assert compiled.sourceFeatureIds
    assert set(compiled.sourceFeatureIds.values()) == {source_id}
    assert compiled.featureOutputIds[source_id] == compiled.document.outputId
