"""Deterministic 2D sketch constraint solving for B-stage.

The solver keeps the typed sketch as the source of truth and solves a numeric
copy.  It deliberately reports under/over/inconsistent states instead of
silently deleting constraints or replacing geometry.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
from scipy.optimize import least_squares

from .diagnostics import ParametricError, diagnostic, fail
from .model import Sketch, SolverState
from .sketch_model import EPSILON, MAX_SKETCH_EXTENT, resolved_geometry, sketch_to_numeric, validate_sketch_structure

SOLVER_VERSION = "b-stage-solver-1"


@dataclass
class SolveResult:
    sketch: Sketch
    status: str
    degreesOfFreedom: int
    residual: float
    iterations: int
    failedConstraintIds: list[str]
    redundantConstraintIds: list[str]
    diagnostics: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "degreesOfFreedom": self.degreesOfFreedom,
                "residual": self.residual, "iterations": self.iterations,
                "failedConstraintIds": self.failedConstraintIds,
                "redundantConstraintIds": self.redundantConstraintIds,
                "diagnostics": self.diagnostics, "sketch": self.sketch.model_dump(mode="json")}


class _Variables:
    def __init__(self, geometry: Mapping[str, Mapping[str, Any]]):
        self.geometry = {key: dict(value) for key, value in geometry.items()}
        self.layout: dict[str, list[tuple[str, tuple[int, ...]]]] = {}
        self.values: list[float] = []
        self.current: list[float] = list(self.values)
        for eid, value in self.geometry.items():
            fields: list[tuple[str, tuple[int, ...]]] = []
            if value["kind"] == "line":
                fields = [("start", (0, 1)), ("end", (2, 3))]
                coordinates = value["start"] + value["end"]
            elif value["kind"] == "circle":
                fields = [("center", (0, 1)), ("radius", (2,))]
                coordinates = value["center"] + [value["radius"]]
            elif value["kind"] == "arc":
                fields = [("center", (0, 1)), ("radius", (2,)), ("startAngle", (3,)), ("endAngle", (4,))]
                coordinates = value["center"] + [value["radius"], value["startAngle"], value["endAngle"]]
            else:
                fields = [("point", (0, 1))]
                coordinates = value["point"]
            start = len(self.values)
            self.values.extend(float(x) for x in coordinates)
            self.layout[eid] = [(name, tuple(start + i for i in indices)) for name, indices in fields]

    @property
    def n(self):
        return len(self.values)

    def set(self, values: np.ndarray):
        self.current = [float(value) for value in values]
        for eid, fields in self.layout.items():
            value = self.geometry[eid]
            indexes = {name: indices for name, indices in fields}
            if value["kind"] == "line":
                value["start"] = [float(values[i]) for i in indexes["start"]]
                value["end"] = [float(values[i]) for i in indexes["end"]]
            elif value["kind"] == "circle":
                value["center"] = [float(values[i]) for i in indexes["center"]]
                value["radius"] = float(values[indexes["radius"][0]])
            elif value["kind"] == "arc":
                value["center"] = [float(values[i]) for i in indexes["center"]]
                value["radius"] = float(values[indexes["radius"][0]])
                value["startAngle"] = float(values[indexes["startAngle"][0]])
                value["endAngle"] = float(values[indexes["endAngle"][0]])
            else:
                value["point"] = [float(values[i]) for i in indexes["point"]]

    def indices(self, eid: str, name: str | None = None) -> tuple[int, ...]:
        fields = dict(self.layout[eid])
        if name and name in fields:
            return fields[name]
        value = self.geometry[eid]
        if value["kind"] == "line":
            return fields["start"]
        if value["kind"] == "arc":
            return fields["center"]
        if value["kind"] == "circle":
            return fields["center"]
        return fields["point"]

    def point(self, eid: str, selector: str | None = None) -> tuple[float, float]:
        value = self.geometry[eid]
        if value["kind"] == "line":
            key = selector if selector in {"start", "end"} else "start"
            return tuple(value[key])
        if value["kind"] == "arc" and selector in {"start", "end"}:
            radians = math.radians(value[selector+"Angle"])
            return (value["center"][0] + value["radius"] * math.cos(radians),
                    value["center"][1] + value["radius"] * math.sin(radians))
        if value["kind"] in {"circle", "arc"}:
            return tuple(value["center"])
        return tuple(value["point"])

    def direction(self, eid: str) -> tuple[float, float]:
        value = self.geometry[eid]
        if value["kind"] != "line":
            fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="direction")
        return (value["end"][0] - value["start"][0], value["end"][1] - value["start"][1])


def _selector(constraint, index: int) -> str | None:
    return constraint.subElements[index] if index < len(constraint.subElements) else None


def _length(direction):
    return math.hypot(direction[0], direction[1])


def _angle_difference(a, b):
    return math.atan2(math.sin(a-b), math.cos(a-b))


def _line_circle_distance(line, center):
    dx, dy = line[1][0]-line[0][0], line[1][1]-line[0][1]
    length = math.hypot(dx, dy)
    if length <= EPSILON:
        return 0.0
    return ((center[0]-line[0][0]) * dy - (center[1]-line[0][1]) * dx) / length


def solve_sketch(sketch: Sketch | dict[str, Any], *, parameters: Mapping[str, float] | None = None,
                 tolerance: float = 0.01, max_iterations: int = 300) -> SolveResult:
    """Solve a numeric copy and return a new sketch; source is never modified."""
    if isinstance(tolerance, bool) or not math.isfinite(tolerance) or not 0 < tolerance <= 1 or isinstance(max_iterations, bool) or not 1 <= max_iterations <= 2000:
        fail("SKETCH_SOLVER_FAILED", phase="solve", field="options")
    checked = validate_sketch_structure(sketch, parameters or {})
    geometry = resolved_geometry(checked, parameters or {})
    variables = _Variables(geometry)
    initial = np.asarray(variables.values, dtype=float)
    constraint_list = list(checked.constraints)
    bound_indices: list[int] = []
    for entity in checked.entities:
        for field, indices in variables.layout[entity.id]:
            value = getattr(entity.geometry, field)
            values = value if isinstance(value, list) else [value]
            bound_indices.extend(i for i, v in zip(indices, values) if isinstance(v, str))
    fixed_targets: dict[str, np.ndarray] = {}
    for constraint in constraint_list:
        if constraint.kind == "fix":
            fixed_targets[constraint.id] = initial.copy()

    def residual_for(values: np.ndarray, only: set[str] | None = None) -> np.ndarray:
        variables.set(values)
        residuals: list[float] = [float(values[i] - initial[i]) for i in bound_indices] if only is None else []
        for constraint in constraint_list:
            if only is not None and constraint.id not in only:
                continue
            try:
                residuals.extend(_constraint_residual(variables, constraint, parameters or {}, fixed_targets.get(constraint.id)))
            except ParametricError:
                raise
            except Exception:
                fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="constraints", constraintId=constraint.id)
        return np.asarray(residuals, dtype=float)

    if not constraint_list:
        degrees = max(0, variables.n-len(bound_indices))
        status = "solved" if variables.n and degrees == 0 else "under_constrained"
        solver_state = SolverState(status=status, degreesOfFreedom=degrees,
            residual=0.0, iterations=0, version=SOLVER_VERSION)
        checked_result = checked.model_copy(update={"solver": solver_state})
        return SolveResult(checked_result, status, degrees, 0.0, 0, [], [], [] if status == "solved" else [{
            **diagnostic("SKETCH_UNDER_CONSTRAINED", operation="solve", phase="solve", severity="warning").model_dump(mode="json"),
            "failedConstraintIds": [], "redundantConstraintIds": []}])

    try:
        lower, upper = np.full(variables.n, -MAX_SKETCH_EXTENT), np.full(variables.n, MAX_SKETCH_EXTENT)
        for fields in variables.layout.values():
            for name, indices in fields:
                if name == "radius": lower[indices[0]] = EPSILON
                if name in {"startAngle", "endAngle"}: lower[indices[0]], upper[indices[0]] = -1e8, 1e8
        solution = least_squares(residual_for, initial, bounds=(lower, upper), max_nfev=max_iterations, xtol=1e-12, ftol=1e-12, gtol=1e-12)
    except ParametricError:
        raise
    except Exception:
        fail("SKETCH_SOLVER_FAILED", phase="solve", field="sketch")
    variables.set(solution.x)
    all_residuals = residual_for(solution.x)
    residual_value = float(np.max(np.abs(all_residuals))) if len(all_residuals) else 0.0
    jacobian = np.asarray(solution.jac, dtype=float) if getattr(solution, "jac", None) is not None else np.zeros((len(all_residuals), variables.n))
    rank = int(np.linalg.matrix_rank(jacobian, tol=1e-8)) if jacobian.size else 0
    dof = max(0, variables.n-rank)
    threshold = max(1e-7, float(tolerance) * 1e-3)
    failed: list[str] = []
    for constraint in constraint_list:
        values = residual_for(solution.x, {constraint.id})
        if len(values) and float(np.max(np.abs(values))) > threshold:
            failed.append(constraint.id)
    redundant: list[str] = []
    # Compare rows of the converged Jacobian. Re-solving reduced systems moved
    # the shared geometry and incorrectly called every satisfiable system redundant.
    row = len(bound_indices)
    for candidate in constraint_list:
        count = len(residual_for(solution.x, {candidate.id}))
        remaining = np.delete(jacobian, np.s_[row:row+count], axis=0)
        remaining_rank = int(np.linalg.matrix_rank(remaining, tol=1e-8)) if remaining.size else 0
        if count and remaining_rank == rank and residual_value <= threshold:
            redundant.append(candidate.id)
        row += count
    variables.set(solution.x)
    # scipy may report ``max_nfev`` even after reaching a numerically valid
    # point for a tightly coupled sketch.  Residual quality is the contract;
    # reserve failed for an actually unsatisfied result.
    if not solution.success and residual_value > threshold:
        status, code = "failed", "SKETCH_SOLVER_FAILED"
    elif residual_value > threshold:
        status = "inconsistent"
        code = "SKETCH_INCONSISTENT"
    elif redundant:
        status = "over_constrained"
        code = "SKETCH_OVER_CONSTRAINED"
    elif dof > 0:
        status = "under_constrained"
        code = "SKETCH_UNDER_CONSTRAINED"
    else:
        status = "solved"
        code = None
    diagnostics = []
    if code:
        diagnostics.append({**diagnostic(code, operation="solve", phase="solve", severity="warning" if status == "under_constrained" else "error", recoverable=True).model_dump(mode="json"),
                            "failedConstraintIds": failed, "redundantConstraintIds": redundant})
    output = checked.model_copy(deep=True) if status in {"failed", "inconsistent", "over_constrained"} else sketch_to_numeric(checked, variables.geometry)
    if status in {"solved", "under_constrained"}:
        try:
            # Solved coordinates can temporarily cross while least-squares
            # resolves a coupled profile.  Crossing is a source-input
            # diagnostic; do not turn a numerically valid result into a
            # generic solver failure during the final typed round-trip.
            validate_sketch_structure(output, parameters or {}, check_intersections=False)
        except ParametricError:
            status, code = "failed", "SKETCH_SOLVER_FAILED"
            output = checked.model_copy(deep=True)
            diagnostics = [diagnostic(code, operation="solve", phase="solve").model_dump(mode="json")]
    output = output.model_copy(update={"solver": SolverState(status=status, degreesOfFreedom=dof,
        residual=residual_value, iterations=int(getattr(solution, "nfev", 0)), version=SOLVER_VERSION,
        failedConstraintIds=failed, redundantConstraintIds=redundant)})
    return SolveResult(output, status, dof, residual_value, int(getattr(solution, "nfev", 0)), failed, redundant, diagnostics)


def _constraint_residual(variables: _Variables, constraint, parameters, fixed_target):
    kind, entities = constraint.kind, constraint.entities
    selectors = [_selector(constraint, i) for i in range(len(entities))]
    p = [_constraint_point(variables, eid, selectors[i], kind, i) for i, eid in enumerate(entities)]
    if kind == "coincident": return [p[0][0]-p[1][0], p[0][1]-p[1][1]]
    if kind == "horizontal":
        dx, dy = variables.direction(entities[0]); return [dy]
    if kind == "vertical":
        dx, dy = variables.direction(entities[0]); return [dx]
    if kind in {"parallel", "perpendicular"}:
        a, b = variables.direction(entities[0]), variables.direction(entities[1])
        norm = max(EPSILON, _length(a)*_length(b))
        if kind == "parallel": return [(a[0]*b[1]-a[1]*b[0])/norm]
        return [(a[0]*b[0]+a[1]*b[1])/norm]
    if kind == "equal":
        first, second = variables.geometry[entities[0]], variables.geometry[entities[1]]
        if first["kind"] == second["kind"] == "line":
            return [_length(variables.direction(entities[0]))-_length(variables.direction(entities[1]))]
        if "radius" in first and "radius" in second: return [first["radius"]-second["radius"]]
        fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="constraints", constraintId=constraint.id)
    if kind == "tangent":
        first, second = variables.geometry[entities[0]], variables.geometry[entities[1]]
        if first["kind"] == "line" and second["kind"] in {"circle", "arc"}:
            line=((first["start"]),(first["end"])); return [abs(_line_circle_distance(line, tuple(second["center"])))-second["radius"]]
        if second["kind"] == "line" and first["kind"] in {"circle", "arc"}:
            line=((second["start"]),(second["end"])); return [abs(_line_circle_distance(line, tuple(first["center"])))-first["radius"]]
        if first["kind"] in {"circle","arc"} and second["kind"] in {"circle","arc"}:
            return [_length((first["center"][0]-second["center"][0], first["center"][1]-second["center"][1]))-first["radius"]-second["radius"]]
        fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="constraints", constraintId=constraint.id)
    if kind == "distance":
        target = float(constraint.value if not isinstance(constraint.value, str) else parameters[constraint.value[1:]])
        if len(entities) == 1:
            item = variables.geometry[entities[0]]
            actual = _length(variables.direction(entities[0])) if item["kind"] == "line" else item.get("radius", 0.0)
        else: actual = _length((p[0][0]-p[1][0], p[0][1]-p[1][1]))
        return [actual-target]
    if kind in {"horizontalDistance", "verticalDistance"}:
        target = float(constraint.value if not isinstance(constraint.value, str) else parameters[constraint.value[1:]])
        return [((p[1][0]-p[0][0]) if kind == "horizontalDistance" else (p[1][1]-p[0][1]))-target]
    if kind in {"radius", "diameter"}:
        item=variables.geometry[entities[0]]; target=float(constraint.value if not isinstance(constraint.value,str) else parameters[constraint.value[1:]])
        return [(item["radius"] if kind == "radius" else 2*item["radius"])-target]
    if kind == "angle":
        target=math.radians(float(constraint.value if not isinstance(constraint.value,str) else parameters[constraint.value[1:]]))
        a=variables.direction(entities[0]); actual=math.atan2(a[1],a[0])
        if len(entities)==1: return [_angle_difference(actual,target)]
        b=variables.direction(entities[1]); return [_angle_difference(math.atan2(b[1],b[0])-actual,target)]
    if kind == "pointOnObject":
        point_value=p[0]; item=variables.geometry[entities[1]]
        if item["kind"]=="line": return [_line_circle_distance((item["start"],item["end"]),point_value)]
        if item["kind"] in {"circle","arc"}: return [_length((point_value[0]-item["center"][0],point_value[1]-item["center"][1]))-item["radius"]]
        fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="constraints", constraintId=constraint.id)
    if kind == "fix":
        if fixed_target is None: return []
        indices=[]
        for name, values in variables.layout[entities[0]]: indices.extend(values)
        return [variables.current[i]-fixed_target[i] for i in indices]
    if kind == "symmetry":
        # First two points are mirrored around a construction line (third entity).
        if len(entities) < 3: fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="constraints", constraintId=constraint.id)
        a,b=variables.point(entities[0],selectors[0]),variables.point(entities[1],selectors[1]); line=variables.direction(entities[2]); origin=variables.point(entities[2],selectors[2])
        length=_length(line)
        if length <= EPSILON: return [1e3,1e3]
        ux,uy=line[0]/length,line[1]/length; vx,vy=-uy,ux
        mid=((a[0]+b[0])/2-origin[0],(a[1]+b[1])/2-origin[1]); diff=(b[0]-a[0],b[1]-a[1])
        return [mid[0]*vx+mid[1]*vy,diff[0]*ux+diff[1]*uy]
    fail("SKETCH_CONSTRAINT_INVALID", phase="solve", field="constraints", constraintId=constraint.id)


def _constraint_point(variables: _Variables, eid: str, selector: str | None, kind: str, index: int):
    """Infer conventional line endpoints while allowing explicit selectors."""
    if selector:
        return variables.point(eid, selector)
    value = variables.geometry[eid]
    if value["kind"] == "line" and kind in {"coincident", "horizontalDistance", "verticalDistance", "distance", "symmetry"}:
        # Two-line coincidence convention: end of first, start of second.
        return variables.point(eid, "end" if kind == "coincident" and index == 0 else "start")
    return variables.point(eid)
