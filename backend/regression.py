"""Before/after comparison for repairs.

A repair loop is only trustworthy if it can show what it *did not* change. This
module snapshots the numbers that a user already accepted and re-measures them
after a repair, so "it built" never quietly becomes "it built something else".
"""

from __future__ import annotations

from typing import Any, Mapping

VOLUME_TOLERANCE_PCT = 1.0
BBOX_TOLERANCE_MM = 0.05


def snapshot(result: Mapping[str, Any]) -> dict[str, Any]:
    """Extract comparable measurements from a build result."""

    stats = result.get("stats") or {}
    report = result.get("dimensionChecks") or {}
    measurements = report.get("measurements") or {}
    holes = measurements.get("circleRadii") or {}
    return {
        "status": result.get("status"),
        "volumeMm3": stats.get("volumeMm3") or measurements.get("volumeMm3"),
        "bboxMm": stats.get("bboxMm") or measurements.get("bboxMm"),
        "solidCount": stats.get("solidCount") or measurements.get("solidCount"),
        "freeEdges": measurements.get("freeEdges"),
        "holeDiameters": {str(key): value for key, value in holes.items()} if holes else None,
    }


def _change(
    identifier: str,
    label: str,
    before: Any,
    after: Any,
    *,
    status: str,
    delta: Any = None,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "label": label,
        "before": before,
        "after": after,
        "delta": delta,
        "status": status,
    }


def _relative_change(before: float, after: float) -> float:
    if abs(before) < 1e-12:
        return 0.0 if abs(after) < 1e-12 else float("inf")
    return (after - before) / before * 100.0


def compare_invariants(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    volume_tolerance_pct: float = VOLUME_TOLERANCE_PCT,
    bbox_tolerance_mm: float = BBOX_TOLERANCE_MM,
) -> dict[str, Any]:
    """Compare two snapshots and report which measurements moved.

    ``status`` is ``kept`` when every measurable invariant held, ``changed`` when
    at least one moved beyond tolerance, and ``unknown`` when the two snapshots do
    not share enough numbers to compare (for example one build failed).
    """

    changes: list[dict[str, Any]] = []
    comparable = 0

    before_volume = before.get("volumeMm3")
    after_volume = after.get("volumeMm3")
    if isinstance(before_volume, (int, float)) and isinstance(after_volume, (int, float)):
        comparable += 1
        percent = _relative_change(float(before_volume), float(after_volume))
        ok = abs(percent) <= volume_tolerance_pct
        changes.append(
            _change(
                "volumeMm3",
                "体积",
                round(float(before_volume), 3),
                round(float(after_volume), 3),
                status="kept" if ok else "changed",
                delta=f"{percent:+.2f}%",
            )
        )

    before_bbox = before.get("bboxMm") or {}
    after_bbox = after.get("bboxMm") or {}
    for axis in ("x", "y", "z"):
        old = before_bbox.get(axis)
        new = after_bbox.get(axis)
        if not isinstance(old, (int, float)) or not isinstance(new, (int, float)):
            continue
        comparable += 1
        moved = abs(float(new) - float(old))
        ok = moved <= bbox_tolerance_mm
        changes.append(
            _change(
                f"bboxMm.{axis}",
                f"包络 {axis}",
                round(float(old), 3),
                round(float(new), 3),
                status="kept" if ok else "changed",
                delta=f"{moved:+.3f} mm",
            )
        )

    before_solids = before.get("solidCount")
    after_solids = after.get("solidCount")
    if isinstance(before_solids, int) and isinstance(after_solids, int):
        comparable += 1
        changes.append(
            _change(
                "solidCount",
                "实体数",
                before_solids,
                after_solids,
                status="kept" if before_solids == after_solids else "changed",
                delta=after_solids - before_solids,
            )
        )

    before_edges = before.get("freeEdges")
    after_edges = after.get("freeEdges")
    if isinstance(before_edges, int) and isinstance(after_edges, int):
        comparable += 1
        changes.append(
            _change(
                "freeEdges",
                "自由边",
                before_edges,
                after_edges,
                status="kept" if after_edges <= before_edges else "changed",
                delta=after_edges - before_edges,
            )
        )

    before_holes = before.get("holeDiameters")
    after_holes = after.get("holeDiameters")
    if isinstance(before_holes, Mapping) and isinstance(after_holes, Mapping):
        comparable += 1
        keys = sorted(set(before_holes) | set(after_holes))
        lost = [key for key in keys if before_holes.get(key) != after_holes.get(key)]
        changes.append(
            _change(
                "holeDiameters",
                "孔径分布",
                dict(before_holes),
                dict(after_holes),
                status="kept" if not lost else "changed",
                delta=None if not lost else f"变化 {', '.join(lost)}",
            )
        )

    if comparable == 0:
        status = "unknown"
    elif any(change["status"] == "changed" for change in changes):
        status = "changed"
    else:
        status = "kept"
    return {
        "status": status,
        "tolerances": {
            "volumePct": volume_tolerance_pct,
            "bboxMm": bbox_tolerance_mm,
        },
        "changes": changes,
        "summary": describe({"status": status, "changes": changes}),
    }


def describe(report: Mapping[str, Any]) -> str:
    """One Chinese sentence for the UI and for warnings."""

    status = report.get("status")
    changes = report.get("changes") or []
    moved = [change for change in changes if change.get("status") == "changed"]
    if status == "kept":
        return "修复前后应保持不变的项均未变化"
    if status == "unknown":
        return "无法比较修复前后（缺少可比的测量值）"
    detail = "；".join(
        f"{change['label']} {change['before']} → {change['after']}（{change['delta']}）"
        for change in moved[:4]
    )
    return f"修复改变了 {len(moved)} 项应保持不变的值：{detail}"
