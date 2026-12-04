"""Local Aegis service: versioned template documents and authoritative B-Rep."""
from __future__ import annotations

import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from typing import Any

from .local_config import load_local_config

# Load the project's private allowlisted settings before selecting providers.
# The loader reports no values and does not override process environment.
load_local_config()

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from . import engine
from .dsl import Action, BuildRequest, BuildResponse, PlanRequest, PlanResponse
from .schema import CadDocument, Feature, MODEL_DEFAULTS, ModelParameterError, make_document
from .generative_schema import GenericDocument, GenericValidationError, validate_generic_document
from .generative_engine import build_generated, clear_generated_cache, generated_cache_info
from .kernel import KernelError
from .assembly import AssemblyRequest, build_assembly
from .concept import ConceptBuildRequest, concept_build
from .model_provider import ProviderError, configure_provider, plan_with_provider, provider_config, repair_with_provider
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from .jobs import JobError, get_job_manager, shutdown_job_manager
from .parametric.api import router as parametric_router
from .model_editing import EditPlanError, plan_selection_edit
from .screw_options import ScrewPlanRequest, plan_screw_options
from .standard_parts import router as standard_parts_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
@asynccontextmanager
async def lifespan(_app):
    yield
    shutdown_job_manager()


LOCAL_ORIGINS = {"http://127.0.0.1:4173", "http://localhost:4173", "http://127.0.0.1:8000", "http://localhost:8000"}
desktop_origin = os.environ.get("AEGIS_FRONTEND_ORIGIN", "")
if re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", desktop_origin):
    LOCAL_ORIGINS.add(desktop_origin)

app = FastAPI(title="Aegis Studio CAD Service", version="0.3.0", lifespan=lifespan)
app.include_router(parametric_router)
app.include_router(standard_parts_router)
app.add_middleware(CORSMiddleware, allow_origins=sorted(LOCAL_ORIGINS),
                   allow_credentials=False, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


def invalid(message: str, field: str = "document") -> JSONResponse:
    return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [{
        "code": "DSL_INVALID", "severity": "error", "featureId": None, "operation": "validate",
        "field": field, "message": message, "suggestion": "修正该参数后重新生成计划"}]})


