"""Template planner and build orchestration; geometry belongs to the adapter."""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from .kernel import CadQueryOCCTAdapter, KernelError
from .schema import CadDocument, MODEL_DEFAULTS, design_hash, make_document, validate_model
from .runtime_paths import data_root

EXPORT_DIR = data_root() / "exports"
EXPORT_DIR.mkdir(parents=True, exist_ok=True)
adapter = CadQueryOCCTAdapter()
_kernel_lock = threading.RLock()
log = logging.getLogger("aegis.build")


def _number(text: str, patterns: list[str], default: float) -> float:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I)
        if match:
            return float(match.group(1))
    return default


def infer_template(prompt: str, requested: str | None = None) -> str:
    if requested:
        if requested not in MODEL_DEFAULTS:
            raise ValueError("未知模板；请选择 bracket、flange、gearbox 或 box")
        return requested
    for template, pattern in (("bracket", r"支架|安装架|l\s*型|bracket"),
                              ("flange", r"法兰|传动轴|flange|shaft"),
                              ("gearbox", r"齿轮箱|壳体|gearbox|housing")):
        if re.search(pattern, prompt, re.I):
            return template
    return "box"


def normalize_model(template: str, source: dict[str, Any] | None, prompt: str = "") -> dict[str, Any]:
    model = dict(MODEL_DEFAULTS[template])
    # The legacy browser state contains dimensions for every template. Only
    # registered parameters for the active template cross the kernel boundary.
    model.update({k: v for k, v in (source or {}).items() if k in model})
    if prompt:
        dim = re.search(r"(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)", prompt, re.I)
        if dim and template != "flange":
            model.update(zip(("width", "depth", "height"), (float(dim.group(i)) for i in (1, 2, 3))))
        if template == "bracket":
            model["wallHeight"] = _number(prompt, [r"立板(?:高|高度)\s*(\d+(?:\.\d+)?)"], model["wallHeight"])
            model["wallThickness"] = _number(prompt, [r"立板(?:高|高度)\s*\d+(?:\.\d+)?\s*[×x*]\s*(\d+(?:\.\d+)?)", r"壁厚\s*(\d+(?:\.\d+)?)"], model["wallThickness"])
            model["radius"] = _number(prompt, [r"R\s*(\d+(?:\.\d+)?)", r"圆角\s*(\d+(?:\.\d+)?)"], model["radius"])
            model["holeDiameter"] = _number(prompt, [r"(?:Ø|φ|直径)\s*(\d+(?:\.\d+)?)"], model["holeDiameter"])
            ribs = re.search(r"([一两二三四五六七八九\d]+)\s*条?[^，,；;。]*加强筋", prompt)
            if ribs:
                raw = ribs.group(1)
                counts = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
                model["ribCount"] = int(raw) if raw.isdigit() else counts.get(raw, model["ribCount"])
            count = re.search(r"(\d+|四|两|二)\s*个?[^，,；;。]*孔", prompt)
            if count:
                raw = count.group(1)
                model["holeCount"] = int(raw) if raw.isdigit() else {"四": 4, "两": 2, "二": 2}[raw]
        elif template == "flange":
            model["shaftLength"] = _number(prompt, [r"轴长\s*(\d+(?:\.\d+)?)"], model["shaftLength"])
            model["shaftDiameter"] = _number(prompt, [r"主轴\s*(?:Ø|φ|直径)?\s*(\d+(?:\.\d+)?)"], model["shaftDiameter"])
            model["flangeDiameter"] = _number(prompt, [r"(?:两端\s*)?(?:Ø|φ)\s*(\d+(?:\.\d+)?)\s*法兰", r"法兰\s*(?:Ø|φ|直径)\s*(\d+(?:\.\d+)?)"], model["flangeDiameter"])
            model["flangeThickness"] = _number(prompt, [r"法兰厚(?:度)?\s*(\d+(?:\.\d+)?)"], model["flangeThickness"])
            holes = re.search(r"法兰\s*(\d+)\s*[×x*]\s*(?:Ø|φ)\s*(\d+(?:\.\d+)?)", prompt)
            if holes:
                model.update(holeCount=int(holes.group(1)), holeDiameter=float(holes.group(2)))
            key = re.search(r"键槽\s*(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)", prompt)
            if key:
                model.update(zip(("keyWidth", "keyDepth", "keyLength"), (float(key.group(i)) for i in (1, 2, 3))))
            if "pitchDiameter" not in (source or {}):
                model["pitchDiameter"] = (model["shaftDiameter"] + model["flangeDiameter"]) / 2
        elif template == "gearbox":
            model["wallThicknessBox"] = _number(prompt, [r"壁厚\s*(\d+(?:\.\d+)?)"], model["wallThicknessBox"])
            model["radius"] = _number(prompt, [r"R\s*(\d+(?:\.\d+)?)"], model["radius"])
            model["holeDiameter"] = _number(prompt, [r"(?:Ø|φ|直径)\s*(\d+(?:\.\d+)?)"], model["holeDiameter"])
    if template == "flange" and "pitchDiameter" not in (source or {}):
        model["pitchDiameter"] = (model["shaftDiameter"] + model["flangeDiameter"]) / 2
    return validate_model(template, model)


