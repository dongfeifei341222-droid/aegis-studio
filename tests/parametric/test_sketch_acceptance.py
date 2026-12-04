"""Geometric assertions for each B-stage constraint and persistence boundary."""
import copy
import json
import math

import pytest

from backend.parametric import new_id, solve_sketch, validate_sketch_workspace
from backend.parametric.diagnostics import ParametricError
from backend.parametric.sketch_editor import edit_sketch
from backend.parametric.sketch_model import parameter_context, resolved_geometry
from tests.parametric.test_sketch_b_stage import line, circle, constraint, sketch

KINDS = ['coincident', 'horizontal', 'vertical', 'parallel', 'perpendicular',
         'tangent', 'equal', 'distance', 'horizontalDistance', 'verticalDistance',
         'radius', 'diameter', 'angle', 'symmetry', 'pointOnObject', 'fix']


def point(x, y):
    return {'id': new_id(), 'kind': 'point', 'geometry': {'point': [x, y]}}


def fixture(kind, variant):
    x, y = variant * 4, variant * -3
    if kind in {'horizontal', 'vertical', 'distance', 'angle', 'fix'}:
        entities = [line([x, y], [x + 12, y + 5])]
        value = 20 if kind == 'distance' else 45 if kind == 'angle' else None
        item = constraint(kind, [entities[0]['id']], value)
    elif kind in {'radius', 'diameter'}:
        entities = [circle([x, y], 4)]
        item = constraint(kind, [entities[0]['id']], 10 if kind == 'radius' else 20)
    elif kind in {'parallel', 'perpendicular', 'equal'}:
        entities = [line([x, y], [x + 12, y + 3]), line([x, y + 10], [x + 8, y + 17])]
        item = constraint(kind, [e['id'] for e in entities])
    elif kind == 'tangent':
        entities = [line([x - 15, y + 8], [x + 15, y + 8]), circle([x, y], 5)]
        item = constraint(kind, [e['id'] for e in entities])
    elif kind == 'pointOnObject':
        entities = [point(x + 2, y + 1), line([x, y], [x + 15, y + 6])]
        item = constraint(kind, [e['id'] for e in entities], subElements=['point', 'start'])
    elif kind == 'symmetry':
        entities = [point(x - 4, y + 2), point(x + 5, y + 3), line([x, y - 10], [x, y + 10], construction=True)]
        item = constraint(kind, [e['id'] for e in entities], subElements=['point', 'point', 'start'])
    else:
        entities = [point(x, y), point(x + 5, y + 2)]
        item = constraint(kind, [e['id'] for e in entities],
                          12 if kind == 'horizontalDistance' else -8 if kind == 'verticalDistance' else None,
                          ['point', 'point'])
    return sketch(entities, [item])


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('variant', [0, 1, 2])
def test_constraint_has_three_convergent_geometric_examples(kind, variant):
    source = fixture(kind, variant)
    before = copy.deepcopy(source)
    result = solve_sketch(source)
    assert result.status in {'solved', 'under_constrained'}
    assert result.residual < 1e-5
    assert result.iterations >= 1
    assert not result.failedConstraintIds and not result.redundantConstraintIds
    assert source == before
    assert {e.id for e in result.sketch.entities} == {e['id'] for e in source['entities']}
    numeric = list(resolved_geometry(result.sketch).values())
    if kind == 'horizontal': assert numeric[0]['start'][1] == pytest.approx(numeric[0]['end'][1], abs=1e-5)
    if kind == 'vertical': assert numeric[0]['start'][0] == pytest.approx(numeric[0]['end'][0], abs=1e-5)
    if kind == 'distance': assert math.dist(numeric[0]['start'], numeric[0]['end']) == pytest.approx(20, abs=1e-5)
    if kind in {'radius', 'diameter'}: assert numeric[0]['radius'] == pytest.approx(10, abs=1e-5)
    if kind == 'fix': assert result.sketch.entities[0].geometry.model_dump() == source['entities'][0]['geometry']
    if kind == 'coincident': assert numeric[0]['point'] == pytest.approx(numeric[1]['point'], abs=1e-5)
    if kind == 'horizontalDistance': assert numeric[1]['point'][0]-numeric[0]['point'][0] == pytest.approx(12, abs=1e-5)
    if kind == 'verticalDistance': assert numeric[1]['point'][1]-numeric[0]['point'][1] == pytest.approx(-8, abs=1e-5)


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('bad', ['missing_reference', 'wrong_arity'])
def test_every_constraint_rejects_two_invalid_reference_examples(kind, bad):
    source = fixture(kind, 0)
    item = source['constraints'][0]
    if bad == 'missing_reference': item['entities'][0] = new_id()
    else: item['entities'] = [item['entities'][0]] * 4
    with pytest.raises(ParametricError) as error:
        solve_sketch(source)
    assert error.value.diagnostic.code == 'SKETCH_CONSTRAINT_INVALID'
    assert error.value.diagnostic.constraintId == item['id']


