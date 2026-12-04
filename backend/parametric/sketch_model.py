"""Static sketch validation and safe geometry helpers for B-stage sketches.

This module never mutates a persisted sketch.  Solver input is copied by the
solver and all coordinate values are resolved from the document parameter
context before numerical work begins.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Mapping

from ..generative_schema import resolve_document_parameters
from .diagnostics import ParametricError, fail
from .model import Sketch, SketchConstraint, new_id

EPSILON = 1e-7
MAX_SKETCH_EXTENT = 2000.0

CONSTRAINT_ARITY: dict[str, tuple[int, int]] = {
    "coincident": (2, 2), "horizontal": (1, 1), "vertical": (1, 1),
    "parallel": (2, 2), "perpendicular": (2, 2), "tangent": (2, 2),
    "equal": (2, 2), "distance": (1, 2), "horizontalDistance": (1, 2),
    "verticalDistance": (1, 2), "radius": (1, 1), "diameter": (1, 1),
    "angle": (1, 2), "symmetry": (3, 3), "pointOnObject": (2, 2), "fix": (1, 1),
}

VALUE_CONSTRAINTS = {"distance", "horizontalDistance", "verticalDistance", "radius", "diameter", "angle"}


@dataclass(frozen=True)
class SketchContext:
    parameters: Mapping[str, float]
    tolerance: float = 0.01


def parameter_context(parameters: Mapping[str, Any] | None = None,
                      expressions: Mapping[str, Any] | None = None) -> dict[str, float]:
    """Resolve the same bounded expression AST used by design documents."""
    source = dict(parameters or {})
    expr = dict(expressions or {})
    try:
        return resolve_document_parameters(SimpleNamespace(parameters=source, parameterExpressions=expr))
    except Exception:
        fail("SKETCH_PARAMETER_INVALID", phase="validate", field="parameters")


def scalar(value: Any, parameters: Mapping[str, float], *, field: str, positive: bool = False) -> float:
    if isinstance(value, str):
        if not value.startswith("$") or value[1:] not in parameters:
            fail("SKETCH_PARAMETER_INVALID", phase="validate", field=field)
        value = parameters[value[1:]]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
    result = float(value)
    if positive and result <= EPSILON:
        fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
    return result


def point(value: Any, parameters: Mapping[str, float], *, field: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 2:
        fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
    result = [scalar(v, parameters, field=f"{field}.{i}") for i, v in enumerate(value)]
    if any(abs(v) > MAX_SKETCH_EXTENT for v in result):
        fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
    return result


def resolved_geometry(sketch: Sketch | dict[str, Any], parameters: Mapping[str, float] | None = None) -> dict[str, dict[str, Any]]:
    """Return a mutable numeric geometry map; source sketch remains untouched."""
    source = sketch.model_dump(mode="json") if isinstance(sketch, Sketch) else sketch
    result: dict[str, dict[str, Any]] = {}
    params = parameters or {}
    for index, entity in enumerate(source.get("entities", [])):
        kind = entity.get("kind")
        geometry = entity.get("geometry", {})
        field = f"entities[{index}].geometry"
        if kind == "line":
            start, end = point(geometry.get("start"), params, field=field+".start"), point(geometry.get("end"), params, field=field+".end")
            if math.dist(start, end) <= EPSILON:
                fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
            result[entity["id"]] = {"kind": kind, "start": start, "end": end, "construction": bool(entity.get("construction", False))}
        elif kind == "circle":
            center = point(geometry.get("center"), params, field=field+".center")
            radius = scalar(geometry.get("radius"), params, field=field+".radius", positive=True)
            if radius > MAX_SKETCH_EXTENT or any(abs(v) + radius > MAX_SKETCH_EXTENT for v in center):
                fail("SKETCH_ENTITY_INVALID", phase="validate", field=field+".radius")
            result[entity["id"]] = {"kind": kind, "center": center, "radius": radius, "construction": bool(entity.get("construction", False))}
        elif kind == "arc":
            center = point(geometry.get("center"), params, field=field+".center")
            radius = scalar(geometry.get("radius"), params, field=field+".radius", positive=True)
            start_angle = scalar(geometry.get("startAngle"), params, field=field+".startAngle")
            end_angle = scalar(geometry.get("endAngle"), params, field=field+".endAngle")
            if abs(end_angle-start_angle) <= EPSILON or abs(end_angle-start_angle) >= 360 or radius > MAX_SKETCH_EXTENT:
                fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
            result[entity["id"]] = {"kind": kind, "center": center, "radius": radius,
                                     "startAngle": start_angle, "endAngle": end_angle,
                                     "construction": bool(entity.get("construction", False))}
        elif kind == "point":
            result[entity["id"]] = {"kind": kind, "point": point(geometry.get("point"), params, field=field+".point"),
                                     "construction": bool(entity.get("construction", False))}
        else:
            fail("SKETCH_ENTITY_INVALID", phase="validate", field=field)
    return result


def _orientation(a: list[float], b: list[float], c: list[float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: list[float], b: list[float], p: list[float]) -> bool:
    return (min(a[0], b[0]) - EPSILON <= p[0] <= max(a[0], b[0]) + EPSILON
            and min(a[1], b[1]) - EPSILON <= p[1] <= max(a[1], b[1]) + EPSILON
            and abs(_orientation(a, b, p)) <= EPSILON)


def _segments_intersect(a: list[float], b: list[float], c: list[float], d: list[float]) -> bool:
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    if ((o1 > EPSILON and o2 < -EPSILON) or (o1 < -EPSILON and o2 > EPSILON)) and ((o3 > EPSILON and o4 < -EPSILON) or (o3 < -EPSILON and o4 > EPSILON)):
        return True
    return ((abs(o1) <= EPSILON and _on_segment(a, b, c)) or
            (abs(o2) <= EPSILON and _on_segment(a, b, d)) or
            (abs(o3) <= EPSILON and _on_segment(c, d, a)) or
            (abs(o4) <= EPSILON and _on_segment(c, d, b)))


def _validate_line_intersections(value: Sketch, geometry: Mapping[str, Mapping[str, Any]]) -> None:
    """Reject crossing boundary lines while allowing shared adjacent endpoints.

    Construction lines are reference geometry and are excluded.  This is a
    static diagnostic only; it does not attempt to infer closed profiles.
    """
    lines = [(entity.id, geometry[entity.id]) for entity in value.entities
             if entity.kind == "line" and not entity.construction]
    if len(lines) < 3:
        return
    # Only closed boundary components are checked.  Independent open guide
    # lines are valid sketch geometry even when they happen to cross.
    endpoint_key = lambda p: (round(float(p[0]), 7), round(float(p[1]), 7))
    adjacency: dict[tuple[float, float], set[str]] = {}
    for entity_id, item in lines:
        for endpoint in (item["start"], item["end"]):
            adjacency.setdefault(endpoint_key(endpoint), set()).add(entity_id)
    eligible: set[str] = set()
    for entity_id, item in lines:
        if len(adjacency[endpoint_key(item["start"])]) > 1 and len(adjacency[endpoint_key(item["end"])]) > 1:
            eligible.add(entity_id)
    for index, (first_id, first) in enumerate(lines):
        if first_id not in eligible:
            continue
        for second_id, second in lines[index + 1:]:
            if second_id not in eligible:
                continue
            if {tuple(first["start"]), tuple(first["end"])} & {tuple(second["start"]), tuple(second["end"])}:
                continue
            if _segments_intersect(first["start"], first["end"], second["start"], second["end"]):
                first_index = next(i for i, entity in enumerate(value.entities) if entity.id == first_id)
                second_index = next(i for i, entity in enumerate(value.entities) if entity.id == second_id)
                fail("SKETCH_SELF_INTERSECTING", phase="validate", field=f"entities[{first_index}].geometry", entityId=first_id)


def validate_sketch_structure(sketch: Sketch | dict[str, Any], parameters: Mapping[str, float] | None = None, *, check_intersections: bool = True) -> Sketch:
    """Validate stable IDs, geometry, constraint arity and references."""
    try:
        value = sketch if isinstance(sketch, Sketch) else Sketch.model_validate(sketch)
    except Exception:
        fail("SKETCH_ENTITY_INVALID", phase="validate", field="sketch")
    entities = value.entities
    entity_ids = [entity.id for entity in entities]
    if len(entity_ids) != len(set(entity_ids)):
        fail("DUPLICATE_ID", phase="validate", field="sketch.entities.id")
    constraint_ids = [constraint.id for constraint in value.constraints]
    if len(constraint_ids) != len(set(constraint_ids)):
        fail("DUPLICATE_ID", phase="validate", field="sketch.constraints.id")
    all_ids = [value.id, *entity_ids, *constraint_ids]
    if len(all_ids) != len(set(all_ids)):
        fail("DUPLICATE_ID", phase="validate", field="sketch.id")
    if value.support.kind == "plane":
        offset = scalar(value.support.offset, parameters or {}, field="support.offset")
        if abs(offset) > MAX_SKETCH_EXTENT:
            fail("SKETCH_ENTITY_INVALID", phase="validate", field="support.offset")
    geometry = resolved_geometry(value, parameters or {})
    if check_intersections:
        _validate_line_intersections(value, geometry)
    if value.solver.status in {"solved", "under_constrained", "over_constrained", "inconsistent", "failed"} and value.solver.version is not None and value.solver.residual is not None:
        if value.solver.residual < 0 or not math.isfinite(value.solver.residual):
            fail("SKETCH_ENTITY_INVALID", phase="validate", field="solver.residual")
    entity_set = set(geometry)
    for index, constraint in enumerate(value.constraints):
        low, high = CONSTRAINT_ARITY[constraint.kind]
        if not low <= len(constraint.entities) <= high or len(set(constraint.entities)) != len(constraint.entities) or any(entity not in entity_set for entity in constraint.entities):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        selectors = constraint.subElements
        if selectors and len(selectors) != len(constraint.entities):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
        if any(selector not in {"start", "end", "center", "point"} for selector in selectors):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
        for entity_id, selector in zip(constraint.entities, selectors):
            kind = geometry[entity_id]["kind"]
            if selector in {"start", "end"} and kind not in {"line", "arc"}:
                fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
            if selector == "point" and kind != "point":
                fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
            if selector == "center" and kind not in {"circle", "arc"}:
                fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
        selected_kinds = [geometry[entity_id]["kind"] for entity_id in constraint.entities]
        if constraint.kind in {"horizontal", "vertical", "parallel", "perpendicular", "angle"} and any(kind != "line" for kind in selected_kinds):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind == "equal" and not (all(kind == "line" for kind in selected_kinds) or all(kind in {"circle", "arc"} for kind in selected_kinds)):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind in {"radius", "diameter"} and selected_kinds[0] not in {"circle", "arc"}:
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind == "tangent" and (not (set(selected_kinds) <= {"line", "circle", "arc"}) or selected_kinds == ["line", "line"]):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind == "symmetry" and selected_kinds[2] != "line":
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind == "pointOnObject" and selected_kinds[1] not in {"line", "circle", "arc"}:
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind == "pointOnObject":
            first_selector = selectors[0] if selectors else None
            if selected_kinds[0] == "point":
                if first_selector not in {None, "point"}:
                    fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
            elif selected_kinds[0] in {"line", "arc"}:
                if first_selector not in {"start", "end"}:
                    fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
            elif selected_kinds[0] == "circle":
                if first_selector not in {"center"}:
                    fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].subElements", constraintId=constraint.id)
        if constraint.kind == "symmetry" and any(kind not in {"point", "line", "arc", "circle"} for kind in selected_kinds):
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind == "distance" and len(selected_kinds) == 1 and selected_kinds[0] != "line":
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind in {"horizontalDistance", "verticalDistance"} and len(selected_kinds) != 2:
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].entities", constraintId=constraint.id)
        if constraint.kind in VALUE_CONSTRAINTS:
            if constraint.value is None:
                fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].value", constraintId=constraint.id)
            value_number = scalar(constraint.value, parameters or {}, field=f"constraints[{index}].value")
            if constraint.kind in {"radius", "diameter", "distance"} and value_number <= EPSILON:
                fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].value", constraintId=constraint.id)
        elif constraint.value is not None:
            fail("SKETCH_CONSTRAINT_INVALID", phase="validate", field=f"constraints[{index}].value", constraintId=constraint.id)
    return value


def copy_entity(entity: Any, *, new_id_value: str | None = None) -> Any:
    """Copy an entity with a new stable ID; no array index becomes identity."""
    return entity.model_copy(deep=True, update={"id": new_id_value or new_id()})


def sketch_to_numeric(sketch: Sketch, numeric: Mapping[str, Mapping[str, Any]]) -> Sketch:
    """Convert solver geometry back into the typed sketch while retaining IDs."""
    raw = sketch.model_dump(mode="json")
    for entity in raw["entities"]:
        value = numeric[entity["id"]]
        original = entity["geometry"]
        if value["kind"] == "line":
            entity["geometry"] = {"start": value["start"], "end": value["end"]}
        elif value["kind"] == "circle":
            entity["geometry"] = {"center": value["center"], "radius": value["radius"]}
        elif value["kind"] == "arc":
            entity["geometry"] = {"center": value["center"], "radius": value["radius"], "startAngle": value["startAngle"], "endAngle": value["endAngle"]}
        else:
            entity["geometry"] = {"point": value["point"]}
        # Bound source values remain parameter references across solve/save/reopen.
        for key, source in original.items():
            if isinstance(source, str):
                entity["geometry"][key] = source
            elif isinstance(source, list):
                entity["geometry"][key] = [s if isinstance(s, str) else v for s, v in zip(source, entity["geometry"][key])]
    return Sketch.model_validate(raw)