@app.middleware("http")
async def local_request_guard(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and origin not in LOCAL_ORIGINS:
            return JSONResponse(status_code=403, content={"detail": "Only the local Aegis workbench may modify local CAD state"})
        try:
            declared = int(request.headers.get("content-length", "0"))
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length"})
        if declared > 12 * 1024 * 1024:
            return JSONResponse(status_code=413, content={"status": "error", "diagnostics": [{"code": "INPUT_TOO_LARGE", "severity": "error", "message": "输入超过 12 MiB，请压缩参考图"}]})
        # Bound chunked requests too, before decoding arbitrary JSON/images.
        if request.url.path.startswith("/api/"):
            received = bytearray()
            async for chunk in request.stream():
                received.extend(chunk)
                if len(received) > 12 * 1024 * 1024:
                    return JSONResponse(status_code=413, content={"status": "error", "diagnostics": [{"code": "INPUT_TOO_LARGE", "severity": "error", "message": "输入超过 12 MiB，请压缩参考图"}]})
            request._body = bytes(received)
    return await call_next(request)


def parameter_diagnostic(error: ModelParameterError, template: str | None) -> dict[str, Any]:
    operations = {
        "bracket": {"width": "create_sketch", "depth": "create_sketch", "height": "extrude", "wallHeight": "extrude_wall", "wallThickness": "extrude_wall", "ribCount": "rib", "radius": "fillet"},
        "flange": {"shaftDiameter": "revolve", "shaftLength": "revolve", "flangeDiameter": "flange", "flangeThickness": "flange", "keyWidth": "keyway", "keyDepth": "keyway", "keyLength": "keyway"},
        "gearbox": {"width": "create_sketch", "depth": "create_sketch", "height": "extrude", "wallThicknessBox": "shell", "radius": "fillet", "holeDiameter": "boss"},
        "box": {"width": "create_box", "depth": "create_box", "height": "create_box"},
    }
    operation = operations.get(template, {}).get(error.field, "hole_wizard")
    feature_id = None
    if template in MODEL_DEFAULTS:
        _, model, actions, _ = engine.make_plan("", template)
        feature_id = next((str(f.id) for f in make_document(template, model, actions).features if f.op == operation), None)
    return {"code": "PARAM_OUT_OF_RANGE", "severity": "error", "featureId": feature_id,
            "operation": operation, "field": "model." + error.field,
            "message": str(error), "suggestion": "修改该参数，使其满足尺寸范围和相邻特征约束后重建"}


def parameter_invalid(error: ModelParameterError, template: str | None) -> JSONResponse:
    return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [parameter_diagnostic(error, template)]})


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, error: RequestValidationError):
    if _request.url.path.startswith("/api/parametric/"):
        from .parametric.diagnostics import diagnostic
        return JSONResponse(status_code=422, content={"status":"error", "diagnostics":[diagnostic("DOCUMENT_INVALID").model_dump(mode="json")]})
    # Strip raw input/context: NaN and Infinity in a rejected request cannot be
    # encoded by JSONResponse, and input may contain an entire user document.
    body = error.body if isinstance(error.body, dict) else {}
    candidates = [body] + [body[key] for key in ("document", "plan") if isinstance(body.get(key), dict)]
    template = next((candidate.get("template") for candidate in candidates if isinstance(candidate.get("template"), str) and candidate["template"] in MODEL_DEFAULTS), None)
    diagnostics = []
    for item in error.errors():
        constraint = (item.get("ctx") or {}).get("error")
        if isinstance(constraint, ModelParameterError):
            diagnostics.append(parameter_diagnostic(constraint, template))
            continue
        diagnostics.append({
        "code": "DSL_INVALID", "severity": "error", "featureId": None, "operation": "validate",
        "field": ".".join(str(part) for part in item["loc"]),
        "message": item["msg"], "suggestion": "检查字段类型、单位和允许范围"})
    return JSONResponse(status_code=422, content={"status": "error", "diagnostics": diagnostics})


@app.middleware("http")
async def request_id(request: Request, call_next):
    identifier = uuid.uuid4().hex
    response = await call_next(request)
    response.headers["X-Request-ID"] = identifier
    return response


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": engine.adapter.available, "service": "aegis-cad", "version": "0.3.0",
            "engine": "cadquery-occt" if engine.adapter.available else "unavailable",
            "cadquery": engine.adapter.available, "versions": engine.adapter.versions,
            "capabilities": {"templates": ["bracket", "flange", "gearbox", "box"],
                             "documentSchema": "1.0", "documentSchemas": ["1.0", "2.0", "2.1"], "geometrySource": "B-Rep", "generalFeatureExecution": True, "imageDescriptionPlanning": True,
                             "parametricA": True, "parametricFeatures": ["protocol", "registry", "compiler", "dependency", "transactions"],
                             "sketchSolving": True, "topologyReferenceResolution": "selection-signature-v1",
                             "parametricStage": "C", "parametricDesignFeatures": ["sketch.extrude"]}}


class GenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    prompt: str = Field(min_length=1, max_length=10000)
    image: str | dict[str, Any] | None = None
    provider: str = Field(default="auto", pattern="^(auto|deepseek|openai|local|codex)$")
    hints: dict[str, float] = Field(default_factory=dict, max_length=64)


class GenerationRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    prompt: str = Field(min_length=1, max_length=10000)
    image: str | dict[str, Any] | None = None
    provider: str = Field(pattern="^(deepseek|openai)$")
    hints: dict[str, float] = Field(default_factory=dict, max_length=64)
    document: GenericDocument
    diagnostics: list[dict[str, Any]] = Field(default_factory=list, max_length=16)