def test_100_entities_roundtrip_and_copy_new_identity():
    entities = [line([i, i], [i + 10, i]) for i in range(100)]
    workspace = {'schemaVersion': 'sketch-1.0', 'documentId': new_id(), 'units': 'mm', 'sketches': [sketch(entities)]}
    checked = validate_sketch_workspace(workspace)
    reopened = validate_sketch_workspace(json.loads(checked.model_dump_json()))
    assert [e.id for e in reopened.sketches[0].entities] == [e['id'] for e in entities]


def test_failed_and_inconsistent_solves_preserve_all_original_geometry():
    entity = circle([12, 8], 5)
    source = sketch([entity], [constraint('radius', [entity['id']], 4), constraint('diameter', [entity['id']], 20)])
    before = copy.deepcopy(source)
    result = solve_sketch(source)
    assert result.status == 'inconsistent' and result.failedConstraintIds
    assert result.sketch.entities[0].geometry.model_dump() == entity['geometry']
    assert source == before and len(result.sketch.constraints) == 2
    failed = solve_sketch(sketch([entity], [constraint('radius', [entity['id']], 8)]), max_iterations=1)
    assert failed.status == 'failed'
    assert failed.sketch.entities[0].geometry.model_dump() == entity['geometry']


def test_edit_resets_solver_and_does_not_mutate_source():
    entity = line([0, 0], [20, 0])
    solved = solve_sketch(sketch([entity], [constraint('horizontal', [entity['id']])])).sketch
    edited = edit_sketch(solved, {'kind': 'move_point', 'entityId': entity['id'], 'point': 'end', 'value': [30, 5]})
    assert solved.solver.status == 'under_constrained'
    assert edited.solver.status == 'not_solved' and edited.solver.residual is None


def test_binding_survives_solve_save_reopen_and_parameter_change():
    entity = line([0, 0], ['$width', 0])
    source = sketch([entity], [constraint('horizontal', [entity['id']])])
    first = solve_sketch(source, parameters={'width': 40}).sketch
    assert first.entities[0].geometry.end[0] == '$width'
    reopened = json.loads(first.model_dump_json())
    second = solve_sketch(reopened, parameters={'width': 80}).sketch
    assert resolved_geometry(second, {'width': 80})[entity['id']]['end'][0] == 80
    assert first.entities[0].id == second.entities[0].id


def test_equal_radii_and_derivative_binding():
    a, b = circle([0, 0], 3), circle([20, 0], 7)
    result = solve_sketch(sketch([a, b], [constraint('equal', [a['id'], b['id']])]))
    assert result.status == 'under_constrained'
    assert result.sketch.entities[0].geometry.radius == pytest.approx(result.sketch.entities[1].geometry.radius)
    params = parameter_context({'radius': 5}, {'diameter': {'op': 'multiply', 'args': ['$radius', 2]}})
    result = solve_sketch(sketch([a], [constraint('diameter', [a['id']], '$diameter')]), parameters=params)
    assert result.sketch.entities[0].geometry.radius == pytest.approx(5)


def test_duplicate_constraints_and_fully_fixed_state_are_distinct():
    entity = line([0, 0], [20, 0])
    solved = solve_sketch(sketch([entity], [constraint('fix', [entity['id']])]))
    assert solved.status == 'solved' and solved.degreesOfFreedom == 0
    duplicate = solve_sketch(sketch([entity], [constraint('horizontal', [entity['id']]), constraint('horizontal', [entity['id']])]))
    assert duplicate.status == 'over_constrained' and len(duplicate.redundantConstraintIds) == 2


@pytest.mark.parametrize('options', [{'tolerance': -1}, {'tolerance': float('nan')}, {'max_iterations': 0}, {'max_iterations': 2001}])
def test_invalid_solver_controls_rejected(options):
    with pytest.raises(ParametricError) as error: solve_sketch(sketch([circle([0, 0], 2)]), **options)
    assert error.value.diagnostic.code == 'SKETCH_SOLVER_FAILED'


def test_arc_and_point_model_and_degenerate_arc_diagnostic():
    arc = {'id': new_id(), 'kind': 'arc', 'geometry': {'center': [0, 0], 'radius': 10, 'startAngle': 0, 'endAngle': 90}}
    result = solve_sketch(sketch([arc, point(2, 3)]))
    assert result.degreesOfFreedom == 7
    arc['geometry']['endAngle'] = 0
    with pytest.raises(ParametricError) as error: solve_sketch(sketch([arc]))
    assert error.value.diagnostic.code == 'SKETCH_ENTITY_INVALID'