def make_plan(prompt: str, template: str | None = None, model: dict[str, Any] | None = None):
    resolved = infer_template(prompt, template)
    m = normalize_model(resolved, model, prompt)
    if resolved == "bracket":
        actions = [
            {"op": "create_sketch", "label": "底板矩形轮廓（模板参数）", "params": {"profile": "rectangle", "width": m["width"], "depth": m["depth"]}},
            {"op": "extrude", "label": "拉伸底板", "params": {"distance": m["height"]}},
            {"op": "extrude_wall", "label": "融合立板", "params": {"wallHeight": m["wallHeight"], "thickness": m["wallThickness"]}},
            {"op": "rib", "label": "融合三角加强筋", "params": {"count": m["ribCount"]}},
            {"op": "fillet", "label": "底板边缘圆角", "params": {"radius": m["radius"]}},
            {"op": "hole_wizard", "label": "底板通孔阵列", "params": {"diameter": m["holeDiameter"], "count": m["holeCount"], "spacingX": m["spacingX"], "spacingY": m["spacingY"], "depth": "through"}},
        ]
    elif resolved == "flange":
        actions = [
            {"op": "revolve", "label": "生成轴体", "params": {"diameter": m["shaftDiameter"], "length": m["shaftLength"]}},
            {"op": "flange", "label": "融合两端法兰", "params": {"diameter": m["flangeDiameter"], "thickness": m["flangeThickness"]}},
            {"op": "hole_wizard", "label": "两端法兰圆周通孔", "params": {"diameter": m["holeDiameter"], "count": m["holeCount"], "pitchDiameter": m["pitchDiameter"], "pattern": "circular"}},
            {"op": "keyway", "label": "切除键槽", "params": {"width": m["keyWidth"], "depth": m["keyDepth"], "length": m["keyLength"]}},
        ]
    elif resolved == "gearbox":
        actions = [
            {"op": "create_sketch", "label": "壳体矩形轮廓（模板参数）", "params": {"profile": "rectangle", "width": m["width"], "depth": m["depth"]}},
            {"op": "extrude", "label": "拉伸壳体包络", "params": {"distance": m["height"]}},
            {"op": "shell", "label": "切出顶部开口内腔", "params": {"thickness": m["wallThicknessBox"]}},
            {"op": "boss", "label": "融合四个安装座并打通孔", "params": {"count": 4, "diameter": m["holeDiameter"]}},
            {"op": "fillet", "label": "壳体竖直边圆角", "params": {"radius": m["radius"]}},
        ]
    else:
        actions = [{"op": "create_box", "label": "创建基础盒体", "params": {"width": m["width"], "depth": m["depth"], "height": m["height"]}}]
    return resolved, m, actions, []


def _feature_actions(document: CadDocument) -> list[dict[str, Any]]:
    return [{"id": str(f.id), "op": f.op, "label": f.label, "params": f.parameters, "state": f.state} for f in document.features]