@app.get("/api/generation/config")
def generation_config():
    return provider_config()


class ModelConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(pattern="^(deepseek|openai)$")
    apiKey: str = Field(max_length=612)
    model: str = Field(min_length=1, max_length=100)


@app.post("/api/generation/config")
def model_connection(connection: ModelConnection, request: Request):
    origin = request.headers.get("origin")
    if origin and origin not in LOCAL_ORIGINS:
        raise HTTPException(status_code=403, detail="Only the local Aegis workbench may configure models")
    try:
        return configure_provider(connection.provider, connection.apiKey, connection.model)
    except ProviderError as error:
        return invalid(str(error), "modelConnection")


@app.post("/api/generate/plan")
def generation_plan(request: GenerationRequest):
    try:
        return plan_with_provider(request.prompt, request.image, request.hints, request.provider)
    except ProviderError as error:
        return JSONResponse(status_code=error.status, content={"status": "error", "requestMetrics": getattr(error,"request_metrics",None), "diagnostics": [{"code": error.code, "severity": "error", "operation": "plan", "message": str(error), "suggestion": "补充尺寸或检查本机模型配置后重试"}]})
    except (ValueError, ValidationError) as error:
        return invalid(str(error)[:1800], "generation")


@app.post("/api/screws/plan")
def screw_plan(request: ScrewPlanRequest):
    try:
        return plan_screw_options(request)
    except ValueError as error:
        return invalid(str(error)[:1800], "screwOptions")


@app.post("/api/generate/repair")
def generation_repair(request: GenerationRepairRequest):
    try:
        return repair_with_provider(request.prompt, request.image, request.hints, request.provider,
                                    request.document.model_dump(mode="json"), request.diagnostics)
    except ProviderError as error:
        return JSONResponse(status_code=error.status, content={"status": "error", "requestMetrics": getattr(error,"request_metrics",None), "diagnostics": [{"code": error.code, "severity": "error", "operation": "repair", "message": str(error), "suggestion": "检查模型配置、几何诊断和尺寸后重试"}]})
    except (ValueError, ValidationError) as error:
        return invalid(str(error)[:1800], "generationRepair")


class SelectionEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    document: GenericDocument
    selection: dict[str, Any]
    prompt: str = Field(min_length=1, max_length=4000)


@app.post("/api/edit/selection-plan")
def selection_edit_plan(request: SelectionEditRequest):
    """Build a selection-scoped, parameterized edit and a real OCCT preview."""
    try:
        return plan_selection_edit(request.model_dump(mode="json"))
    except EditPlanError as error:
        return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [{
            "code": error.code, "severity": "error", "operation": "selection-edit",
            "message": error.message, "suggestion": error.suggestion
        }]})
    except (GenericValidationError, KernelError) as error:
        return generic_invalid(error) if isinstance(error, GenericValidationError) else JSONResponse(status_code=422, content={"status":"error", "diagnostics":[{"code":getattr(error,"code","EDIT_PREVIEW_FAILED"),"severity":"error","operation":"selection-edit","message":"局部编辑预览失败","suggestion":"重新选择目标边或减小尺寸"}]})


def generic_invalid(error: GenericValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [{"code": error.code, "severity": "error", "featureId": error.featureId, "operation": error.operation, "field": error.field, "message": str(error), "suggestion": "修正该步骤参数或依赖后重新构建"}]})


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    document: CadDocument | GenericDocument
    export: list[str] = Field(default_factory=lambda: ["mesh", "step", "stl", "glb", "3mf", "svg"], max_length=6)
    timeoutSeconds: float = Field(default=60, ge=3, le=300)


def job_error(error: JobError):
    return JSONResponse(status_code=error.status, content={"status": "error", "diagnostics": [{"code": error.code, "severity": "error", "operation": "job", "message": str(error), "suggestion": "检查任务状态后重试"}]})


