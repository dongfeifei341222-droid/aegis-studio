"""Conservative B-Rep healing for results that pass BRepCheck but stay open.

`ShapeFix_Shape` can close small gaps a boolean or a loft left behind, but it can
also change geometry in ways a drawing must not silently accept. The policy here
is: heal, then prove the result is closed and its volume barely moved. Anything
short of that keeps the original shape and says so.
"""

from __future__ import annotations

from typing import Any

from OCP.ShapeFix import ShapeFix_Shape

from .geometry_checks import free_edge_count
from .kernel.cadquery_occt import cq

MAX_VOLUME_CHANGE_RATIO = 0.005


def heal_shape(shape: Any) -> dict[str, Any]:
    """Try to close free edges; never return an unverified repair as a success."""

    before = free_edge_count(shape)
    report: dict[str, Any] = {
        "attempted": before > 0,
        "changed": False,
        "freeEdgesBefore": before,
        "freeEdgesAfter": before,
        "volumeRatioChange": 0.0,
        "reason": "",
    }
    if before <= 0:
        report["reason"] = "实体已闭合，无需修补"
        return {"shape": shape, **report}
    try:
        volume_before = float(shape.Volume())
        fixer = ShapeFix_Shape(shape.wrapped)
        fixer.SetPrecision(1e-5)
        fixer.SetMaxTolerance(1e-2)
        fixer.Perform()
        healed = cq.Shape.cast(fixer.Shape())
    except Exception as error:  # pragma: no cover - OCP failure path
        report["reason"] = f"修补无法执行：{error}"
        return {"shape": shape, **report}

    after = free_edge_count(healed)
    report["freeEdgesAfter"] = after
    if after > 0:
        report["reason"] = f"修补后仍有 {after} 条自由边，保留原实体"
        return {"shape": shape, **report}
    try:
        volume_after = float(healed.Volume())
        valid = bool(healed.isValid()) and len(healed.Solids()) == 1
    except Exception:  # pragma: no cover - OCP failure path
        report["reason"] = "修补结果无法测量，保留原实体"
        return {"shape": shape, **report}
    ratio = abs(volume_after - volume_before) / volume_before if volume_before else 1.0
    report["volumeRatioChange"] = round(ratio, 6)
    if not valid:
        report["reason"] = "修补结果不是有效单实体，保留原实体"
        return {"shape": shape, **report}
    if ratio > MAX_VOLUME_CHANGE_RATIO:
        report["reason"] = f"修补改变体积 {ratio * 100:.2f}%，超过 {MAX_VOLUME_CHANGE_RATIO * 100:g}% 阈值，保留原实体"
        return {"shape": shape, **report}
    report["changed"] = True
    report["reason"] = f"已闭合 {before} 条自由边，体积变化 {ratio * 100:.3f}%"
    return {"shape": healed, **report}
