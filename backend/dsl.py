"""HTTP contracts, retaining the prototype request fields for migration."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .schema import CadDocument, Diagnostic, OP_PARAMETERS
from .generative_schema import GenericDocument


def reject_nonfinite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite numbers are forbidden")
    if isinstance(value, dict):
        for item in value.values():
            reject_nonfinite(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            reject_nonfinite(item)
    return value


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Action(ApiModel):
    # Legacy operations are accepted at the migration boundary, but cannot
    # become CadDocument operations without canonical template validation.
    op: str = Field(min_length=1, max_length=64)
    id: UUID | None = None
    state: str | None = Field(default=None, max_length=32)
    label: Optional[str] = Field(default=None, max_length=200)
    params: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("op")
    @classmethod
    def known_operation(cls, value: str) -> str:
        if value not in OP_PARAMETERS and value not in {"hole_pattern", "linear_pattern", "circular_pattern", "mirror"}:
            raise ValueError("unsupported operation")
        return value

    @field_validator("params")
    @classmethod
    def finite_parameters(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        return reject_nonfinite(value)


class PlanRequest(ApiModel):
    prompt: str = Field(default="", max_length=10000)
    model: Dict[str, Any] = Field(default_factory=dict)
    template: Optional[Literal["bracket", "flange", "gearbox", "box"]] = None

    @field_validator("model")
    @classmethod
    def finite_model(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        return reject_nonfinite(value)


class BuildRequest(PlanRequest):
    actions: List[Action] = Field(default_factory=list, max_length=64)
    plan: Optional[Dict[str, Any]] = None
    export: List[Literal["mesh", "stl", "step", "glb", "3mf", "svg"]] = Field(default_factory=lambda: ["mesh"], max_length=6)
    document: CadDocument | GenericDocument | None = None

    @field_validator("plan")
    @classmethod
    def finite_plan(cls, value: Dict[str, Any] | None) -> Dict[str, Any] | None:
        return reject_nonfinite(value)


class MeshData(ApiModel):
    vertices: List[List[float]]
    faces: List[List[int]]
    normals: Optional[List[List[float]]] = None
    # Selectable B-Rep edge signatures for selection-scoped edits.  Legacy
    # clients may omit this field; the viewport uses it when present.
    edges: Optional[List[Dict[str, Any]]] = None
    units: Literal["mm"] = "mm"
    coordinateSystem: str = "RH_VIEWPORT"


class PlanResponse(ApiModel):
    template: str
    actions: List[Action]
    warnings: List[str] = Field(default_factory=list)
    model: Dict[str, Any] | None = None
    document: CadDocument | None = None
    diagnostics: List[Diagnostic] = Field(default_factory=list)


class BuildResponse(ApiModel):
    id: str
    template: str
    engine: str
    status: Literal["ok", "degraded", "error"]
    mesh: MeshData
    features: List[Action] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    files: Dict[str, str] = Field(default_factory=dict)
    stats: Dict[str, Any] = Field(default_factory=dict)
    document: CadDocument | None = None
    diagnostics: List[Diagnostic] = Field(default_factory=list)
    featureStates: List[Dict[str, Any]] = Field(default_factory=list)