@app.post("/api/jobs")
def create_job(request: JobRequest):
    try:
        if isinstance(request.document, CadDocument):
            validate_template_document(request.document)
        else:
            validate_generic_document(request.document)
        return get_job_manager().submit(request.document.model_dump(mode="json"), exports=request.export, timeoutSeconds=request.timeoutSeconds)
    except GenericValidationError as error:
        return generic_invalid(error)
    except JobError as error:
        return job_error(error)
    except ValueError as error:
        return invalid(str(error))


@app.get("/api/jobs/{job_id}")
def read_job(job_id: str):
    try:
        return get_job_manager().get(job_id)
    except JobError as error:
        return job_error(error)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    try:
        return get_job_manager().cancel(job_id)
    except JobError as error:
        return job_error(error)


@app.post("/api/plan", response_model=PlanResponse)
def plan(request: PlanRequest):
    try:
        template, model, actions, warnings = engine.make_plan(request.prompt, request.template, request.model)
        document = make_document(template, model, actions)
        # Return canonical parameters and IDs; the browser must use this plan.
        canonical_actions = [{"id": str(f.id), "op": f.op, "label": f.label, "params": f.parameters}
                             for f in document.features]
        return PlanResponse(template=template, model=model, actions=canonical_actions,
                            document=document, warnings=warnings)
    except ModelParameterError as error:
        return parameter_invalid(error, engine.infer_template(request.prompt, request.template))
    except ValueError as error:
        return invalid(str(error), "model")


def validate_template_document(document: CadDocument) -> None:
    """Reject edits the template kernel cannot execute, instead of ignoring them."""
    template, model, actions, _ = engine.make_plan("", document.template, document.model)
    canonical = make_document(template, model, actions, document_id=document.documentId)
    if len(document.features) != len(canonical.features):
        raise ValueError("当前版本只执行完整模板特征；请重新生成模板计划")
    for actual, expected in zip(document.features, canonical.features):
        if (actual.id != expected.id or actual.op != expected.op or actual.parameters != expected.parameters
                or actual.parentIds != expected.parentIds or actual.references or actual.state != expected.state):
            raise ValueError("特征与模板参数不一致；请修改 model 参数后通过 /api/plan 重新生成计划。任意特征执行、抑制和回滚尚未支持")


def parse_legacy_plan(plan: dict[str, Any] | None) -> dict[str, Any]:
    """Validate the old nested plan envelope before choosing a build source.

    A plan may be the current `/api/plan` response or the older
    `{prompt, actions}` envelope.  Its geometry fields remain assertions;
    they must never be silently discarded when a document is also supplied.
    """
    if plan is None:
        return {}
    allowed = {"prompt", "template", "model", "actions", "document", "warnings", "diagnostics"}
    if unknown := set(plan) - allowed:
        raise ValueError("plan 包含未知字段：" + ", ".join(sorted(unknown)))
    parsed = PlanRequest.model_validate({k: v for k, v in plan.items() if k in {"prompt", "template", "model"}})
    result: dict[str, Any] = {key: getattr(parsed, key) for key in parsed.model_fields_set}
    if "actions" in plan:
        if not isinstance(plan["actions"], list) or len(plan["actions"]) > 64:
            raise ValueError("plan.actions 必须是最多 64 个特征的列表")
        result["actions"] = [Action.model_validate(action) for action in plan["actions"]]
    if "document" in plan and plan["document"] is not None:
        result["document"] = CadDocument.model_validate(plan["document"])
    return result


