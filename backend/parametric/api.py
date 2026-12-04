"""Stateless design protocol and B-stage sketch validation/editing/solving API."""
from __future__ import annotations

from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse

from .compiler import compile_document
from .dependency import plan_changes
from .diagnostics import ParametricError, fail
from .execution import runtime_versions, build_document
from .migration import export_v2, migrate_v2
from .model import document_hash, validate_document
from .registry import DEFAULT_REGISTRY
from .model import Sketch, validate_sketch_workspace
from .sketch_model import validate_sketch_structure, parameter_context
from .sketch_solver import solve_sketch, SOLVER_VERSION
from .sketch_editor import edit_sketch

router = APIRouter(prefix="/api/parametric", tags=["parametric-B"])


def _response(action):
    try:
        return action()
    except ParametricError as error:
        return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [error.as_dict()]})
    except Exception:
        error = ParametricError("DOCUMENT_INVALID")
        return JSONResponse(status_code=422, content={"status": "error", "diagnostics": [error.as_dict()]})


@router.get("/contract")
def contract():
    contract = DEFAULT_REGISTRY.contract()
    legacy_features = {name: value for name, value in contract.items() if name.startswith("legacy.")}
    design_features = {name: value for name, value in contract.items() if not name.startswith("legacy.")}
    return {"schemaVersion": "2.1", "stage": "C", "features": legacy_features, "designFeatures": design_features,
            "executionSchema": "2.0", "stableIds": "UUID persisted in v2.1 document; executionNodeId is temporary",
            "capabilities": {"sketchSolving": True, "sketchExtrude": True, "topologyResolution": False, "persistedUndoSnapshots": False,
                             "transactionCore": True, "parametricWorkbench": False, "sketchWorkbench": True,
                             "designFeatures": ["sketch.extrude"],
                             "sketchEntities": ["line", "arc", "circle", "point"],
                             "sketchConstraints": ["coincident", "horizontal", "vertical", "parallel", "perpendicular", "tangent", "equal", "distance", "horizontalDistance", "verticalDistance", "radius", "diameter", "angle", "symmetry", "pointOnObject", "fix"],
                             "solverVersion": SOLVER_VERSION}}


@router.post("/validate")
def validate(value: dict = Body(...)):
    def action():
        doc = validate_document(value)
        return {"valid": True, "document": doc.model_dump(mode="json"), "designHash": document_hash(doc)}
    return _response(action)


@router.post("/migrate")
def migrate(value: dict = Body(...)):
    return _response(lambda: {"document": migrate_v2(value).model_dump(mode="json")})


@router.post("/export-v2")
def legacy(value: dict = Body(...)):
    return _response(lambda: {"document": export_v2(value).model_dump(mode="json")})


@router.post("/compile")
def compile_design(value: dict = Body(...)):
    return _response(lambda: compile_document(value).as_dict())


@router.post("/build")
def build_design(value: dict = Body(...)):
    """Compile and execute a design document atomically in the local kernel."""
    def action():
        result = build_document(value)
        # Design builds expose the mesh made from the exact B-Rep that was
        # validated and committed. This keeps the parametric endpoint usable
        # by the same Three.js viewport as the legacy execution endpoint.
        from ..engine import adapter, _kernel_lock
        with _kernel_lock:
            mesh = adapter.tessellate(result.shape)
        return {"status": "succeeded", "stats": result.stats, "mesh": mesh,
                "featureStates": result.featureStates, "cacheKeys": result.cacheKeys,
                "runtimeVersions": result.versions.__dict__}
    return _response(action)


@router.post("/changes")
def changes(value: dict = Body(...)):
    def action():
        if set(value)-{"previous", "document"} or "document" not in value:
            fail("DOCUMENT_INVALID", field="document")
        current = validate_document(value["document"])
        previous = validate_document(value["previous"]) if value.get("previous") is not None else None
        # Runtime versions are authoritative; clients cannot invent kernel versions.
        return plan_changes(previous, current, runtime_versions()).as_dict()
    return _response(action)


@router.post("/sketch/validate")
def validate_sketch(value: dict = Body(...)):
    def action():
        if set(value) - {"sketch", "parameters", "parameterExpressions"} or "sketch" not in value:
            fail("SKETCH_ENTITY_INVALID", phase="validate", field="sketch")
        parameters = parameter_context(value.get("parameters", {}), value.get("parameterExpressions", {}))
        sketch = validate_sketch_structure(value["sketch"], parameters)
        return {"valid": True, "sketch": sketch.model_dump(mode="json"), "parameters": parameters}
    return _response(action)


@router.post("/sketch/solve")
def solve_sketch_api(value: dict = Body(...)):
    def action():
        if set(value) - {"sketch", "parameters", "parameterExpressions", "tolerance", "maxIterations"} or "sketch" not in value:
            fail("SKETCH_ENTITY_INVALID", phase="validate", field="sketch")
        parameters = parameter_context(value.get("parameters", {}), value.get("parameterExpressions", {}))
        result = solve_sketch(value["sketch"], parameters=parameters,
                              tolerance=float(value.get("tolerance", 0.01)),
                              max_iterations=int(value.get("maxIterations", 300)))
        return result.as_dict()
    return _response(action)


@router.post("/sketch/edit")
def edit_sketch_api(value: dict = Body(...)):
    def action():
        if set(value) - {"sketch", "command", "parameters", "parameterExpressions"} or "sketch" not in value or "command" not in value:
            fail("SKETCH_EDIT_INVALID", phase="validate", field="request")
        parameters = parameter_context(value.get("parameters", {}), value.get("parameterExpressions", {}))
        edited = edit_sketch(value["sketch"], value["command"], parameters=parameters)
        return {"valid": True, "sketch": edited.model_dump(mode="json")}
    return _response(action)


@router.post("/sketch/workspace/validate")
def validate_sketch_workspace_api(value: dict = Body(...)):
    return _response(lambda: {"valid": True, "workspace": validate_sketch_workspace(value).model_dump(mode="json")})


@router.post("/sketch/workspace/solve")
def solve_sketch_workspace_api(value: dict = Body(...)):
    def action():
        workspace = validate_sketch_workspace(value)
        parameters = parameter_context(workspace.parameters, workspace.parameterExpressions)
        solved = workspace.model_copy(deep=True)
        results = []
        for index, sketch in enumerate(solved.sketches):
            result = solve_sketch(sketch, parameters=parameters, tolerance=0.01)
            solved.sketches[index] = result.sketch
            results.append(result.as_dict())
        solved.revision += 1
        solved = validate_sketch_workspace(solved)
        return {"workspace": solved.model_dump(mode="json"), "results": results}
    return _response(action)
