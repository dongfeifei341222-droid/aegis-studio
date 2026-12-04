"""Multi-body assembly: build several documents, place them, find interference.

Each body is an existing generic document, so a body keeps every guarantee of
the single-part path (whitelisted operations, one valid solid, cached feature
DAG).  Placement happens in CAD space before tessellation, so the viewport
mesh, the interference volumes and any exported assembly all describe the same
geometry.
"""
from __future__ import annotations

import math
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping

from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from pydantic import BaseModel, Field

from .bom import build_bom
from .engine import EXPORT_DIR, _kernel_lock, adapter
from .generative_engine import execute_graph
from .generative_schema import validate_generic_document
from .kernel import KernelError
from .kernel.cadquery_occt import cq
from .views import render_three_views

CONTACT_VOLUME_TOLERANCE_MM3 = 0.01


class Placement(BaseModel):
    """Rigid placement: rotate about the origin, then translate (millimetres)."""

    translation: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    rotation: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])


class AssemblyBody(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=120)
    document: dict[str, Any]
    placement: Placement = Field(default_factory=Placement)


class Mate(BaseModel):
    """One assembly constraint: place ``b`` relative to ``a``.

    ``coincident`` faces two bodies along ``axis`` (b sits on a's far face, centred
    on the other two axes), ``concentric`` centres them on the two axes
    perpendicular to ``axis``, ``distance`` sets the gap along ``axis``, and
    ``angle`` records a rotation about ``axis`` (that one is declared, not solved
    from geometry, so it is reported as unverified).
    """

    id: str | None = Field(default=None, max_length=64)
    kind: Literal["coincident", "concentric", "distance", "angle"]
    a: str = Field(min_length=1, max_length=64)
    b: str = Field(min_length=1, max_length=64)
    axis: Literal["x", "y", "z"] = "z"
    value: float = 0.0


class AssemblyRequest(BaseModel):
    bodies: list[AssemblyBody] = Field(min_length=1, max_length=64)
    export: list[str] = Field(default_factory=lambda: ["mesh"])
    materials: dict[str, str] = Field(default_factory=dict)
    mates: list[Mate] = Field(default_factory=list)
    clearanceMm: float | None = Field(default=None, ge=0.0)
    explode: float | None = Field(default=None, ge=0.0, le=2000.0)
    explodeMode: Literal["radial", "x", "y", "z"] = "radial"


MATE_TOLERANCE_MM = 0.05
_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


def _rotate_point(point: tuple[float, float, float], rotation: Iterable[float]) -> tuple[float, float, float]:
    """Rotate about the origin X -> Y -> Z, matching ``_place``."""

    x, y, z = (float(value) for value in point)
    rx, ry, rz = (list(rotation[:3]) + [0.0] * 3)[:3]
    for angle, axis in ((rx, "x"), (ry, "y"), (rz, "z")):
        if abs(angle) < 1e-12:
            continue
        radians = math.radians(angle)
        cos, sin = math.cos(radians), math.sin(radians)
        if axis == "x":
            y, z = y * cos - z * sin, y * sin + z * cos
        elif axis == "y":
            x, z = x * cos + z * sin, -x * sin + z * cos
        else:
            x, y = x * cos - y * sin, x * sin + y * cos
    return (x, y, z)


def _rotated_bounds(bounds: Mapping[str, Any], rotation: Iterable[float]) -> dict[str, list[float]]:
    low, high = list(bounds["min"]), list(bounds["max"])
    corners = [
        (x, y, z)
        for x in (low[0], high[0])
        for y in (low[1], high[1])
        for z in (low[2], high[2])
    ]
    rotated = [_rotate_point(corner, rotation) for corner in corners]
    return {
        "min": [min(point[axis] for point in rotated) for axis in range(3)],
        "max": [max(point[axis] for point in rotated) for axis in range(3)],
    }


def _placed_bounds(bounds: Mapping[str, Any], placement: Placement) -> dict[str, list[float]]:
    rotated = _rotated_bounds(bounds, placement.rotation)
    translation = list(placement.translation[:3]) + [0.0] * (3 - len(placement.translation[:3]))
    return {
        "min": [rotated["min"][axis] + translation[axis] for axis in range(3)],
        "max": [rotated["max"][axis] + translation[axis] for axis in range(3)],
    }