def validate_action_sequence(actions: list[Action], document: CadDocument, field: str) -> None:
    """Require a complete canonical template sequence at the migration edge."""
    if len(actions) != len(document.features):
        raise ValueError(f"{field} 必须包含完整模板特征序列；请通过 /api/plan 重新生成")
    for index, (actual, expected) in enumerate(zip(actions, document.features)):
        location = f"{field}[{index}]"
        if actual.op != expected.op:
            raise ValueError(f"{location}.op 与模板顺序不一致")
        if actual.id is not None and actual.id != expected.id:
            raise ValueError(f"{location}.id 与模板特征标识不一致")
        if actual.state not in (None, "active"):
            raise ValueError(f"{location}.state 尚不支持抑制或其他状态")
        # Feature validates known parameter names, numeric domains, and
        # enums.  Compare normalized parameters rather than JSON spelling
        # (e.g. 8, 8.0 and "8" all represent the same millimetre value).
        normalized = Feature(id=expected.id, op=actual.op, parameters=actual.params).parameters
        if normalized != expected.parameters:
            raise ValueError(f"{location}.params 与模板尺寸不一致或已过期")


def validate_source_against_document(source: dict[str, Any], document: CadDocument, field: str) -> None:
    """Check each supplied geometry assertion against the chosen document."""
    template = source.get("template")
    if template is not None and template != document.template:
        raise ValueError(f"{field}.template 与 document.template 不一致")
    if "model" in source:
        # Unrelated fields in legacy browser model snapshots remain accepted
        # for migration; active-template parameters must match exactly.
        candidate = {**document.model, **{k: v for k, v in source["model"].items() if k in MODEL_DEFAULTS[document.template]}}
        if engine.normalize_model(document.template, candidate) != document.model:
            raise ValueError(f"{field}.model 与 document.model 不一致")
    prompt = source.get("prompt")
    if prompt:
        inferred = engine.infer_template(prompt)
        if inferred != "box" and inferred != document.template:
            raise ValueError(f"{field}.prompt 指定了不同的零件模板")
        if engine.normalize_model(document.template, document.model, prompt) != document.model:
            raise ValueError(f"{field}.prompt 中的尺寸与 document.model 不一致")
    if "actions" in source:
        validate_action_sequence(source["actions"], document, f"{field}.actions")
    supplied_document = source.get("document")
    if supplied_document is not None:
        validate_template_document(supplied_document)
        # Labels may be user-edited display text, but every persisted geometry
        # field (including identity and tolerance) must describe one design.
        actual = supplied_document.model_dump(mode="json")
        expected = document.model_dump(mode="json")
        for payload in (actual, expected):
            for feature in payload["features"]:
                feature.pop("label", None)
        if actual != expected:
            raise ValueError(f"{field}.document 与优先采用的版本化 document 不一致")


def resolve_build_document(request: BuildRequest) -> CadDocument:
    """Resolve one design and reject contradictory legacy representations."""
    nested = parse_legacy_plan(request.plan)
    top = {field: getattr(request, field) for field in request.model_fields_set if field in {"prompt", "template", "model", "actions"}}
    document = request.document or nested.get("document")
    if document is None:
        prompt = request.prompt or nested.get("prompt", "")
        template = request.template or nested.get("template")
        # Merge partial legacy model assertions to retain the original
        # template/model-only request while checking each source below.
        source_model = {**nested.get("model", {}), **request.model}
        template, model, actions, _ = engine.make_plan(prompt, template, source_model)
        document = make_document(template, model, actions)
    validate_template_document(document)
    validate_source_against_document(top, document, "request")
    validate_source_against_document(nested, document, "plan")
    return document


@app.post("/api/build", response_model=BuildResponse)
def build_model(request: BuildRequest):
    if isinstance(request.document, GenericDocument):
        try:
            if request.plan is not None or request.actions or request.prompt or request.template or request.model:
                raise ValueError("v2 操作图构建只接受 document 和 export，不能混入模板参数")
            return JSONResponse(content=build_generated(request.document, request.export))
        except GenericValidationError as error:
            return generic_invalid(error)
        except ValueError as error:
            return invalid(str(error))
    try:
        document = resolve_build_document(request)
        return BuildResponse(**engine.build(document.template, document.model, exports=request.export, document=document))
    except ModelParameterError as error:
        template = request.document.template if request.document else request.template or (request.plan or {}).get("template") or engine.infer_template(request.prompt or (request.plan or {}).get("prompt", ""))
        return parameter_invalid(error, template)
    except ValueError as error:
        return invalid(str(error))


