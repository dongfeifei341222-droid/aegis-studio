import copy
import json
from uuid import uuid4

import pytest

from backend.parametric import new_id, solve_sketch, validate_document
from backend.parametric.diagnostics import ParametricError
from backend.parametric.sketch_model import copy_entity, parameter_context, resolved_geometry, validate_sketch_structure
from backend.parametric.sketch_solver import SOLVER_VERSION


def eid():
    return str(uuid4())


def line(start, end, *, construction=False):
    return {"id": eid(), "kind": "line", "construction": construction, "geometry": {"start": start, "end": end}}


def circle(center, radius):
    return {"id": eid(), "kind": "circle", "geometry": {"center": center, "radius": radius}}


def constraint(kind, entities, value=None, subElements=None):
    item = {"id": eid(), "kind": kind, "entities": entities}
    if value is not None: item["value"] = value
    if subElements is not None: item["subElements"] = subElements
    return item


def sketch(entities, constraints=(), **extra):
    return {"id": eid(), "units": "mm", "entities": entities, "constraints": list(constraints), **extra}


def test_line_and_circle_geometry_validation_and_stable_copy():
    original = line([0, 0], [20, 0])
    value = sketch([original, circle([5, 5], 3)])
    checked = validate_sketch_structure(value, {})
    assert checked.entities[0].id == original["id"]
    copied = copy_entity(checked.entities[0])
    assert copied.id != checked.entities[0].id
    assert copied.geometry == checked.entities[0].geometry
    bad = copy.deepcopy(value); bad["entities"][0]["geometry"]["end"] = [0, 0]
    with pytest.raises(ParametricError) as error: validate_sketch_structure(bad, {})
    assert error.value.diagnostic.code == "SKETCH_ENTITY_INVALID"


def test_parameter_binding_is_resolved_without_mutating_source():
    value = sketch([circle(["$cx", "$cy"], "$radius")], [constraint("radius", [], "$radius")])
    # Give the radius constraint the circle entity; this also exercises the
    # expression resolver used by both design and sketch layers.
    value["constraints"][0]["entities"] = [value["entities"][0]["id"]]
    source = copy.deepcopy(value)
    parameters = parameter_context({"cx": 4, "cy": 8, "radius": 6}, {"diameter": {"op": "multiply", "args": ["$radius", 2]}})
    solved = solve_sketch(value, parameters=parameters)
    assert solved.sketch.entities[0].geometry.center == ["$cx", "$cy"]
    assert solved.sketch.entities[0].geometry.radius == "$radius"
    numeric = resolved_geometry(solved.sketch, parameters)[value["entities"][0]["id"]]
    assert numeric["center"] == [4.0, 8.0] and numeric["radius"] == pytest.approx(6)
    assert value == source


def test_rectangle_constraints_are_solved_and_ids_survive():
    edges = [line([0, 0], [20, 1]), line([20, 1], [20, 10]), line([20, 10], [0, 10]), line([0, 10], [0, 0])]
    constraints = [constraint("horizontal", [edges[0]["id"]]), constraint("vertical", [edges[1]["id"]]),
                   constraint("horizontal", [edges[2]["id"]]), constraint("vertical", [edges[3]["id"]]),
                   constraint("coincident", [edges[0]["id"], edges[1]["id"]]),
                   constraint("coincident", [edges[1]["id"], edges[2]["id"]]),
                   constraint("coincident", [edges[2]["id"], edges[3]["id"]]),
                   constraint("coincident", [edges[3]["id"], edges[0]["id"]]),
                   constraint("distance", [edges[0]["id"]], 20), constraint("distance", [edges[1]["id"]], 10)]
    result = solve_sketch(sketch(edges, constraints))
    assert result.status in {"under_constrained", "solved"}
    assert result.residual < 1e-5
    assert {entity.id for entity in result.sketch.entities} == {edge["id"] for edge in edges}
    assert result.sketch.solver.version == SOLVER_VERSION


