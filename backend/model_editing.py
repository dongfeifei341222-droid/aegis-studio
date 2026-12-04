"""Natural-language, selection-scoped edits for an existing generated part.

The language layer is intentionally small and deterministic here.  It emits a
bounded edit plan which is still validated and executed by the same OCCT
feature graph as a normal generated document.  A future provider can replace
``parse_edit_intent`` without changing the selection or transaction contract.
"""
from __future__ import annotations

import copy
import re
import uuid
from typing import Any, Mapping

from .generative_engine import _edge_key, execute_graph, build_generated
from .generative_schema import GenericDocument, validate_generic_document
from .kernel import KernelError
from .engine import _kernel_lock, adapter


class EditPlanError(ValueError):
    def __init__(self, code: str, message: str, suggestion: str):
        self.code, self.message, self.suggestion = code, message, suggestion
        super().__init__(message)


def _intent(prompt: str) -> tuple[str, float | None]:
    text = str(prompt or "").strip().lower()
    if re.search(r"倒角|去角|chamfer|bevel", text):
        operation = "chamfer"
        patterns = [r"(?:倒角|距离|尺寸)\s*[r:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", r"(?:d|c)\s*(\d+(?:\.\d+)?)\b"]
    elif re.search(r"圆角|倒圆|fillet|round", text):
        operation = "fillet"
        patterns = [r"(?:圆角|半径|尺寸)\s*[r:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", r"r\s*(\d+(?:\.\d+)?)\b"]
    else:
        raise EditPlanError("EDIT_INTENT_UNSUPPORTED", "当前选择编辑支持倒角和圆角", "请说明添加倒角或圆角")
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return operation, float(match.group(1))
    return operation, None


def _edge_from_shape(shape: Any, key: str) -> tuple[Any, dict[str, Any]]:
    matches = [edge for edge in shape.Edges() if _edge_key(edge) == key]
    if len(matches) == 0:
        raise EditPlanError("REFERENCE_LOST", "目标边不属于当前模型版本", "重新在模型上选择目标边")
    if len(matches) > 1:
        raise EditPlanError("REFERENCE_AMBIGUOUS", "目标边对应多个几何候选", "重新选择目标边或增加相邻面约束")
    edge = matches[0]
    return edge, {"curve": str(edge.geomType()).lower(), "lengthMm": float(edge.Length())}


def _safe_candidates(operation: str, edge_length: float) -> list[float]:
    # Conservative manufacturing defaults.  Trial execution is authoritative;
    # this list is only a bounded search and never claims an optimal size.
    upper = max(0.2, min(edge_length * 0.24, 12.0))
    preferred = [5.0, 3.0, 2.0, 1.5, 1.0, 0.75, 0.5, 0.25]
    values = [round(value, 3) for value in preferred if value <= upper + 1e-8]
    if not values:
        values = [round(max(0.1, upper * 0.5), 3)]
    return values


def _append_document(document: GenericDocument, *, operation: str, edge_key: str, size: float) -> GenericDocument:
    raw = document.model_dump(mode="json")
    raw["features"] = [copy.deepcopy(feature) for feature in raw["features"]]
    previous = raw["outputId"]
    feature_id = f"{operation}-edit-{uuid.uuid4().hex[:16]}"
    params = {"distance" if operation == "chamfer" else "radius": size, "edgeKey": edge_key}
    label = "Auto Chamfer (selected edge)" if operation == "chamfer" else "Auto Fillet (selected edge)"
    raw["features"].append({"id": feature_id, "op": operation, "label": label,
                             "inputs": [previous], "params": params, "suppressed": False})
    raw["outputId"] = feature_id
    return validate_generic_document(raw)


def plan_selection_edit(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise EditPlanError("EDIT_REQUEST_INVALID", "编辑请求格式无效", "重新选择模型对象后重试")
    document = validate_generic_document(value.get("document"))
    selection = value.get("selection")
    if not isinstance(selection, Mapping) or selection.get("kind") != "edge" or not isinstance(selection.get("edgeKey"), str):
        raise EditPlanError("REFERENCE_REQUIRED", "请先在模型上选择一条边", "点击模型边缘后再输入编辑要求")
    operation, requested_size = _intent(str(value.get("prompt", "")))
    edge_key = selection["edgeKey"]
    with _kernel_lock:
        adapter._require()
        shape, _states = execute_graph(document)
        edge, signature = _edge_from_shape(shape, edge_key)
        del edge
        candidates = [requested_size] if requested_size is not None else _safe_candidates(operation, signature["lengthMm"])
        candidates = [float(size) for size in candidates if size and 0 < float(size) < 2000]
        if not candidates:
            raise EditPlanError("PARAMETER_INVALID", "倒角/圆角尺寸必须大于零", "输入一个正数尺寸")
        last: dict[str, Any] | None = None
        for size in candidates:
            candidate = _append_document(document, operation=operation, edge_key=edge_key, size=size)
            result = build_generated(candidate, exports=("mesh",))
            if result.get("status") == "ok":
                feature = candidate.features[-1]
                return {"status": "ok", "kind": "selection-edit", "prompt": value.get("prompt", ""),
                        "operation": operation, "document": candidate.model_dump(mode="json"),
                        "actions": [{"id": feature.id, "op": operation, "label": feature.label, "inputs": feature.inputs, "params": feature.params}],
                        "selection": {"kind": "edge", "edgeKey": edge_key, "signature": signature},
                        "parameters": [{"field": "distance" if operation == "chamfer" else "radius", "value": size, "source": "auto", "confidence": 0.72}],
                        "assumptions": [f"未指定尺寸，按目标边长度 {signature['lengthMm']:.2f} mm 选择保守值并通过 OCCT 试算。"],
                        "warnings": ["自动尺寸保证当前实体可构建，不代表特定材料或制造工艺的最优值。"],
                        "preview": {"valid": True, "size": size, "volumeMm3": result["stats"].get("volumeMm3"), "stats": result["stats"]}}
            last = result
        diagnostic = (last or {}).get("diagnostics", [{}])[0]
        raise EditPlanError("EDIT_PREVIEW_FAILED", diagnostic.get("message", "局部编辑预览失败"), diagnostic.get("suggestion", "减小尺寸或重新选择目标边"))