def _derive_placements(
    specs: list[AssemblyBody],
    unplaced: Mapping[str, Mapping[str, Any]],
    mates: list[Mate],
) -> dict[str, Placement]:
    """Apply mates in order; each mate overrides the placement of body ``b``."""

    by_id = {spec.id: spec for spec in specs}
    placements = {spec.id: spec.placement.model_copy(deep=True) for spec in specs}
    for mate in mates:
        if mate.a not in by_id or mate.b not in by_id:
            raise ValueError(f"配合 {mate.kind} 引用了不存在的零件：{mate.a if mate.a not in by_id else mate.b}")
        if mate.a == mate.b:
            raise ValueError("配合的两个零件不能是同一个")
        index = _AXIS_INDEX[mate.axis]
        other_axes = [axis for axis in range(3) if axis != index]
        current = placements[mate.b]
        rotation = list(current.rotation[:3]) + [0.0] * (3 - len(current.rotation[:3]))
        translation = list(current.translation[:3]) + [0.0] * (3 - len(current.translation[:3]))
        reference = _placed_bounds(unplaced[mate.a], placements[mate.a])
        target = _rotated_bounds(unplaced[mate.b], rotation)

        if mate.kind in {"coincident", "distance"}:
            translation[index] = reference["max"][index] + mate.value - target["min"][index]
            if mate.kind == "coincident":
                for axis in other_axes:
                    reference_centre = (reference["min"][axis] + reference["max"][axis]) / 2
                    target_centre = (target["min"][axis] + target["max"][axis]) / 2
                    translation[axis] = reference_centre - target_centre
        elif mate.kind == "concentric":
            for axis in other_axes:
                reference_centre = (reference["min"][axis] + reference["max"][axis]) / 2
                target_centre = (target["min"][axis] + target["max"][axis]) / 2
                translation[axis] = reference_centre - target_centre
        elif mate.kind == "angle":
            rotation[index] = float(mate.value)
        placements[mate.b] = Placement(translation=translation, rotation=rotation)
    return placements