@app.post("/api/document/validate")
def validate_design(document: CadDocument | GenericDocument):
    if isinstance(document, GenericDocument):
        try:
            validated = validate_generic_document(document)
            return {"valid": True, "document": validated.model_dump(mode="json")}
        except GenericValidationError as error:
            return generic_invalid(error)
    try:
        validate_template_document(document)
        return {"valid": True, "document": document.model_dump(mode="json")}
    except ValueError as error:
        return invalid(str(error))


EXPORT_MEDIA_TYPES = {"step": "model/step", "stl": "model/stl", "glb": "model/gltf-binary", "3mf": "model/3mf", "svg": "image/svg+xml"}


@app.get("/api/cache")
def cache_status():
    """Shape-cache occupancy and hit rate (the numbers behind build timings)."""
    return generated_cache_info()


@app.post("/api/cache/clear")
def cache_clear():
    clear_generated_cache()
    return {"status": "cleared", "cache": generated_cache_info()}


@app.get("/api/export/{build_id}")
def export_file(build_id: str, format: str = Query("step", pattern="^(step|stl|glb|3mf|svg)$")):
    # Only server-issued identifiers can address files. Legacy debug names and
    # arbitrary paths never become a file download endpoint.
    if re.fullmatch(r"[0-9a-f]{12}", build_id) is None:
        raise HTTPException(status_code=404, detail="Export not found")
    path = (engine.EXPORT_DIR / f"{build_id}.{format}").resolve()
    if engine.EXPORT_DIR.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Export not found")
    return FileResponse(path, media_type=EXPORT_MEDIA_TYPES.get(format, "application/octet-stream"), filename=path.name)


@app.post("/api/assembly/build")
def build_assembly_model(request: AssemblyRequest):
    """Build every body, place it, and report exact pair interference volumes."""
    try:
        result = build_assembly(
            [body.model_dump(mode="json") for body in request.bodies],
            request.export,
            request.materials,
            [mate.model_dump(mode="json") for mate in request.mates],
            request.clearanceMm,
            request.explode,
            request.explodeMode,
        )
    except KernelError as error:
        return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [{**error.as_dict(), "severity": "error"}]})
    except ValueError as error:
        return invalid(str(error))
    status_code = 200 if result["status"] == "ok" else 422
    return JSONResponse(status_code=status_code, content=result)


@app.post("/api/concept/build")
def build_concept(request: ConceptBuildRequest):
    """One sentence in, a built concept model out (plans, repairs, falls back to parts)."""
    outcome = concept_build(
        request.prompt,
        attempts=max(1, min(4, request.attempts)),
        exports=tuple(request.export),
        hints=request.hints,
    )
    if outcome["status"] == "ok":
        return JSONResponse(status_code=200, content=outcome)
    status = 422 if (outcome.get("result") or {}).get("diagnostics") or outcome.get("trace") else 400
    return JSONResponse(status_code=status, content=outcome)


@app.get("/api/assembly/export/{build_id}")
def export_assembly(build_id: str, format: str = Query("step", pattern="^(step|stl|glb|3mf|svg)$")):
    if re.fullmatch(r"[0-9a-f]{12}", build_id) is None:
        raise HTTPException(status_code=404, detail="Export not found")
    path = (engine.EXPORT_DIR / f"{build_id}.{format}").resolve()
    if engine.EXPORT_DIR.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Export not found")
    return FileResponse(path, media_type=EXPORT_MEDIA_TYPES.get(format, "application/octet-stream"), filename=f"assembly-{build_id}.{format}")


@app.get("/")
def root():
    return {"service": "aegis-cad", "docs": "/docs", "health": "/api/health"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000)

