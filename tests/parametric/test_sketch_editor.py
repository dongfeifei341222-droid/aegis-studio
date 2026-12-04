import copy
import pytest

from backend.parametric.sketch_editor import edit_sketch
from backend.parametric.diagnostics import ParametricError
from tests.parametric.test_sketch_b_stage import eid, line, circle, sketch, constraint


def test_add_update_delete_entity_is_pure():
    base = sketch([line([0, 0], [10, 0])])
    original = copy.deepcopy(base)
    added = edit_sketch(base, {"kind": "add_entity", "entity": circle([3, 3], 2)})
    assert len(added.entities) == 2 and base == original
    target = added.entities[0].id
    moved = edit_sketch(added, {"kind": "move_point", "entityId": target, "point": "end", "value": [20, 0]})
    assert moved.entities[0].geometry.end == [20, 0]
    removed = edit_sketch(moved, {"kind": "delete_entity", "entityId": added.entities[1].id})
    assert len(removed.entities) == 1


def test_constraint_edit_and_delete():
    entity = line([0, 0], [10, 0]); base = sketch([entity])
    item = constraint("horizontal", [entity["id"]])
    added = edit_sketch(base, {"kind": "add_constraint", "constraint": item})
    assert added.constraints[0].id == item["id"]
    deleted = edit_sketch(added, {"kind": "delete_constraint", "constraintId": item["id"]})
    assert deleted.constraints == []


def test_deleting_referenced_entity_is_blocked():
    entity = line([0, 0], [10, 0]); base = sketch([entity], [constraint("horizontal", [entity["id"]])])
    with pytest.raises(ParametricError) as error:
        edit_sketch(base, {"kind": "delete_entity", "entityId": entity["id"]})
    assert error.value.diagnostic.code == "SKETCH_EDIT_INVALID"


def test_bad_edit_does_not_leak_input_or_create_id():
    base = sketch([line([0, 0], [10, 0])]); original = copy.deepcopy(base)
    with pytest.raises(ParametricError) as error:
        edit_sketch(base, {"kind": "move_point", "entityId": base["entities"][0]["id"], "point": "start", "value": ["SECRET"]})
    assert error.value.diagnostic.code == "SKETCH_EDIT_INVALID"
    assert base == original and "SECRET" not in error.value.as_dict()["message"]
