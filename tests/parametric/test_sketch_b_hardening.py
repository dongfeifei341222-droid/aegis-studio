"""Hardening cases for the B-stage sketch contract.

These tests exercise the boundaries that a low residual alone cannot prove:
selector arity, profile diagnostics, parameter re-solve, and geometric
meaning of the less common constraint kinds.
"""
import math

import pytest

from backend.parametric import new_id, solve_sketch
from backend.parametric.diagnostics import ParametricError
from backend.parametric.sketch_model import validate_sketch_structure, resolved_geometry
from tests.parametric.test_sketch_b_stage import circle, constraint, line, sketch


def point(x, y):
    return {"id": new_id(), "kind": "point", "geometry": {"point": [x, y]}}


def test_selector_count_must_match_entity_count_and_type():
    a, b = line([0, 0], [10, 0]), line([0, 5], [10, 5])
    bad_count = constraint("coincident", [a["id"], b["id"]], subElements=["end"])
    with pytest.raises(ParametricError) as error:
        validate_sketch_structure(sketch([a, b], [bad_count]))
    assert error.value.diagnostic.code == "SKETCH_CONSTRAINT_INVALID"
    bad_type = constraint("pointOnObject", [a["id"], b["id"]], subElements=["center", "start"])
    with pytest.raises(ParametricError) as error:
        validate_sketch_structure(sketch([a, b], [bad_type]))
    assert error.value.diagnostic.code == "SKETCH_CONSTRAINT_INVALID"


def test_closed_bowtie_profile_reports_entity_level_self_intersection():
    entities = [
        line([0, 0], [20, 20]),
        line([20, 20], [0, 20]),
        line([0, 20], [20, 0]),
        line([20, 0], [0, 0]),
    ]
    with pytest.raises(ParametricError) as error:
        validate_sketch_structure(sketch(entities))
    assert error.value.diagnostic.code == "SKETCH_SELF_INTERSECTING"
    assert error.value.diagnostic.entityId == entities[0]["id"]
    assert error.value.diagnostic.field == "entities[0].geometry"


def test_open_crossing_guides_are_allowed_and_construction_lines_are_ignored():
    a, b = line([-10, -10], [10, 10]), line([-10, 10], [10, -10])
    validate_sketch_structure(sketch([a, b]))
    closed = [
        line([0, 0], [20, 20]),
        line([20, 20], [0, 20]),
        line([0, 20], [20, 0]),
        line([20, 0], [0, 0], construction=True),
    ]
    validate_sketch_structure(sketch(closed))


def test_parameter_change_re_solves_bound_dimension_without_mutating_source():
    entity = line([0, 0], ["$width", 0])
    source = sketch([entity], [constraint("horizontal", [entity["id"]])])
    first = solve_sketch(source, parameters={"width": 25}).sketch
    second = solve_sketch(source, parameters={"width": 80}).sketch
    assert resolved_geometry(first, {"width": 25})[entity["id"]]["end"] == [25, 0]
    assert resolved_geometry(second, {"width": 80})[entity["id"]]["end"] == [80, 0]
    assert source["entities"][0]["geometry"]["end"][0] == "$width"


def test_angle_symmetry_tangent_and_point_on_object_have_geometric_meaning():
    a = line([0, 0], [10, 0])
    angle_result = solve_sketch(sketch([a], [constraint("angle", [a["id"]], 30)]))
    geom = resolved_geometry(angle_result.sketch)[a["id"]]
    assert math.degrees(math.atan2(geom["end"][1] - geom["start"][1], geom["end"][0] - geom["start"][0])) == pytest.approx(30, abs=1e-4)

    left, right, axis = point(-4, 2), point(4, -2), line([0, -10], [0, 10], construction=True)
    symmetry_result = solve_sketch(sketch([left, right, axis], [
        constraint("fix", [axis["id"]]),
        constraint("symmetry", [left["id"], right["id"], axis["id"]], subElements=["point", "point", "start"]),
    ]))
    values = resolved_geometry(symmetry_result.sketch)
    assert values[left["id"]]["point"][0] == pytest.approx(-values[right["id"]]["point"][0], abs=1e-5)
    assert values[left["id"]]["point"][1] == pytest.approx(values[right["id"]]["point"][1], abs=1e-5)

    circle_entity = circle([0, 0], 5)
    tangent_line = line([-10, 5], [10, 5])
    tangent_result = solve_sketch(sketch([tangent_line, circle_entity], [constraint("tangent", [tangent_line["id"], circle_entity["id"]])]))
    tangent_values = resolved_geometry(tangent_result.sketch)
    assert abs(tangent_values[tangent_line["id"]]["start"][1] - tangent_values[circle_entity["id"]]["center"][1]) == pytest.approx(5, abs=1e-5)

    p, target = point(3, 4), circle([0, 0], 5)
    on_result = solve_sketch(sketch([p, target], [constraint("pointOnObject", [p["id"], target["id"]], subElements=["point", "center"])]))
    on_values = resolved_geometry(on_result.sketch)
    assert math.dist(on_values[p["id"]]["point"], on_values[target["id"]]["center"]) == pytest.approx(5, abs=1e-5)