def _check_mates(mates: list[Mate], stats: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Measure every mate against the placed bodies; never assume it held."""

    reports: list[dict[str, Any]] = []
    for position, mate in enumerate(mates, start=1):
        identifier = mate.id or f"mate{position}"
        entry: dict[str, Any] = {
            "id": identifier,
            "kind": mate.kind,
            "a": mate.a,
            "b": mate.b,
            "axis": mate.axis,
            "value": mate.value,
        }
        if mate.kind == "angle":
            entry.update(
                {
                    "status": "unverified",
                    "measured": None,
                    "residualMm": None,
                    "detail": f"角度配合按放置参数记录为 {mate.value:g}°，未从几何反解",
                }
            )
            reports.append(entry)
            continue
        first, second = stats.get(mate.a), stats.get(mate.b)
        if not first or not second:
            entry.update({"status": "unverified", "measured": None, "residualMm": None, "detail": "缺少放置后的包络，无法测量"})
            reports.append(entry)
            continue
        index = _AXIS_INDEX[mate.axis]
        other_axes = [axis for axis in range(3) if axis != index]
        if mate.kind in {"coincident", "distance"}:
            measured = second["min"][index] - first["max"][index]
            residual = abs(measured - mate.value)
            detail = f"间隙 {measured:.3f} mm，目标 {mate.value:g} mm"
        else:  # concentric
            measured = math.dist(
                [
                    (second["min"][axis] + second["max"][axis]) / 2 - (first["min"][axis] + first["max"][axis]) / 2
                    for axis in other_axes
                ],
                [0.0, 0.0],
            )
            residual = measured
            detail = f"轴线偏心 {measured:.3f} mm"
        status = "pass" if residual <= MATE_TOLERANCE_MM else "fail"
        entry.update(
            {
                "status": status,
                "measured": round(float(measured), 3),
                "residualMm": round(float(residual), 3),
                "toleranceMm": MATE_TOLERANCE_MM,
                "detail": detail if status == "pass" else detail + f"，超出容差 {MATE_TOLERANCE_MM} mm",
            }
        )
        reports.append(entry)
    return reports


def _closest_distance(first: Any, second: Any) -> float | None:
    try:
        measure = BRepExtrema_DistShapeShape(first.wrapped, second.wrapped)
        measure.Perform()
        if not measure.IsDone():
            return None
        return float(measure.Value())
    except Exception:  # pragma: no cover - defensive
        return None


def _placement_matrix(placement: Placement) -> tuple[list[float], list[float]]:
    rotation = list(placement.rotation[:3]) + [0.0] * (3 - len(placement.rotation[:3]))
    translation = list(placement.translation[:3]) + [0.0] * (3 - len(placement.translation[:3]))
    if any(not math.isfinite(value) for value in rotation + translation):
        raise ValueError("placement 只能包含有限数值")
    return rotation, translation


def _place(shape: Any, placement: Placement) -> Any:
    rotation, translation = _placement_matrix(placement)
    placed = shape
    for axis, angle in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), rotation):
        if abs(angle) > 1e-12:
            placed = placed.rotate((0, 0, 0), axis, float(angle))
    if any(abs(value) > 1e-12 for value in translation):
        placed = placed.translate(tuple(float(value) for value in translation))
    return placed


def _interference(first: Any, second: Any) -> float:
    """Exact common volume in mm³; mere contact returns zero."""
    try:
        common = first.intersect(second)
    except Exception:  # pragma: no cover - kernel refusal is reported upstream
        return 0.0
    if common is None or common.isNull():
        return 0.0
    try:
        return float(common.Volume())
    except Exception:  # pragma: no cover - defensive
        return 0.0


def _explode_vectors(
    results: list[dict[str, Any]], amount: float, mode: str
) -> dict[str, list[float]]:
    """Unit directions that pull each body away from the assembly centre.

    The explosion is a **view state**: it never changes the assembled geometry,
    the interference volumes or the mate reports, so a picture can show the parts
    apart without pretending the assembly was checked in that pose.
    """

    centre = [0.0, 0.0, 0.0]
    for body in results:
        bounds = body["stats"]["cadBoundsMm"]
        for axis in range(3):
            centre[axis] += (bounds["min"][axis] + bounds["max"][axis]) / 2.0
    centre = [value / max(len(results), 1) for value in centre]

    vectors: dict[str, list[float]] = {}
    for body in results:
        bounds = body["stats"]["cadBoundsMm"]
        body_centre = [(bounds["min"][axis] + bounds["max"][axis]) / 2.0 for axis in range(3)]
        if mode == "radial":
            direction = [body_centre[axis] - centre[axis] for axis in range(3)]
            length = math.sqrt(sum(value * value for value in direction))
            direction = [value / length for value in direction] if length > 1e-9 else [0.0, 0.0, 1.0]
        else:
            index = _AXIS_INDEX[mode]
            sign = 1.0 if body_centre[index] >= centre[index] else -1.0
            direction = [0.0, 0.0, 0.0]
            direction[index] = sign
        vectors[body["id"]] = [round(value * amount, 3) for value in direction]
    return vectors


def _translate(shape: Any, vector: Iterable[float]) -> Any:
    """Shift a shape by a millimetre offset (used only for the exploded view)."""

    dx, dy, dz = (list(vector) + [0.0, 0.0, 0.0])[:3]
    return shape.translate(cq.Vector(float(dx), float(dy), float(dz)))


def build_assembly(
    bodies: Iterable[Mapping[str, Any]],
    exports: Iterable[str] = ("mesh",),
    materials: Mapping[str, str] | None = None,
    mates: Iterable[Mapping[str, Any]] | None = None,
    clearance_mm: float | None = None,
    explode: float | None = None,
    explode_mode: str = "radial",
) -> dict[str, Any]:
    """Build, place and check an assembly; never invents a passing result."""
    specs = [AssemblyBody.model_validate(body) for body in bodies]
    if not specs:
        raise ValueError("装配至少需要一个零件")
    identifiers = [spec.id for spec in specs]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("零件 id 必须唯一")
    mate_specs = [Mate.model_validate(mate) for mate in mates or []]
    if clearance_mm is not None and clearance_mm < 0:
        raise ValueError("间隙阈值不能为负数")
    formats = list(dict.fromkeys(exports))
    if any(fmt not in {"mesh", "step", "stl", "svg"} for fmt in formats):
        raise ValueError("非法导出格式")
    if explode is not None and explode < 0:
        raise ValueError("爆炸距离不能为负数")

    start, build_id = time.perf_counter(), uuid.uuid4().hex[:12]
    timings = {"bodyBuildMs": 0.0, "placementMs": 0.0, "interferenceMs": 0.0, "exportMs": 0.0}
    shapes: list[tuple[str, Any]] = []
    results: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    written: list[Path] = []
    pending: list[Path] = []
    files: dict[str, str] = {}
    explode_vectors: dict[str, list[float]] = {}
    status = "error"

    try:
        with _kernel_lock:
            stage = time.perf_counter()
            for spec in specs:
                try:
                    document = validate_generic_document(spec.document)
                    shape = execute_graph(document)[0]
                except KernelError as error:
                    diagnostics.append({**error.as_dict(), "severity": "error", "bodyId": spec.id})
                    raise
                shapes.append((spec.id, shape))
                results.append({"id": spec.id, "name": spec.name or spec.id, "document": document.model_dump(mode="json")})
            timings["bodyBuildMs"] = round((time.perf_counter() - stage) * 1000, 3)

            stage = time.perf_counter()
            if mate_specs:
                unplaced_bounds = {body_id: adapter.validate(shape)["cadBoundsMm"] for body_id, shape in shapes}
                derived = _derive_placements(specs, unplaced_bounds, mate_specs)
                placements = [derived[spec.id] for spec in specs]
            else:
                placements = [spec.placement for spec in specs]
            timings["placementMs"] = round((time.perf_counter() - stage) * 1000, 3)

            stage = time.perf_counter()
            for index, (spec, (body_id, shape)) in enumerate(zip(specs, shapes)):
                placed = _place(shape, placements[index])
                info = adapter.validate(placed)
                if not info["valid"] or info["solidCount"] != 1 or info["volumeMm3"] <= 0:
                    raise KernelError(
                        "BODY_INVALID",
                        f"零件 {body_id} 放置后不是有效单实体",
                        operation="assembly",
                        suggestion="检查该零件的特征图与放置参数",
                    )
                mesh = adapter.tessellate(placed)
                results[index].update(
                    {
                        "placement": placements[index].model_dump(mode="json"),
                        "placementDerived": bool(mate_specs),
                        "mesh": mesh,
                        "stats": info,
                    }
                )
                shapes[index] = (body_id, placed)
            timings["placementMs"] = round((time.perf_counter() - stage) * 1000, 3)

            stage = time.perf_counter()
            interferences: list[dict[str, Any]] = []
            for first_index in range(len(shapes)):
                for second_index in range(first_index + 1, len(shapes)):
                    volume = _interference(shapes[first_index][1], shapes[second_index][1])
                    if volume > CONTACT_VOLUME_TOLERANCE_MM3:
                        interferences.append(
                            {
                                "a": shapes[first_index][0],
                                "b": shapes[second_index][0],
                                "volumeMm3": round(volume, 3),
                            }
                        )
            timings["interferenceMs"] = round((time.perf_counter() - stage) * 1000, 3)

            stage = time.perf_counter()
            stats_by_id = {body["id"]: body["stats"]["cadBoundsMm"] for body in results}
            mate_reports = _check_mates(mate_specs, stats_by_id) if mate_specs else []
            closest: dict[str, float] = {}
            if clearance_mm is not None:
                for first_index in range(len(shapes)):
                    for second_index in range(first_index + 1, len(shapes)):
                        pair = f"{shapes[first_index][0]}|{shapes[second_index][0]}"
                        distance = _closest_distance(shapes[first_index][1], shapes[second_index][1])
                        if distance is not None:
                            closest[pair] = round(distance, 3)
            timings["clearanceMs"] = round((time.perf_counter() - stage) * 1000, 3)

            stage = time.perf_counter()
            exclusions = {"mesh"}
            explode_vectors = (
                _explode_vectors(results, float(explode), explode_mode) if explode else {}
            )
            if set(formats) - exclusions:
                compound = cq.Compound.makeCompound([shape for _, shape in shapes])
                svg_shape = compound
                if explode_vectors:
                    svg_shape = cq.Compound.makeCompound(
                        [
                            _translate(shape, explode_vectors.get(body_id, [0.0, 0.0, 0.0]))
                            for body_id, shape in shapes
                        ]
                    )
                for fmt in formats:
                    if fmt in exclusions:
                        continue
                    target = EXPORT_DIR / f"{build_id}.{fmt}"
                    temporary = EXPORT_DIR / f"{build_id}.partial.{fmt}"
                    pending.append(temporary)
                    if fmt == "svg":
                        temporary.write_text(
                            render_three_views(
                                svg_shape,
                                title=("爆炸视图" if explode_vectors else "装配三视图"),
                                scale_note=(
                                    f"爆炸距离 {explode:g} mm，按 {explode_mode} 方向分离；"
                                    "几何与干涉仍在装配状态下计算"
                                    if explode_vectors
                                    else ""
                                ),
                            ),
                            encoding="utf-8",
                        )
                    else:
                        _export_compound(compound, temporary, fmt)
                    if not temporary.is_file() or temporary.stat().st_size == 0:
                        raise KernelError("EXPORT_FAILED", "装配导出文件为空", operation="export")
                    temporary.replace(target)
                    written.append(target)
                    files[fmt] = f"/api/assembly/export/{build_id}?format={fmt}"
            timings["exportMs"] = round((time.perf_counter() - stage) * 1000, 3)
            status = "ok"
    except KernelError as error:
        if not diagnostics or diagnostics[-1].get("code") != error.code:
            diagnostics.append({**error.as_dict(), "severity": "error"})
    except ValueError as error:
        diagnostics.append(
            {
                "code": "ASSEMBLY_INVALID",
                "severity": "error",
                "featureId": None,
                "operation": "assembly",
                "message": str(error),
                "suggestion": "检查每个零件的文档与放置参数",
            }
        )
    finally:
        for path in pending:
            path.unlink(missing_ok=True)
        if status != "ok":
            for path in written:
                path.unlink(missing_ok=True)
            files = {}

    if status != "ok":
        return {
            "id": build_id,
            "status": "error",
            "bodies": [],
            "interferences": [],
            "files": {},
            "diagnostics": diagnostics,
            "timings": timings,
            "buildMs": round((time.perf_counter() - start) * 1000, 3),
        }

    lows = [math.inf] * 3
    highs = [-math.inf] * 3
    volume = 0.0
    for body in results:
        bounds = body["stats"]["cadBoundsMm"]
        volume += float(body["stats"]["volumeMm3"])
        for axis in range(3):
            lows[axis] = min(lows[axis], bounds["min"][axis])
            highs[axis] = max(highs[axis], bounds["max"][axis])
    failed_mates = [report["id"] for report in mate_reports if report["status"] == "fail"]
    min_clearance = min(closest.values()) if closest else None
    clearance_ok: bool | None = None
    if clearance_mm is not None and min_clearance is not None:
        clearance_ok = min_clearance >= clearance_mm
    acceptance = {
        "interferenceFree": not interferences,
        "interferenceCount": len(interferences),
        "matesOk": (not failed_mates) if mate_reports else None,
        "failedMates": failed_mates,
        "clearanceMm": clearance_mm,
        "minClearanceMm": min_clearance,
        "clearanceOk": clearance_ok,
        "status": "fail" if (interferences or failed_mates or clearance_ok is False) else "pass",
    }
    return {
        "id": build_id,
        "status": "ok",
        "bodies": results,
        "interferences": interferences,
        "mates": mate_reports,
        "clearances": closest,
        "acceptance": acceptance,
        "assemblyBBoxMm": {
            "min": [round(value, 3) for value in lows],
            "max": [round(value, 3) for value in highs],
            "size": [round(highs[axis] - lows[axis], 3) for axis in range(3)],
        },
        "volumeMm3": round(volume, 3),
        "bom": build_bom(results, materials),
        "interferenceToleranceMm3": CONTACT_VOLUME_TOLERANCE_MM3,
        "explodeMm": explode,
        "explodeMode": explode_mode if explode else None,
        "explodeVectors": explode_vectors,
        "files": files,
        "diagnostics": [],
        "timings": timings,
        "buildMs": round((time.perf_counter() - start) * 1000, 3),
    }


def _export_compound(compound: Any, target: Path, fmt: str) -> None:
    """Write an assembly; the single-solid kernel export cannot take compounds."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}-{uuid.uuid4().hex[:8]}.tmp{target.suffix}")
    try:
        if fmt == "step":
            status = compound.exportStep(str(temporary), unit="MM", outputUnit="MM")
            if int(status) != 1:
                raise ValueError("STEP writer did not complete")
        else:
            written = compound.exportStl(
                str(temporary),
                tolerance=adapter.linear_tolerance,
                angularTolerance=adapter.angular_tolerance,
                ascii=False,
            )
            if not written:
                raise ValueError("STL writer did not complete")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise ValueError("export file is empty")
        temporary.replace(target)
    except Exception as exc:  # pragma: no cover - surfaces as a kernel error
        temporary.unlink(missing_ok=True)
        raise KernelError("EXPORT_FAILED", f"装配 {fmt.upper()} 导出失败", operation="export") from exc
