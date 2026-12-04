"""Persistent v2.1 design data, independent of execution nodes and OCCT."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Annotated, Any, Literal, Mapping
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from ..generative_schema import GenericValidationError, IDENTIFIER, resolve_document_parameters
from .diagnostics import ParametricError, fail

ID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
StableId = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
ParameterName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")]
Scalar = float | Annotated[str, StringConstraints(pattern=r"^\$[A-Za-z][A-Za-z0-9_\-]{0,63}$")]
Vec2 = Annotated[list[Scalar], Field(min_length=2, max_length=2)]
Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]


def new_id() -> str:
    return str(uuid4())


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, validate_default=True, revalidate_instances="always")


class LineGeometry(StrictModel):
    start: Vec2
    end: Vec2


class CircleGeometry(StrictModel):
    center: Vec2
    radius: Scalar


class ArcGeometry(CircleGeometry):
    startAngle: Scalar
    endAngle: Scalar


class PointGeometry(StrictModel):
    point: Vec2


class EntityBase(StrictModel):
    id: StableId = Field(default_factory=new_id)
    construction: bool = False


class LineEntity(EntityBase):
    kind: Literal["line"]
    geometry: LineGeometry


class CircleEntity(EntityBase):
    kind: Literal["circle"]
    geometry: CircleGeometry


class ArcEntity(EntityBase):
    kind: Literal["arc"]
    geometry: ArcGeometry


class PointEntity(EntityBase):
    kind: Literal["point"]
    geometry: PointGeometry


SketchEntity = Annotated[LineEntity | CircleEntity | ArcEntity | PointEntity, Field(discriminator="kind")]
ConstraintKind = Literal["coincident", "horizontal", "vertical", "parallel", "perpendicular", "tangent", "equal", "distance", "horizontalDistance", "verticalDistance", "radius", "diameter", "angle", "symmetry", "pointOnObject", "fix"]


class SketchConstraint(StrictModel):
    id: StableId = Field(default_factory=new_id)
    kind: ConstraintKind
    entities: list[StableId] = Field(min_length=1, max_length=4)
    # Optional endpoint/center selectors.  The initial UI uses conventional
    # defaults when this is omitted, while saved selectors remain stable IDs.
    subElements: list[str] = Field(default_factory=list, max_length=4)
    value: Scalar | None = None


class PlaneSupport(StrictModel):
    kind: Literal["plane"] = "plane"
    plane: Literal["XY", "XZ", "YZ"] = "XY"
    offset: Scalar = 0.0


class ReferenceSupport(StrictModel):
    kind: Literal["reference"]
    referenceId: StableId


class SolverState(StrictModel):
    # A saved result is advisory. Every build must solve the source again.
    status: Literal["not_solved", "solved", "under_constrained", "over_constrained", "inconsistent", "failed"] = "not_solved"
    degreesOfFreedom: int | None = Field(default=None, ge=0)
    residual: float | None = Field(default=None, ge=0)
    iterations: int = Field(default=0, ge=0)
    version: str | None = Field(default=None, max_length=64)
    failedConstraintIds: list[StableId] = Field(default_factory=list, max_length=128)
    redundantConstraintIds: list[StableId] = Field(default_factory=list, max_length=128)


class Sketch(StrictModel):
    id: StableId = Field(default_factory=new_id)
    name: str = Field(default="草图", min_length=1, max_length=160)
    units: Literal["mm"]
    support: Annotated[PlaneSupport | ReferenceSupport, Field(discriminator="kind")] = Field(default_factory=PlaneSupport)
    entities: list[SketchEntity] = Field(default_factory=list, max_length=512)
    constraints: list[SketchConstraint] = Field(default_factory=list, max_length=1024)
    solver: SolverState = Field(default_factory=SolverState)


class SketchWorkspace(StrictModel):
    """Editable B-stage file; has no pretend output solid or preset feature."""
    schemaVersion: Literal["sketch-1.0"] = "sketch-1.0"
    documentId: StableId = Field(default_factory=new_id)
    name: str = Field(default="草图设计", min_length=1, max_length=160)
    units: Literal["mm"]
    revision: int = Field(default=0, ge=0)
    parameters: dict[ParameterName, float] = Field(default_factory=dict, max_length=128)
    parameterExpressions: dict[ParameterName, Any] = Field(default_factory=dict, max_length=64)
    readOnlyParameters: list[ParameterName] = Field(default_factory=list, max_length=128)
    sketches: list[Sketch] = Field(default_factory=list, max_length=64)


def validate_sketch_workspace(value: SketchWorkspace | Mapping[str, Any]) -> SketchWorkspace:
    """Validate a standalone sketch file without pretending it is a solid."""
    try:
        raw = value.model_dump(mode="json") if isinstance(value, SketchWorkspace) else copy.deepcopy(value)
        if isinstance(raw, dict) and isinstance(raw.get("parameters"), dict):
            for name, item in raw["parameters"].items():
                if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(float(item)):
                    fail("PARAMETER_INVALID", field="parameters")
        if not isinstance(raw, dict) or "documentId" not in raw:
            fail("DOCUMENT_INVALID", field="documentId")
        for sketch in raw.get("sketches", []) if isinstance(raw.get("sketches", []), list) else []:
            if not isinstance(sketch, dict) or "id" not in sketch:
                fail("DOCUMENT_INVALID", field="sketches.id")
            for collection in ("entities", "constraints"):
                for item in sketch.get(collection, []) if isinstance(sketch.get(collection, []), list) else []:
                    if not isinstance(item, dict) or "id" not in item:
                        fail("DOCUMENT_INVALID", field=f"sketches.{collection}.id")
        workspace = SketchWorkspace.model_validate(raw)
        objects = [workspace.documentId]
        parameters = resolve_document_parameters(workspace)
        if len(set(workspace.readOnlyParameters)) != len(workspace.readOnlyParameters) or any(name not in workspace.parameters for name in workspace.readOnlyParameters):
            fail("PARAMETER_INVALID", field="readOnlyParameters")
        from .sketch_model import validate_sketch_structure
        for sketch in workspace.sketches:
            objects.append(sketch.id)
            objects.extend(entity.id for entity in sketch.entities)
            objects.extend(constraint.id for constraint in sketch.constraints)
            validate_sketch_structure(sketch, parameters)
        if len(objects) != len(set(objects)):
            fail("DUPLICATE_ID", field="id")
        return workspace
    except ParametricError:
        raise
    except GenericValidationError:
        fail("PARAMETER_INVALID", field="parameterExpressions")
    except (ValidationError, ValueError, TypeError, OverflowError):
        fail("DOCUMENT_INVALID", field="sketchWorkspace")


class GeometrySignature(StrictModel):
    curve: Literal["line", "circle", "arc", "bspline"] | None = None
    surface: Literal["plane", "cylinder", "cone", "sphere", "torus", "bspline"] | None = None
    lengthMm: float | None = Field(default=None, ge=0)
    radiusMm: float | None = Field(default=None, ge=0)
    areaMm2: float | None = Field(default=None, ge=0)
    direction: Vec3 | None = None
    midpointMm: Vec3 | None = None
    adjacentFaces: list[str] = Field(default_factory=list, max_length=64)


class Lineage(StrictModel):
    featureId: StableId
    kind: Literal["generated", "modified", "deleted"]


class ReferenceResolution(StrictModel):
    status: Literal["unresolved", "resolved", "lost", "ambiguous", "blocked"] = "unresolved"
    confidence: float = Field(default=0.0, ge=0, le=1)


class Reference(StrictModel):
    id: StableId = Field(default_factory=new_id)
    ownerFeatureId: StableId
    sourceFeatureId: StableId
    kind: Literal["face", "edge", "vertex"]
    persistentKey: str | None = Field(default=None, max_length=200)
    geometrySignature: GeometrySignature = Field(default_factory=GeometrySignature)
    lineage: list[Lineage] = Field(default_factory=list, max_length=128)
    resolution: ReferenceResolution = Field(default_factory=ReferenceResolution)


class ParametricFeature(StrictModel):
    id: StableId = Field(default_factory=new_id)
    type: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.]*$")
    name: str = Field(default="特征", min_length=1, max_length=160)
    params: dict[str, Any] = Field(default_factory=dict, max_length=64)
    inputFeatureIds: list[StableId] = Field(default_factory=list, max_length=64)
    inputSketchIds: list[StableId] = Field(default_factory=list, max_length=16)
    inputReferenceIds: list[StableId] = Field(default_factory=list, max_length=64)
    suppressed: bool = False
    copiedFrom: StableId | None = None
    legacyNodeId: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_\-]*$")


class EditCommand(StrictModel):
    kind: Literal["set_parameter", "set_expression", "rename_feature", "update_feature", "add_feature", "delete_feature", "copy_feature", "move_feature", "set_suppressed", "set_output", "put_sketch", "delete_sketch", "put_reference", "delete_reference"]
    targetId: StableId | None = None
    parameter: ParameterName | None = None
    value: Any = None
    feature: ParametricFeature | None = None
    sketch: Sketch | None = None
    reference: Reference | None = None
    afterId: StableId | None = None
    createdId: StableId | None = None


class TransactionMetadata(StrictModel):
    id: StableId = Field(default_factory=new_id)
    event: Literal["commit", "undo", "redo"]
    baseRevision: int = Field(ge=0)
    revision: int = Field(ge=1)
    beforeHash: str = Field(pattern=r"^[0-9a-f]{64}$")
    afterHash: str = Field(pattern=r"^[0-9a-f]{64}$")
    commands: list[EditCommand] = Field(default_factory=list, max_length=256)
    targetTransactionId: StableId | None = None


class DesignDocument(StrictModel):
    schemaVersion: Literal["2.1"] = "2.1"
    documentId: StableId = Field(default_factory=new_id)
    name: str = Field(default="参数化零件", min_length=1, max_length=160)
    units: Literal["mm"]
    coordinateSystem: Literal["RH_Z_UP"] = "RH_Z_UP"
    tolerance: float = Field(default=0.01, ge=0.001, le=1)
    revision: int = Field(default=0, ge=0)
    parameters: dict[ParameterName, float] = Field(default_factory=dict, max_length=128)
    parameterExpressions: dict[ParameterName, Any] = Field(default_factory=dict, max_length=64)
    readOnlyParameters: list[ParameterName] = Field(default_factory=list, max_length=128)
    sketches: list[Sketch] = Field(default_factory=list, max_length=64)
    features: list[ParametricFeature] = Field(min_length=1, max_length=64)
    references: list[Reference] = Field(default_factory=list, max_length=512)
    history: list[TransactionMetadata] = Field(default_factory=list, max_length=256)
    retiredIds: list[StableId] = Field(default_factory=list, max_length=8192)
    outputFeatureId: StableId

    @field_validator("parameters", mode="before")
    @classmethod
    def finite_parameters(cls, values):
        if not isinstance(values, dict):
            fail("PARAMETER_INVALID", field="parameters")
        for name, value in values.items():
            if not isinstance(name, str) or not IDENTIFIER.fullmatch(name) or isinstance(value, bool) or not isinstance(value, (int, float)):
                fail("PARAMETER_INVALID", field="parameters")
            try:
                finite = math.isfinite(value)
            except (ValueError, OverflowError):
                finite = False
            if not finite:
                fail("PARAMETER_INVALID", field="parameters")
        return values

def object_ids(doc: DesignDocument) -> set[str]:
    return {f.id for f in doc.features} | {r.id for r in doc.references} | {s.id for s in doc.sketches} | {e.id for s in doc.sketches for e in s.entities} | {c.id for s in doc.sketches for c in s.constraints}


def _check_finite(value: Any, depth=0):
    if depth > 20:
        fail("DOCUMENT_INVALID")
    if isinstance(value, float) and not math.isfinite(value):
        fail("PARAMETER_INVALID", field="parameters")
    if isinstance(value, dict):
        for item in value.values():
            _check_finite(item, depth+1)
    elif isinstance(value, list):
        for item in value:
            _check_finite(item, depth+1)


def validate_document(value: DesignDocument | Mapping[str, Any], *, registry=None) -> DesignDocument:
    """Structural + registered type + graph validation, before any OCCT call."""
    try:
        raw = value.model_dump(mode="json") if isinstance(value, DesignDocument) else copy.deepcopy(value)
        _check_finite(raw)
        # Constructors mint IDs once; a wire document must already contain them.
        # Validation must never change identity on each load of the same JSON.
        if not isinstance(raw, dict) or "documentId" not in raw:
            fail("DOCUMENT_INVALID", field="documentId")
        supplied_parameters = raw.get("parameters", {})
        if isinstance(supplied_parameters, dict):
            for name, item in supplied_parameters.items():
                if isinstance(item, bool) or not isinstance(item, (int, float)):
                    fail("PARAMETER_INVALID", field="parameters")
        for collection in ("features", "sketches", "references", "history"):
            for item in raw.get(collection, []) if isinstance(raw.get(collection, []), list) else []:
                if not isinstance(item, dict) or "id" not in item:
                    fail("DOCUMENT_INVALID", field=collection+".id")
                if collection == "sketches":
                    for children in ("entities", "constraints"):
                        for child in item.get(children, []) if isinstance(item.get(children, []), list) else []:
                            if not isinstance(child, dict) or "id" not in child:
                                fail("DOCUMENT_INVALID", field="sketches."+children+".id")
        doc = DesignDocument.model_validate(raw)
        objects = [doc.documentId] + [f.id for f in doc.features] + [r.id for r in doc.references]
        for sketch in doc.sketches:
            objects += [sketch.id] + [e.id for e in sketch.entities] + [c.id for c in sketch.constraints]
            entity_ids = {e.id for e in sketch.entities}
            for constraint in sketch.constraints:
                if len(set(constraint.entities)) != len(constraint.entities) or any(i not in entity_ids for i in constraint.entities):
                    fail("DOCUMENT_INVALID", field="sketches.constraints.entities")
        objects += [h.id for h in doc.history]
        if len(objects) != len(set(objects)) or len(doc.retiredIds) != len(set(doc.retiredIds)):
            fail("DUPLICATE_ID", field="id")
        if set(objects) & set(doc.retiredIds):
            fail("ID_REUSED", field="retiredIds")
        parameters = resolve_document_parameters(doc)
        if len(set(doc.readOnlyParameters)) != len(doc.readOnlyParameters) or any(p not in doc.parameters for p in doc.readOnlyParameters):
            fail("PARAMETER_INVALID", field="readOnlyParameters")
        from .registry import DEFAULT_REGISTRY
        active_registry = registry or DEFAULT_REGISTRY
        from .sketch_model import validate_sketch_structure
        for sketch in doc.sketches:
            try:
                validate_sketch_structure(sketch, parameters)
            except ParametricError as error:
                # The document boundary keeps the generic A-stage parameter
                # error contract; direct sketch API calls retain the detailed
                # B-stage SKETCH_PARAMETER_INVALID code.
                if error.diagnostic.code == "SKETCH_PARAMETER_INVALID":
                    fail("PARAMETER_INVALID", field="sketches")
                raise
        for feature in doc.features:
            active_registry.validate(feature, parameters)
        from .dependency import DependencyGraph
        DependencyGraph(doc)
        nodes = {f.id: f for f in doc.features}
        if doc.outputFeatureId not in nodes or nodes[doc.outputFeatureId].suppressed:
            fail("OUTPUT_INVALID", field="outputFeatureId", featureId=doc.outputFeatureId)
        return doc
    except ParametricError:
        raise
    except GenericValidationError:
        fail("PARAMETER_INVALID", field="parameterExpressions")
    except ValidationError as error:
        # Use structural locations only: extra keys and dict keys are user data.
        first = error.errors(include_input=False, include_context=False, include_url=False)[0]
        location = list(first["loc"])
        fid = None
        op = "validate"
        if len(location) >= 2 and location[0] == "features" and isinstance(location[1], int):
            index = location[1]
            features = raw.get("features", []) if isinstance(raw, dict) else []
            if isinstance(features, list) and index < len(features) and isinstance(features[index], dict):
                candidate = features[index]
                import re
                if isinstance(candidate.get("id"), str) and re.fullmatch(ID_PATTERN, candidate["id"]):
                    fid = candidate["id"]
                # Expose only registered operation names, never rejected text.
                from .registry import DEFAULT_REGISTRY
                if isinstance(candidate.get("type"), str) and candidate["type"] in DEFAULT_REGISTRY.contract():
                    op = candidate["type"].replace(".", "_")
        known_fields = set(DesignDocument.model_fields) | set(ParametricFeature.model_fields) | set(Sketch.model_fields)
        safe_parts = []
        for part in location:
            if isinstance(part, int):
                safe_parts.append(str(part))
            elif part in known_fields:
                safe_parts.append(part)
            else:
                break
        fail("DOCUMENT_INVALID", featureId=fid, operation=op, field=".".join(safe_parts) or "document")
    except (ValueError, TypeError, OverflowError, RecursionError):
        # Pydantic errors contain arbitrary keys, values and ctx.error. No echo.
        fail("DOCUMENT_INVALID")


def document_hash(doc: DesignDocument) -> str:
    """Design content hash; audit log and monotonic revision are separate."""
    raw = doc.model_dump(mode="json", exclude={"history", "revision", "retiredIds"})
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def copy_feature(feature: ParametricFeature) -> ParametricFeature:
    """Reference ownership is handled by the transaction that inserts this copy."""
    return feature.model_copy(deep=True, update={"id": new_id(), "copiedFrom": feature.id, "legacyNodeId": None})