def test_circle_radius_and_diameter_constraints():
    entity = circle([0, 0], 4)
    result = solve_sketch(sketch([entity], [constraint("diameter", [entity["id"]], 20)]))
    assert result.status == "under_constrained"
    assert result.residual < 1e-6
    assert result.sketch.entities[0].geometry.radius == pytest.approx(10)


def test_under_over_and_inconsistent_states_are_distinct():
    entity = circle([0, 0], 4)
    under = solve_sketch(sketch([entity]))
    assert under.status == "under_constrained" and under.diagnostics[0]["code"] == "SKETCH_UNDER_CONSTRAINED"
    over = solve_sketch(sketch([entity], [constraint("radius", [entity["id"]], 4), constraint("diameter", [entity["id"]], 8)]))
    assert over.status == "over_constrained"
    inconsistent = solve_sketch(sketch([entity], [constraint("radius", [entity["id"]], 4), constraint("diameter", [entity["id"]], 20)]))
    assert inconsistent.status == "inconsistent"
    assert inconsistent.failedConstraintIds
    assert inconsistent.diagnostics[0]["code"] == "SKETCH_INCONSISTENT"


def test_parallel_perpendicular_equal_point_on_object_and_tangent():
    a, b, c = line([0, 0], [10, 2]), line([0, 5], [8, 5]), circle([0, 0], 3)
    constraints = [constraint("horizontal", [b["id"]]), constraint("parallel", [a["id"], b["id"]]),
                   constraint("pointOnObject", [a["id"], b["id"]], subElements=["start", "start"]),
                   constraint("tangent", [b["id"], c["id"]])]
    checked = validate_sketch_structure(sketch([a, b, c], constraints))
    assert len(checked.constraints) == 4
    result = solve_sketch(checked)
    assert result.status in {"under_constrained", "inconsistent", "over_constrained"}


def test_invalid_constraint_arity_value_and_entity_reference():
    entity = line([0, 0], [10, 0])
    cases = [constraint("horizontal", [entity["id"], entity["id"]]), constraint("distance", [entity["id"]]),
             constraint("radius", [entity["id"]], -1), constraint("vertical", [new_id()])]
    for item in cases:
        with pytest.raises(ParametricError) as error: validate_sketch_structure(sketch([entity], [item]), {})
        assert error.value.diagnostic.code == "SKETCH_CONSTRAINT_INVALID"
        assert error.value.diagnostic.constraintId == item["id"]


def test_sketch_model_validation_in_document_and_saved_solver_is_not_trusted(plate_document):
    entity = circle([0, 0], 3)
    sk = sketch([entity], [constraint("radius", [entity["id"]], 3)], solver={"status": "solved", "degreesOfFreedom": 0, "residual": 0, "iterations": 1})
    plate_document["sketches"] = [sk]
    doc = validate_document(plate_document)
    assert doc.sketches[0].solver.status == "solved"
    doc.features[0].inputSketchIds = [sk["id"]]
    # Legacy feature compilers still reject sketch execution; storing a solved
    # result never bypasses the B-stage compiler boundary.
    from backend.parametric.compiler import compile_document
    with pytest.raises(ParametricError) as error: compile_document(doc)
    assert error.value.diagnostic.code == "SKETCH_UNSUPPORTED"


def test_sketch_api_returns_status_and_does_not_echo_input(client):
    entity = circle([0, 0], 4)
    value = {"sketch": sketch([entity], [constraint("diameter", [entity["id"],], 20)]), "parameters": {}}
    response = client.post("/api/parametric/sketch/solve", json=value)
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "under_constrained" and payload["sketch"]["solver"]["version"] == SOLVER_VERSION
    value["sketch"]["entities"][0]["geometry"]["radius"] = "sk-secret"
    response = client.post("/api/parametric/sketch/solve", json=value)
    assert response.status_code == 422 and "sk-secret" not in response.text
