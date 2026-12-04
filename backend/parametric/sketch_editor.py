"""Small document-level sketch editing commands used by the B-stage UI.

Edits are pure: a new sketch is returned and the caller can put it in the A
stage transaction.  This makes drag previews cancellable and keeps undo/redo
out of the browser's ad-hoc state.
"""
from __future__ import annotations

import copy
from typing import Any

from .diagnostics import fail
from .model import Sketch, SolverState
from .sketch_model import copy_entity, validate_sketch_structure


def edit_sketch(value: Sketch | dict[str, Any], command: dict[str, Any], *, parameters=None) -> Sketch:
    try:
        sketch = validate_sketch_structure(value, parameters or {})
        if not isinstance(command, dict) or command.get("kind") not in {"add_entity", "update_entity", "delete_entity", "add_constraint", "delete_constraint", "move_point"}:
            fail("SKETCH_EDIT_INVALID", phase="validate", field="command")
        raw = sketch.model_dump(mode="json")
        kind = command["kind"]
        if kind == "add_entity":
            entity = command.get("entity")
            if entity is None:
                fail("SKETCH_EDIT_INVALID", phase="validate", field="entity")
            # Discriminated union validation happens through the containing Sketch.
            raw["entities"].append(copy.deepcopy(entity))
        elif kind == "update_entity":
            target = next((item for item in raw["entities"] if item["id"] == command.get("entityId")), None)
            if target is None:
                fail("SKETCH_EDIT_INVALID", phase="validate", field="entityId")
            update = command.get("geometry")
            if update is None and "construction" in command:
                update = target["geometry"]
            if not isinstance(update, dict):
                fail("SKETCH_EDIT_INVALID", phase="validate", field="geometry")
            target["geometry"] = copy.deepcopy(update)
            if "construction" in command:
                if not isinstance(command["construction"], bool):
                    fail("SKETCH_EDIT_INVALID", phase="validate", field="construction")
                target["construction"] = command["construction"]
        elif kind == "delete_entity":
            entity_id = command.get("entityId")
            if not any(item["id"] == entity_id for item in raw["entities"]):
                fail("SKETCH_EDIT_INVALID", phase="validate", field="entityId")
            if any(entity_id in item["entities"] for item in raw["constraints"]):
                fail("SKETCH_EDIT_INVALID", phase="validate", field="constraints")
            raw["entities"] = [item for item in raw["entities"] if item["id"] != entity_id]
        elif kind == "add_constraint":
            constraint = command.get("constraint")
            if constraint is None:
                fail("SKETCH_EDIT_INVALID", phase="validate", field="constraint")
            raw["constraints"].append(copy.deepcopy(constraint))
        elif kind == "delete_constraint":
            constraint_id = command.get("constraintId")
            if not any(item["id"] == constraint_id for item in raw["constraints"]):
                fail("SKETCH_EDIT_INVALID", phase="validate", field="constraintId")
            raw["constraints"] = [item for item in raw["constraints"] if item["id"] != constraint_id]
        elif kind == "move_point":
            entity = next((item for item in raw["entities"] if item["id"] == command.get("entityId")), None)
            point_name = command.get("point", "point")
            point_value = command.get("value")
            if entity is None or not isinstance(point_value, list) or len(point_value) != 2:
                fail("SKETCH_EDIT_INVALID", phase="validate", field="value")
            geometry = entity["geometry"]
            if entity["kind"] == "line" and point_name in {"start", "end"}:
                geometry[point_name] = copy.deepcopy(point_value)
            elif entity["kind"] == "point" and point_name == "point":
                geometry["point"] = copy.deepcopy(point_value)
            elif entity["kind"] in {"circle", "arc"} and point_name == "center":
                geometry["center"] = copy.deepcopy(point_value)
            else:
                fail("SKETCH_EDIT_INVALID", phase="validate", field="point")
        raw["solver"] = SolverState().model_dump(mode="json")
        return validate_sketch_structure(raw, parameters or {})
    except TypeError:
        fail("SKETCH_EDIT_INVALID", phase="validate", field="command")