def build(template: str, model: dict[str, Any], actions: Iterable[dict[str, Any]] | None = None,
          exports: Iterable[str] = ("mesh",), document: CadDocument | None = None) -> dict[str, Any]:
    """Never manufacture a success mesh or export after an OCCT failure."""
    start = time.perf_counter()
    document = document or make_document(template, model, list(actions or make_plan("", template, model)[2]))
    build_id = uuid.uuid4().hex[:12]
    actions_list = _feature_actions(document)
    mesh: dict[str, Any] = {"vertices": [], "faces": [], "normals": [], "units": "mm"}
    stats: dict[str, Any] = {"valid": False, "solidCount": 0, "volumeMm3": None, "bboxMm": None, "viewportBBoxMm": None, "units": "mm"}
    files: dict[str, str] = {}
    diagnostics: list[dict[str, Any]] = []
    feature_states: list[dict[str, Any]] = [
        {"id": action["id"], "op": action["op"], "state": "pending",
         "kind": "metadata" if action["op"] == "create_sketch" else "geometry",
         "kernelExecution": "template-stage"} for action in actions_list
    ]
    written: list[Path] = []
    pending: list[Path] = []
    status = "error"
    try:
        with _kernel_lock:
            result = adapter.build(template, document.model, actions_list)
            feature_states = result.featureStates
            diagnostics.extend({**d, "suggestion": d.get("suggestion") or "请在当前模板参数范围内修改；任意特征执行将在后续阶段实现"} for d in result.diagnostics)
            stats.update(adapter.validate(result.shape))
            if not stats["valid"] or stats["solidCount"] != 1 or stats["volumeMm3"] <= 0:
                raise KernelError("SHAPE_INVALID", "最终结果不是有效的单一实体", operation="validate", suggestion="检查相交、零厚度或分离的特征")
            mesh = adapter.tessellate(result.shape)
            for format_name in dict.fromkeys(exports):
                if format_name == "mesh":
                    continue
                if format_name not in {"step", "stl"}:
                    raise ValueError("非法导出格式")
                target = EXPORT_DIR / f"{build_id}.{format_name}"
                temporary = EXPORT_DIR / f"{build_id}.partial.{format_name}"
                pending.append(temporary)
                adapter.export(result.shape, temporary, format_name)
                if not temporary.is_file() or temporary.stat().st_size == 0:
                    raise KernelError("EXPORT_FAILED", "导出文件为空", operation="export", suggestion="检查磁盘空间和文件权限")
                temporary.replace(target)
                written.append(target)
                files[format_name] = f"/api/export/{build_id}?format={format_name}"
        status = "ok"
    except KernelError as error:
        if error.featureStates:
            feature_states = error.featureStates
        elif error.featureId:
            feature_states = [{**f, "state": "failed" if f["id"] == error.featureId else f["state"]} for f in feature_states]
        diagnostics.append({"code": error.code, "severity": "error", "featureId": error.featureId,
                            "operation": error.operation, "message": error.message, "suggestion": error.suggestion or "检查该特征参数和相邻特征连接关系后重试"})
    except Exception:
        log.exception("build failed buildId=%s template=%s", build_id, template)
        diagnostics.append({"code": "BUILD_FAILED", "severity": "error", "featureId": None,
                            "operation": "build", "message": "构建未完成", "suggestion": "保存设计参数并检查服务日志，修正后重新构建"})
    finally:
        for path in pending:
            path.unlink(missing_ok=True)
        if status != "ok":
            for path in written:
                path.unlink(missing_ok=True)
            files = {}
            mesh = {"vertices": [], "faces": [], "normals": [], "units": "mm"}
            stats["valid"] = False
    stats.update(buildMs=round((time.perf_counter() - start) * 1000, 3),
                 vertices=len(mesh["vertices"]), triangles=len(mesh["faces"]),
                 tolerance=document.tolerance, designHash=design_hash(document),
                 meshLinearToleranceMm=0.1, meshAngularToleranceRad=0.2)
    log.info("build finished buildId=%s template=%s status=%s ms=%s", build_id, template, status, stats["buildMs"])
    return {"id": build_id, "template": template, "engine": "cadquery-occt" if adapter.available else "unavailable",
            "status": status, "mesh": mesh, "features": actions_list, "featureStates": feature_states,
            "warnings": [d["message"] for d in diagnostics if d.get("severity") == "warning"],
            "diagnostics": diagnostics, "files": files, "stats": stats,
            "document": document.model_dump(mode="json")}
