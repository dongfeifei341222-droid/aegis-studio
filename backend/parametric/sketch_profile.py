"""Profile extraction for the first C-stage feature: sketch extrusion.

The extractor deliberately accepts a small, explainable subset: closed line
loops and circles on an XY sketch plane.  It returns numeric polygon loops and
circle holes for lowering to the existing OCCT polygon/cylinder/cut nodes.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Mapping

from .diagnostics import fail
from .model import Sketch
from .sketch_model import EPSILON, resolved_geometry
from .sketch_solver import solve_sketch


def _key(point: list[float]) -> tuple[int, int]:
    return (round(point[0] / 1e-6), round(point[1] / 1e-6))


def _area(points: list[list[float]]) -> float:
    return 0.5 * sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1]))


def _circle_points(center: list[float], radius: float, count: int = 64) -> list[list[float]]:
    return [[center[0] + radius * math.cos(2 * math.pi * index / count),
             center[1] + radius * math.sin(2 * math.pi * index / count)] for index in range(count)]


def _line_loops(geometry: Mapping[str, Mapping[str, Any]], sketch: Sketch) -> list[list[list[float]]]:
    lines = [(entity.id, geometry[entity.id]) for entity in sketch.entities
             if entity.kind == "line" and not entity.construction]
    if not lines:
        return []
    by_point: dict[tuple[int, int], list[tuple[str, bool]]] = defaultdict(list)
    for entity_id, item in lines:
        by_point[_key(item["start"])].append((entity_id, False))
        by_point[_key(item["end"])].append((entity_id, True))
    if any(len(owners) != 2 for owners in by_point.values()):
        fail("SKETCH_PROFILE_INVALID", phase="compile", field="inputSketchIds")
    unused = {entity_id for entity_id, _ in lines}
    loops: list[list[list[float]]] = []
    while unused:
        first = next(iter(unused))
        item = geometry[first]
        unused.remove(first)
        points = [list(item["start"]), list(item["end"])]
        current = _key(item["end"])
        start_key = current
        previous = first
        while True:
            owners = by_point[current]
            next_candidates = [owner for owner, _ in owners if owner != previous and owner in unused]
            if not next_candidates:
                if current != start_key:
                    fail("SKETCH_PROFILE_INVALID", phase="compile", field="inputSketchIds")
                break
            next_id = next_candidates[0]
            next_item = geometry[next_id]
            if _key(next_item["start"]) == current:
                next_point = list(next_item["end"])
            elif _key(next_item["end"]) == current:
                next_point = list(next_item["start"])
            else:
                fail("SKETCH_PROFILE_INVALID", phase="compile", field="inputSketchIds")
            points.append(next_point)
            unused.remove(next_id)
            previous, current = next_id, _key(next_point)
            if current == _key(points[0]):
                break
            if len(points) > len(lines) + 1:
                fail("SKETCH_PROFILE_INVALID", phase="compile", field="inputSketchIds")
        if len(points) < 4 or abs(_area(points[:-1])) <= EPSILON:
            fail("SKETCH_PROFILE_INVALID", phase="compile", field="inputSketchIds")
        loops.append(points[:-1])
    return loops


def extract_extrusion_profile(sketch: Sketch | dict[str, Any], parameters: Mapping[str, float] | None = None) -> dict[str, Any]:
    """Solve a sketch and return one outer loop plus inner loops/circles."""
    result = solve_sketch(sketch, parameters=parameters or {})
    if result.status in {"failed", "inconsistent", "over_constrained"}:
        fail("SKETCH_SOLVER_FAILED", phase="compile", field="inputSketchIds")
    solved = result.sketch
    if solved.support.kind != "plane" or solved.support.plane != "XY":
        fail("SKETCH_PROFILE_UNSUPPORTED", phase="compile", field="support")
    if any(entity.kind == "arc" for entity in solved.entities):
        fail("SKETCH_PROFILE_UNSUPPORTED", phase="compile", field="entities")
    geometry = resolved_geometry(solved, parameters or {})
    loops = _line_loops(geometry, solved)
    circles = [geometry[entity.id] for entity in solved.entities
               if entity.kind == "circle" and not entity.construction]
    if not loops and len(circles) == 1:
        circle = circles[0]
        loops = [_circle_points(circle["center"], circle["radius"])]
        circles = []
    if not loops:
        fail("SKETCH_PROFILE_INVALID", phase="compile", field="entities")
    loops.sort(key=lambda points: abs(_area(points)), reverse=True)
    outer = loops[0]
    holes = [{"kind": "polygon", "points": loop} for loop in loops[1:]]
    holes.extend({"kind": "circle", "center": item["center"], "radius": item["radius"]} for item in circles)
    # A hole must be strictly inside the outer contour.  The kernel will also
    # validate the Boolean, but this gives a deterministic preflight error.
    min_x, max_x = min(point[0] for point in outer), max(point[0] for point in outer)
    min_y, max_y = min(point[1] for point in outer), max(point[1] for point in outer)
    for hole in holes:
        if hole["kind"] == "circle":
            x, y, radius = hole["center"][0], hole["center"][1], hole["radius"]
            inside = min_x + radius < x < max_x - radius and min_y + radius < y < max_y - radius
        else:
            inside = all(min_x < point[0] < max_x and min_y < point[1] < max_y for point in hole["points"])
        if not inside:
            fail("SKETCH_PROFILE_INVALID", phase="compile", field="entities")
    return {"outer": outer, "holes": holes, "supportOffset": float(solved.support.offset)}
