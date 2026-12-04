"""Dimensional and topological acceptance checks for built geometry.

Adapted from the inspection-and-validation discipline used by the text-to-cad
skills: measure the artifact that was actually built, compare it with the
dimensions the document asked for, and report a check that could not be
measured as ``unverified`` instead of quietly passing it.

The checks are pure functions over a built ``cq.Shape`` and the generic
document that produced it, so they can run in the kernel adapter, in the
generative engine, in the repair loop, or in a standalone ``checks/`` script.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

ENVELOPE_TOLERANCE_MM = 0.01
DIAMETER_TOLERANCE_MM = 0.01
POSITION_TOLERANCE_MM = 0.05
WALL_TOLERANCE_MM = 0.05
MAX_WALL_FACE_PAIRS = 600

PASS = "pass"
FAIL = "fail"
UNVERIFIED = "unverified"

_PRIMITIVES = {"box", "cylinder", "polygon_extrude", "loft"}
_MOVERS = {"transform"}
_TOOLS = {"cut", "intersect"}


@dataclass(slots=True)
class Check:
    """One measured acceptance decision about the built solid."""

    id: str
    label: str
    status: str
    detail: str
    expected: Any = None
    measured: Any = None
    unit: str = "mm"
    tolerance: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "detail": self.detail,
            "expected": self.expected,
            "measured": self.measured,
            "unit": self.unit,
            "tolerance": self.tolerance,
        }


def verify(
    document: Mapping[str, Any],
    shape: Any,
    *,
    known_valid: bool | None = None,
    multi_body: bool = False,
) -> dict[str, Any]:
    """Measure ``shape`` against ``document`` and return a check report.

    Never raises for a measurable shape: an unexpected measurement failure is
    reported as ``unverified`` so a build cannot be blocked by the auditor.

    ``known_valid`` lets a caller reuse a validity result it already has
    (``KernelAdapter.validate`` runs the same expensive ``BRepCheck`` pass).
    """

    features = _features(document)
    parameters = document.get("parameters") or {}
    checks: list[Check] = []
    measurements: dict[str, Any] = {}

    reachable = _reachable_ids(features, document.get("outputId"))
    subtractive = _subtractive_ids(features, reachable)

    solid = _check_solid(shape, checks, measurements, known_valid=known_valid, multi_body=multi_body)
    if solid is not None:
        _check_envelope(features, parameters, reachable, subtractive, solid, checks, measurements, multi_body=multi_body)
        _check_holes(features, parameters, reachable, solid, checks, measurements)
        _check_hole_positions(features, parameters, reachable, solid, checks, measurements)
        _check_wall(features, parameters, reachable, solid, checks, measurements)
        _check_free_edges(solid, checks, measurements)

    failed = sum(1 for c in checks if c.status == FAIL)
    unverified = sum(1 for c in checks if c.status == UNVERIFIED)
    return {
        "status": "issues" if failed else "pass",
        "passed": len(checks) - failed - unverified,
        "failed": failed,
        "unverified": unverified,
        "checks": [c.as_dict() for c in checks],
        "measurements": measurements,
    }


def _features(document: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    features: dict[str, Mapping[str, Any]] = {}
    for feature in document.get("features") or []:
        fid = feature.get("id")
        if isinstance(fid, str):
            features[fid] = feature
    return features


def _reachable_ids(
    features: Mapping[str, Mapping[str, Any]], output_id: Any
) -> set[str]:
    """Feature ids that actually contribute to the output."""

    root = output_id if isinstance(output_id, str) else None
    if root not in features:
        root = next(reversed(features), None)
    seen: set[str] = set()
    stack = [root] if root else []
    while stack:
        fid = stack.pop()
        if fid in seen or fid not in features:
            continue
        seen.add(fid)
        stack.extend(_children(features[fid]))
    return seen


def _subtractive_ids(
    features: Mapping[str, Mapping[str, Any]], reachable: set[str]
) -> set[str]:
    """Ids on the tool side of a cut/intersect: they remove material."""

    tools: set[str] = set()
    stack = [fid for fid in reachable if features[fid].get("op") in _TOOLS]
    while stack:
        fid = stack.pop()
        feature = features[fid]
        children = _children(feature)
        if feature.get("op") in _TOOLS:
            children = children[1:]
        for child in children:
            if child in tools or child not in features:
                continue
            tools.add(child)
            stack.append(child)
    return tools


def _number(value: Any, parameters: Mapping[str, Any]) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("$"):
            return _number(parameters.get(text[1:]), parameters)
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _point(value: Any, parameters: Mapping[str, Any]) -> tuple[float, float, float] | None:
    if not isinstance(value, (list, tuple)):
        return None
    values = [_number(item, parameters) for item in value]
    if len(values) < 3 or any(item is None for item in values):
        return None
    return (float(values[0]), float(values[1]), float(values[2]))  # type: ignore[arg-type]


def _parameter(feature: Mapping[str, Any], key: str, parameters: Mapping[str, Any]) -> float | None:
    params = feature.get("params") or {}
    return _number(params.get(key), parameters)


def _children(feature: Mapping[str, Any]) -> list[str]:
    return [fid for fid in feature.get("inputs") or [] if isinstance(fid, str)]


def _leaves(
    features: Mapping[str, Mapping[str, Any]],
    fid: str,
    multipliers: Iterable[int] = (1,),
) -> list[tuple[Mapping[str, Any], int]]:
    """Expand a feature into primitive leaves, carrying pattern multipliers."""

    feature = features.get(fid)
    if feature is None:
        return []
    op = feature.get("op")
    base = 1
    for item in multipliers:
        base *= max(1, int(item))
    if op in _PRIMITIVES:
        return [(feature, base)]
    if op in {"linear_pattern", "circular_pattern"}:
        count = feature.get("params", {}).get("count")
        count = int(count) if isinstance(count, (int, float)) and count > 0 else 1
        leaves: list[tuple[Mapping[str, Any], int]] = []
        for child in _children(feature):
            leaves.extend(_leaves(features, child, [base * count]))
        return leaves
    if op in {"union", "cut", "intersect", "fillet", "chamfer", "shell"}:
        leaves = []
        for index, child in enumerate(_children(feature)):
            if op in _TOOLS and index > 0:
                continue
            leaves.extend(_leaves(features, child, [base]))
        return leaves
    return []


def _tool_leaves(
    features: Mapping[str, Mapping[str, Any]], fid: str
) -> list[tuple[Mapping[str, Any], int]]:
    feature = features.get(fid)
    if feature is None:
        return []
    op = feature.get("op")
    base = 1
    if op in {"linear_pattern", "circular_pattern"}:
        count = feature.get("params", {}).get("count")
        base = int(count) if isinstance(count, (int, float)) and count > 0 else 1
    if op in _PRIMITIVES or op in {"union", "fillet", "chamfer", "shell"}:
        return _leaves(features, fid, [base])
    if op in {"linear_pattern", "circular_pattern"}:
        leaves: list[tuple[Mapping[str, Any], int]] = []
        for child in _children(feature):
            for leaf, count in _tool_leaves(features, child):
                leaves.append((leaf, count * base))
        return leaves
    return _leaves(features, fid)


def _primitive_bounds(
    feature: Mapping[str, Any], parameters: Mapping[str, Any]
) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    op = feature.get("op")
    position = _point((feature.get("params") or {}).get("position"), parameters) or (0.0, 0.0, 0.0)
    px, py, pz = position
    if op == "box":
        width = _parameter(feature, "width", parameters)
        depth = _parameter(feature, "depth", parameters)
        height = _parameter(feature, "height", parameters)
        if None in (width, depth, height):
            return None
        return (
            (px - width / 2, py - depth / 2, pz),
            (px + width / 2, py + depth / 2, pz + height),  # type: ignore[operator]
        )
    if op == "cylinder":
        diameter = _parameter(feature, "diameter", parameters)
        height = _parameter(feature, "height", parameters)
        if diameter is None or height is None:
            return None
        radius = diameter / 2
        axis = str((feature.get("params") or {}).get("axis") or "Z").upper()
        if axis == "X":
            return ((px, py - radius, pz - radius), (px + height, py + radius, pz + radius))
        if axis == "Y":
            return ((px - radius, py, pz - radius), (px + radius, py + height, pz + radius))
        return ((px - radius, py - radius, pz), (px + radius, py + radius, pz + height))
    if op == "polygon_extrude":
        height = _parameter(feature, "height", parameters)
        points = (feature.get("params") or {}).get("points")
        if height is None or not isinstance(points, list):
            return None
        xs, ys = [], []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                return None
            x = _number(point[0], parameters)
            y = _number(point[1], parameters)
            if x is None or y is None:
                return None
            xs.append(x + px)
            ys.append(y + py)
        if not xs:
            return None
        return ((min(xs), min(ys), pz), (max(xs), max(ys), pz + height))
    if op == "loft":
        sections = (feature.get("params") or {}).get("sections")
        levels = (feature.get("params") or {}).get("levels")
        if not isinstance(sections, list) or not isinstance(levels, list) or not sections or not levels:
            return None
        xs, ys, zs = [], [], []
        for section, level in zip(sections, levels):
            z = _number(level, parameters)
            if z is None or not isinstance(section, list):
                return None
            zs.append(z + pz)
            for point in section:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    return None
                x = _number(point[0], parameters)
                y = _number(point[1], parameters)
                if x is None or y is None:
                    return None
                xs.append(x + px)
                ys.append(y + py)
        if not xs or not zs:
            return None
        return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))
    return None


def _nominal_envelope(
    features: Mapping[str, Mapping[str, Any]],
    parameters: Mapping[str, Any],
    reachable: set[str],
    subtractive: set[str],
) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    tool_ids = subtractive
    lows = [math.inf, math.inf, math.inf]
    highs = [-math.inf, -math.inf, -math.inf]
    found = False
    for fid in reachable:
        feature = features.get(fid)
        if feature is None or fid in tool_ids or feature.get("suppressed"):
            continue
        if feature.get("op") in _MOVERS:
            return None
        for leaf, _count in _leaves(features, fid):
            bounds = _primitive_bounds(leaf, parameters)
            if bounds is None:
                return None
            low, high = bounds
            for axis in range(3):
                lows[axis] = min(lows[axis], low[axis])
                highs[axis] = max(highs[axis], high[axis])
            found = True
    if not found or any(math.isinf(value) for value in lows):
        return None
    return ((lows[0], lows[1], lows[2]), (highs[0], highs[1], highs[2]))


def _check_solid(
    shape: Any,
    checks: list[Check],
    measurements: dict[str, Any],
    *,
    known_valid: bool | None = None,
    multi_body: bool = False,
) -> Any:
    try:
        valid = bool(shape.isValid()) if known_valid is None else bool(known_valid)
        measurements["validReused"] = known_valid is not None
        solids = shape.Solids()
        volume = float(shape.Volume())
        bbox = shape.BoundingBox()
    except Exception as error:  # pragma: no cover - defensive
        checks.append(Check("solid", "实体有效性", UNVERIFIED, f"无法测量：{error}"))
        return None
    measurements["valid"] = valid
    measurements["solidCount"] = len(solids)
    measurements["volumeMm3"] = round(volume, 3)
    measurements["bboxMm"] = {
        "x": round(bbox.xlen, 3),
        "y": round(bbox.ylen, 3),
        "z": round(bbox.zlen, 3),
    }
    measurements["cadBoundsMm"] = {
        "min": [round(bbox.xmin, 3), round(bbox.ymin, 3), round(bbox.zmin, 3)],
        "max": [round(bbox.xmax, 3), round(bbox.ymax, 3), round(bbox.zmax, 3)],
    }
    ok = valid and volume > 0 and (len(solids) == 1 or multi_body)
    if multi_body and len(solids) > 1:
        label = "有效多实体（概念/装配）"
        expected = "valid=true, solids>=1, volume>0"
        detail = f"valid={valid} solids={len(solids)}（装配式概念模型）volume={volume:.1f} mm³"
    else:
        label = "有效单实体"
        expected = "valid=true, solids=1, volume>0"
        detail = f"valid={valid} solids={len(solids)} volume={volume:.1f} mm³"
    checks.append(
        Check(
            "solid",
            label,
            PASS if ok else FAIL,
            detail,
            expected=expected,
            measured=f"valid={valid}, solids={len(solids)}, volume={volume:.1f}",
        )
    )
    return shape if ok or valid else None


def _check_envelope(
    features: Mapping[str, Mapping[str, Any]],
    parameters: Mapping[str, Any],
    reachable: set[str],
    subtractive: set[str],
    shape: Any,
    checks: list[Check],
    measurements: dict[str, Any],
    *,
    multi_body: bool = False,
) -> None:
    nominal = _nominal_envelope(features, parameters, reachable, subtractive)
    bbox = shape.BoundingBox()
    if nominal is None:
        checks.append(
            Check(
                "envelope",
                "包络尺寸",
                UNVERIFIED,
                "文档含变换或非基元几何，无法由特征推导标称包络；请提供期望尺寸后复测",
            )
        )
        return
    low, high = nominal
    measured = (bbox.xmin, bbox.ymin, bbox.zmin, bbox.xmax, bbox.ymax, bbox.zmax)
    expected = (low[0], low[1], low[2], high[0], high[1], high[2])
    oversize = [
        axis
        for axis, (got_min, got_max, want_min, want_max) in zip(
            "xyz", [(measured[0], measured[3], low[0], high[0]),
                    (measured[1], measured[4], low[1], high[1]),
                    (measured[2], measured[5], low[2], high[2])]
        )
        if got_min < want_min - ENVELOPE_TOLERANCE_MM or got_max > want_max + ENVELOPE_TOLERANCE_MM
    ]
    undersize = [
        axis
        for axis, (got_min, got_max, want_min, want_max) in zip(
            "xyz", [(measured[0], measured[3], low[0], high[0]),
                    (measured[1], measured[4], low[1], high[1]),
                    (measured[2], measured[5], low[2], high[2])]
        )
        if got_min > want_min + ENVELOPE_TOLERANCE_MM or got_max < want_max - ENVELOPE_TOLERANCE_MM
    ]
    measurements["nominalEnvelopeMm"] = {
        "min": [round(v, 3) for v in low],
        "max": [round(v, 3) for v in high],
    }
    detail = "实测包络与标称包络一致（容差 ±%.2f mm）" % ENVELOPE_TOLERANCE_MM
    status = PASS
    lofted = any(features[fid].get("op") in {"loft", "sweep", "offset"} for fid in reachable)
    if oversize and multi_body:
        status = UNVERIFIED
        detail = (
            f"多实体概念模型超出截面包络的轴：{','.join(oversize)}；"
            "装配式外形由多个实体组合，标称包络只对单件有意义"
        )
    elif oversize and lofted:
        # A spline loft can bulge past the sections it interpolates, a mitered
        # sweep extends past the path polyline at each elbow, and an offset grows
        # every face outward, so a computed section envelope is only approximate.
        status = UNVERIFIED
        detail = (
            f"实体超出截面包络的轴：{','.join(oversize)}；文档含放样/扫掠/偏置（loft/sweep/offset），"
            "曲面外插、拐角斜接与偏置都会超出标称包络，只能算近似，需按期望尺寸人工确认"
        )
    elif oversize:
        status = FAIL
        detail = f"实体超出标称包络的轴：{','.join(oversize)}（切除不能增加材料）"
    elif undersize:
        status = UNVERIFIED
        detail = (
            f"实体小于标称包络的轴：{','.join(undersize)}；切除可导致收缩，"
            "请核对期望外形尺寸"
        )
    checks.append(
        Check(
            "envelope",
            "包络尺寸",
            status,
            detail,
            expected={"min": list(expected[:3]), "max": list(expected[3:])},
            measured={"min": list(measured[:3]), "max": list(measured[3:])},
            tolerance=ENVELOPE_TOLERANCE_MM,
        )
    )


def _check_holes(
    features: Mapping[str, Mapping[str, Any]],
    parameters: Mapping[str, Any],
    reachable: set[str],
    shape: Any,
    checks: list[Check],
    measurements: dict[str, Any],
) -> None:
    nominal: dict[float, int] = {}
    for fid in reachable:
        feature = features[fid]
        if feature.get("op") not in _TOOLS:
            continue
        for child in _children(feature)[1:]:
            for leaf, count in _tool_leaves(features, child):
                if leaf.get("op") != "cylinder":
                    continue
                diameter = _parameter(leaf, "diameter", parameters)
                if diameter is None or diameter <= 0:
                    continue
                key = round(diameter, 3)
                nominal[key] = nominal.get(key, 0) + count
    radii: dict[float, int] = {}
    arcs = 0
    for edge in shape.Edges():
        try:
            if edge.geomType() != "CIRCLE":
                continue
            radius = round(float(edge.radius()), 3)
            # Only a closed circle bounds a hole; a cylinder that trims an outline
            # leaves open arcs behind and is not a hole at all.
            if not edge.IsClosed():
                arcs += 1
                continue
        except Exception:  # pragma: no cover - defensive
            continue
        radii[radius] = radii.get(radius, 0) + 1
    if arcs:
        measurements["openCircularArcs"] = arcs
    measurements["circleRadii"] = {f"{key:.3f}": value for key, value in sorted(radii.items())}
    if not nominal:
        checks.append(
            Check("holes", "孔径与数量", UNVERIFIED, "文档没有圆柱切除，未定义孔")
        )
        return
    missing: list[dict[str, Any]] = []
    for diameter, count in sorted(nominal.items()):
        radius = round(diameter / 2, 3)
        found = next(
            (
                total
                for key, total in radii.items()
                if abs(key - radius) <= DIAMETER_TOLERANCE_MM / 2
            ),
            0,
        )
        if found < count:
            missing.append({"diameterMm": diameter, "required": count, "found": found})
    unmatched = [
        round(key * 2, 3)
        for key in radii
        if not any(abs(key - round(d / 2, 3)) <= DIAMETER_TOLERANCE_MM / 2 for d in nominal)
    ]
    status = FAIL if missing else PASS
    if missing and not radii:
        # Nothing on the solid bounds a hole: the cylinders only trimmed the
        # outline, so a diameter verdict would be invented rather than measured.
        checks.append(
            Check(
                "holes",
                "孔径与数量",
                UNVERIFIED,
                f"{sum(item['required'] for item in missing)} 处标称圆柱切除没有留下闭合圆边"
                f"（实体上有 {arcs} 条开口圆弧），判断为缺口/切边而非孔，孔径未测",
                expected={f"Ø{diameter:g} mm": count for diameter, count in sorted(nominal.items())},
                measured={},
                tolerance=DIAMETER_TOLERANCE_MM,
            )
        )
        return
    if missing:
        detail = "孔径/孔数不符：" + "; ".join(
            f"Ø{item['diameterMm']:g} 需要 {item['required']} 处，实测圆形边仅 {item['found']} 条"
            for item in missing
        )
    else:
        detail = "全部标称孔均能在实体上找到对应圆形边"
    if unmatched:
        detail += f"；另有未声明的圆边直径 {sorted(unmatched)}，请确认是否特征/圆角"
    checks.append(
        Check(
            "holes",
            "孔径与数量",
            status,
            detail,
            expected={f"Ø{diameter:g} mm": count for diameter, count in sorted(nominal.items())},
            measured={f"Ø{key * 2:g} mm": value for key, value in sorted(radii.items())},
            tolerance=DIAMETER_TOLERANCE_MM,
        )
    )


def _cylinder_instances(
    features: Mapping[str, Mapping[str, Any]],
    parameters: Mapping[str, Any],
    fid: str,
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
    depth: int = 0,
) -> list[tuple[float, tuple[float, float, float]]] | None:
    """Expand a tool subtree into (diameter, centre) hole instances.

    Returns ``None`` when the subtree uses a placement this module cannot
    reproduce, so the position check reports ``unverified`` instead of guessing.
    """

    if depth > 12:
        return None
    feature = features.get(fid)
    if feature is None:
        return None
    op = feature.get("op")
    params = feature.get("params") or {}
    if op == "cylinder":
        diameter = _number(params.get("diameter"), parameters)
        if diameter is None or diameter <= 0:
            return []
        position = _point(params.get("position"), parameters) or (0.0, 0.0, 0.0)
        return [
            (
                diameter,
                (
                    position[0] + offset[0],
                    position[1] + offset[1],
                    position[2] + offset[2],
                ),
            )
        ]
    if op == "linear_pattern":
        count = params.get("count")
        count = int(count) if isinstance(count, (int, float)) and count > 1 else 1
        step = _point(params.get("step"), parameters) or (0.0, 0.0, 0.0)
        instances: list[tuple[float, tuple[float, float, float]]] = []
        for child in _children(feature):
            for index in range(count):
                part = _cylinder_instances(
                    features,
                    parameters,
                    child,
                    (
                        offset[0] + step[0] * index,
                        offset[1] + step[1] * index,
                        offset[2] + step[2] * index,
                    ),
                    depth + 1,
                )
                if part is None:
                    return None
                instances.extend(part)
        return instances
    if op == "union":
        instances = []
        for child in _children(feature):
            part = _cylinder_instances(features, parameters, child, offset, depth + 1)
            if part is None:
                return None
            instances.extend(part)
        return instances
    if op in {"circular_pattern", "transform", "external_thread", "revolve_profile"}:
        return None
    return []


def _check_hole_positions(
    features: Mapping[str, Mapping[str, Any]],
    parameters: Mapping[str, Any],
    reachable: set[str],
    shape: Any,
    checks: list[Check],
    measurements: dict[str, Any],
) -> None:
    instances: list[tuple[float, tuple[float, float, float]]] = []
    supported = True
    for fid in reachable:
        feature = features[fid]
        if feature.get("op") not in _TOOLS:
            continue
        for child in _children(feature)[1:]:
            part = _cylinder_instances(features, parameters, child)
            if part is None:
                supported = False
                continue
            instances.extend(part)
    if not instances:
        detail = (
            "文档没有圆柱切除，未定义孔位"
            if supported
            else "切除工具含变换或圆形阵列，未复现标称孔位"
        )
        checks.append(Check("holePositions", "孔位", UNVERIFIED, detail))
        return
    if not supported:
        checks.append(
            Check(
                "holePositions",
                "孔位",
                UNVERIFIED,
                "部分切除工具含变换或圆形阵列，未复现全部标称孔位",
            )
        )
        return
    circles: list[tuple[float, tuple[float, float]]] = []
    for edge in shape.Edges():
        try:
            if edge.geomType() != "CIRCLE" or not edge.IsClosed():
                continue
            centre = edge.arcCenter()
            circles.append((float(edge.radius()), (float(centre.x), float(centre.y))))
        except Exception:  # pragma: no cover - defensive
            continue
    matched = 0
    missing: list[dict[str, Any]] = []
    for diameter, centre in instances:
        radius = diameter / 2
        found = any(
            abs(found_radius - radius) <= DIAMETER_TOLERANCE_MM / 2
            and math.dist(found_centre, (centre[0], centre[1])) <= POSITION_TOLERANCE_MM
            for found_radius, found_centre in circles
        )
        if found:
            matched += 1
        else:
            missing.append(
                {
                    "diameterMm": round(diameter, 3),
                    "center": [round(centre[0], 3), round(centre[1], 3)],
                }
            )
    measurements["holePositions"] = {"expected": len(instances), "matched": matched}
    # A cylinder that trims an outline (a notch, a slot that opens to the side,
    # a U-shape) leaves no circular edge and is not a hole. Only call it a
    # position mismatch when a circle of the same diameter exists somewhere else;
    # otherwise the feature is simply not measurable as a hole.
    absent: list[dict[str, Any]] = []
    wrong: list[dict[str, Any]] = []
    for item in missing:
        radius = item["diameterMm"] / 2
        if any(abs(found_radius - radius) <= DIAMETER_TOLERANCE_MM / 2 for found_radius, _ in circles):
            wrong.append(item)
        else:
            absent.append(item)
    if wrong:
        detail = "孔位不符：" + "; ".join(
            f"Ø{item['diameterMm']:g} @({item['center'][0]:g},{item['center'][1]:g}) 未找到对应圆边"
            for item in wrong[:6]
        )
        if len(wrong) > 6:
            detail += f" 等 {len(wrong)} 处"
        status = FAIL
    elif absent:
        detail = (
            f"{len(absent)} 处标称圆柱切除在实体上没有对应圆形边（可能是开口切除/缺口而非孔），"
            "孔位未测"
        )
        status = UNVERIFIED
    else:
        detail = f"{matched} 个标称孔的孔径与位置均一致"
        status = PASS
    checks.append(
        Check(
            "holePositions",
            "孔位",
            status,
            detail,
            expected=len(instances),
            measured=matched,
            unit="处",
            tolerance=POSITION_TOLERANCE_MM,
        )
    )


def _check_wall(
    features: Mapping[str, Mapping[str, Any]],
    parameters: Mapping[str, Any],
    reachable: set[str],
    shape: Any,
    checks: list[Check],
    measurements: dict[str, Any],
) -> None:
    expected: float | None = None
    for fid in reachable:
        feature = features[fid]
        if feature.get("op") == "shell":
            expected = _parameter(feature, "thickness", parameters)
            break
    if expected is None:
        checks.append(
            Check(
                "wall",
                "壁厚/最小间距",
                UNVERIFIED,
                "文档未声明壁厚，未做面间距测量；如需复核请显式给出壁厚",
            )
        )
        return
    measured = _min_parallel_gap(shape)
    measurements["minParallelGapMm"] = None if measured is None else round(measured, 3)
    if measured is None:
        checks.append(
            Check(
                "wall",
                "壁厚/最小间距",
                UNVERIFIED,
                "面数过多或没有平行相对面，未测最小壁厚",
                expected=expected,
            )
        )
        return
    if measured < expected - WALL_TOLERANCE_MM:
        checks.append(
            Check(
                "wall",
                "壁厚/最小间距",
                FAIL,
                f"实测最小平行面间距 {measured:.2f} mm 小于声明壁厚 {expected:g} mm",
                expected=expected,
                measured=round(measured, 3),
                tolerance=WALL_TOLERANCE_MM,
            )
        )
        return
    status = PASS if measured <= expected + WALL_TOLERANCE_MM else UNVERIFIED
    detail = (
        f"最小平行面间距 {measured:.2f} mm 与声明壁厚 {expected:g} mm 一致"
        if status == PASS
        else f"最小平行面间距 {measured:.2f} mm 大于声明壁厚 {expected:g} mm，未定位到壳体最薄处"
    )
    checks.append(
        Check(
            "wall",
            "壁厚/最小间距",
            status,
            detail,
            expected=expected,
            measured=round(measured, 3),
            tolerance=WALL_TOLERANCE_MM,
        )
    )


def _min_parallel_gap(shape: Any) -> float | None:
    try:
        faces = list(shape.Faces())
    except Exception:  # pragma: no cover - defensive
        return None
    planar = []
    for face in faces:
        try:
            if face.geomType() != "PLANE":
                continue
            planar.append((face, face.normalAt()))
        except Exception:  # pragma: no cover - defensive
            continue
    if len(planar) < 2 or len(planar) * (len(planar) - 1) // 2 > MAX_WALL_FACE_PAIRS:
        return None
    best: float | None = None
    for index, (first, first_normal) in enumerate(planar):
        for second, second_normal in planar[index + 1:]:
            dot = first_normal.dot(second_normal)
            if dot > -0.999:
                continue
            try:
                distance = BRepExtrema_DistShapeShape(first.wrapped, second.wrapped)
                distance.Perform()
                if not distance.IsDone():
                    continue
                value = float(distance.Value())
            except Exception:  # pragma: no cover - defensive
                continue
            if value <= 1e-6:
                continue
            if best is None or value < best:
                best = value
    return best


def _check_free_edges(shape: Any, checks: list[Check], measurements: dict[str, Any]) -> None:
    count = free_edge_count(shape)
    measurements["freeEdges"] = count
    checks.append(
        Check(
            "topology",
            "拓扑闭合",
            PASS if count == 0 else FAIL,
            "无自由边，实体闭合" if count == 0 else f"存在 {count} 条自由边，实体未闭合",
            expected=0,
            measured=count,
            unit="条",
        )
    )


def free_edge_count(shape: Any) -> int:
    """Count edges that bound fewer than two faces."""

    try:
        mapping = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, mapping)
        count = 0
        for index in range(1, mapping.Extent() + 1):
            ancestors = mapping.FindFromIndex(index)
            try:
                size = len(list(ancestors))
            except TypeError:  # pragma: no cover - older OCP bindings
                size = ancestors.Size()
            if size < 2:
                count += 1
        return count
    except Exception:  # pragma: no cover - defensive
        return -1


def hole_instances(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Declared cylindrical cuts as ``{diameterMm, x, y}``, de-duplicated.

    Used by the drawing sheet, which needs the same nominal holes the position
    check measures against; an unreadable placement is skipped, not guessed.
    """

    features = _features(document)
    reachable = _reachable_ids(features, document.get("outputId"))
    parameters = document.get("parameters") or {}
    seen: set[tuple[float, float, float]] = set()
    holes: list[dict[str, Any]] = []
    for fid in reachable:
        feature = features[fid]
        if feature.get("op") not in _TOOLS:
            continue
        for child in _children(feature)[1:]:
            part = _cylinder_instances(features, parameters, child)
            if part is None:
                continue
            for diameter, centre in part:
                key = (round(diameter, 3), round(centre[0], 3), round(centre[1], 3))
                if key in seen:
                    continue
                seen.add(key)
                holes.append({"diameterMm": round(diameter, 3), "x": round(centre[0], 3), "y": round(centre[1], 3)})
    return holes


def summarize(report: Mapping[str, Any]) -> str:
    """One-line human summary of a report."""

    if report.get("status") == "pass":
        base = f"尺寸与拓扑检查通过（{report.get('passed')} 项）"
    else:
        base = f"发现 {report.get('failed')} 项不符"
    unverified = report.get("unverified") or 0
    if unverified:
        base += f"，{unverified} 项未测"
    return base
