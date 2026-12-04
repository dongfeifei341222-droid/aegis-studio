"""Versioned, code-free design documents for Aegis template Alpha.

Features describe the canonical operations of a supported template.  This is
not a general-purpose CadQuery program or an arbitrary feature interpreter.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Template = Literal["bracket", "flange", "gearbox", "box"]
Operation = Literal[
    "create_sketch", "extrude", "extrude_wall", "rib", "fillet",
    "hole_wizard", "revolve", "flange", "keyway", "shell", "boss", "create_box",
]
_NAMESPACE = UUID("f480063f-c562-5d8f-845a-850460c7a797")

MODEL_DEFAULTS: dict[str, dict[str, float | int]] = {
    "bracket": {
        "width": 120.0, "depth": 80.0, "height": 8.0,
        "wallHeight": 90.0, "wallThickness": 8.0, "radius": 6.0,
        "holeDiameter": 10.0, "holeCount": 4, "spacingX": 80.0,
        "spacingY": 40.0, "ribCount": 2,
    },
    "flange": {
        "shaftLength": 180.0, "shaftDiameter": 30.0,
        "flangeDiameter": 60.0, "flangeThickness": 12.0,
        "holeDiameter": 8.0, "holeCount": 6, "pitchDiameter": 45.0,
        "keyWidth": 8.0, "keyDepth": 4.0, "keyLength": 50.0,
    },
    "gearbox": {
        "width": 160.0, "depth": 120.0, "height": 80.0,
        "wallThicknessBox": 6.0, "radius": 3.0, "holeDiameter": 10.0,
    },
    "box": {"width": 120.0, "depth": 80.0, "height": 40.0},
}

# public contract: (minimum, maximum, integer).  Dimensions are millimetres.
PARAMETER_SPECS: dict[str, tuple[float, float, bool]] = {
    key: (0.1, 2000.0, False)
    for model in MODEL_DEFAULTS.values() for key in model
}
PARAMETER_SPECS.update({
    "radius": (0.0, 1000.0, False),
    "holeCount": (0.0, 16.0, True),
    "ribCount": (0.0, 16.0, True),
})

OP_PARAMETERS: dict[str, set[str]] = {
    "create_sketch": {"profile", "plane", "width", "depth", "height"},
    "extrude": {"distance"},
    "extrude_wall": {"wallHeight", "thickness"},
    "rib": {"count", "thickness"},
    "fillet": {"radius"},
    "hole_wizard": {"diameter", "count", "depth", "pattern", "spacingX", "spacingY", "pitchDiameter"},
    "revolve": {"diameter", "length", "axis"},
    "flange": {"diameter", "thickness", "count"},
    "keyway": {"width", "depth", "length"},
    "shell": {"thickness", "openFace"},
    "boss": {"count", "diameter", "holeDiameter", "height"},
    "create_box": {"width", "depth", "height"},
}
_ENUM_PARAMETERS: dict[str, set[str]] = {
    "profile": {"rectangle", "rounded rectangle"},
    "plane": {"XY", "XZ", "YZ"}, "axis": {"X", "Y", "Z"},
    "pattern": {"rectangular", "linear", "circular"},
    "openFace": {"top"},
}


class ModelParameterError(ValueError):
    """A legal numeric input outside the model's engineering domain."""

    def __init__(self, field: str, message: str, code: str = "PARAM_OUT_OF_RANGE",
                 operation: str | None = None):
        super().__init__(message)
        self.field = field
        self.message = message
        self.code = code
        self.operation = operation


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, not boolean")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{name} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def validate_model(template: str, model: Mapping[str, Any] | None) -> dict[str, float | int]:
    """Normalize template parameters; discard unrelated legacy UI parameters.

    A persisted CadDocument is stricter: its model validator also rejects any
    discarded keys.  Limits protect the supported engineering domain, while
    a valid model may still fail a genuine OCCT operation with diagnostics.
    """
    if template not in MODEL_DEFAULTS:
        raise ValueError(f"unsupported template: {template}")
    if model is not None and not isinstance(model, Mapping):
        raise ValueError("model must be an object")
    normalized: dict[str, float | int] = dict(MODEL_DEFAULTS[template])
    for key in normalized:
        value = (model or {}).get(key, normalized[key])
        number = _finite_number(value, key)
        low, high, integer = PARAMETER_SPECS[key]
        if number < low or number > high:
            raise ModelParameterError(key, f"{key} must be between {low:g} and {high:g}")
        if integer and not number.is_integer():
            raise ModelParameterError(key, f"{key} must be an integer")
        normalized[key] = int(number) if integer else (0.0 if number == 0 else number)

    if template == "bracket":
        if normalized["wallThickness"] >= normalized["width"]:
            raise ModelParameterError("wallThickness", "wallThickness must be less than width")
        if normalized["radius"] >= min(normalized["width"], normalized["depth"]) / 2:
            raise ModelParameterError("radius", "radius must be smaller than half the shortest plate side")
        if normalized["holeCount"] not in {0, 1, 2, 4}:
            raise ModelParameterError("holeCount", "bracket holeCount must be 0, 1, 2, or 4")
        if normalized["holeCount"]:
            if normalized["spacingX"] + normalized["holeDiameter"] + 2 * normalized["wallThickness"] >= normalized["width"]:
                raise ModelParameterError("spacingX", "hole pattern must clear the upright wall and plate X boundary")
            if normalized["spacingY"] + normalized["holeDiameter"] >= normalized["depth"]:
                raise ModelParameterError("spacingY", "hole pattern must remain inside the plate Y boundary")
    elif template == "flange":
        if normalized["flangeDiameter"] <= normalized["shaftDiameter"]:
            raise ModelParameterError("flangeDiameter", "flangeDiameter must exceed shaftDiameter")
        if 2 * normalized["flangeThickness"] >= normalized["shaftLength"]:
            raise ModelParameterError("flangeThickness", "two flanges must leave a shaft section between them")
        if normalized["keyWidth"] >= normalized["shaftDiameter"]:
            raise ModelParameterError("keyWidth", "keyway width/depth must fit the shaft")
        if normalized["keyDepth"] >= normalized["shaftDiameter"] / 2:
            raise ModelParameterError("keyDepth", "keyway width/depth must fit the shaft")
        if normalized["keyLength"] > normalized["shaftLength"] - 2 * normalized["flangeThickness"]:
            raise ModelParameterError("keyLength", "keyLength must fit between the flanges")
        if normalized["holeCount"]:
            if normalized["pitchDiameter"] - normalized["holeDiameter"] <= normalized["shaftDiameter"]:
                raise ModelParameterError("pitchDiameter", "circular holes must clear the shaft")
            if normalized["pitchDiameter"] + normalized["holeDiameter"] >= normalized["flangeDiameter"]:
                raise ModelParameterError("pitchDiameter", "circular holes must remain inside the flange")
            if normalized["holeCount"] > 1:
                centre_distance = normalized["pitchDiameter"] * math.sin(math.pi / normalized["holeCount"])
                if centre_distance <= normalized["holeDiameter"]:
                    raise ModelParameterError("holeDiameter", "circular holes must not overlap")
    elif template == "gearbox":
        wall = normalized["wallThicknessBox"]
        if wall < 2.0:
            raise ModelParameterError("wallThicknessBox", f"壳体壁厚为 {wall:g} mm，低于最小制造壁厚 2 mm；请将壁厚设为至少 2 mm")
        if 2 * wall >= min(normalized["width"], normalized["depth"]) or wall >= normalized["height"]:
            raise ModelParameterError("wallThicknessBox", "wallThicknessBox must leave a positive inner cavity")
        if normalized["radius"] >= min(normalized["width"], normalized["depth"], normalized["height"]) / 2:
            raise ModelParameterError("radius", "radius must be smaller than half the shortest housing dimension")
    return normalized


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Reference(StrictModel):
    featureId: UUID
    kind: Literal["feature", "face", "edge", "vertex", "plane"] = "feature"
    selector: str | None = Field(default=None, max_length=128)


class Diagnostic(StrictModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")
    severity: Literal["info", "warning", "error"] = "error"
    featureId: UUID | None = None
    operation: str | None = Field(default=None, max_length=64)
    field: str | None = Field(default=None, max_length=256)
    message: str = Field(min_length=1, max_length=2000)
    suggestion: str = Field(default="", max_length=2000)


class Feature(StrictModel):
    id: UUID
    op: Operation
    label: str | None = Field(default=None, max_length=200)
    parentIds: list[UUID] = Field(default_factory=list, max_length=64)
    parameters: dict[str, Any] = Field(default_factory=dict)
    references: list[Reference] = Field(default_factory=list, max_length=64)
    state: Literal["active", "suppressed"] = "active"

    @model_validator(mode="after")
    def check_parameters(self) -> "Feature":
        unknown = set(self.parameters) - OP_PARAMETERS[self.op]
        if unknown:
            raise ValueError(f"unknown {self.op} parameters: {', '.join(sorted(unknown))}")
        normalized: dict[str, Any] = {}
        for key, value in self.parameters.items():
            if key in _ENUM_PARAMETERS:
                if not isinstance(value, str) or value not in _ENUM_PARAMETERS[key]:
                    raise ValueError(f"unsupported {key}: {value}")
                normalized[key] = value
                continue
            if key == "depth" and value == "through":
                normalized[key] = value
                continue
            number = _finite_number(value, f"{self.op}.{key}")
            if key == "count":
                if not number.is_integer() or number < 0 or number > 16:
                    raise ValueError("count must be an integer between 0 and 16")
                normalized[key] = int(number)
            else:
                minimum = 0 if key == "radius" else 0.1
                if number < minimum or number > 2000:
                    raise ValueError(f"{self.op}.{key} must be between {minimum} and 2000")
                normalized[key] = 0.0 if number == 0 else number
        self.parameters = normalized
        return self


class CadDocument(StrictModel):
    schemaVersion: Literal["1.0"]
    documentId: UUID
    units: Literal["mm"] = "mm"
    coordinateSystem: Literal["RH_Z_UP"] = "RH_Z_UP"
    tolerance: float = Field(default=0.01, gt=0, le=0.1)
    template: Template
    model: dict[str, Any]
    features: list[Feature] = Field(min_length=1, max_length=64)

    @field_validator("tolerance", mode="before")
    @classmethod
    def finite_tolerance(cls, value: Any) -> float:
        return _finite_number(value, "tolerance")

    @model_validator(mode="after")
    def validate_document(self) -> "CadDocument":
        if unknown := set(self.model) - set(MODEL_DEFAULTS[self.template]):
            raise ValueError(f"unknown {self.template} model parameters: {', '.join(sorted(unknown))}")
        self.model = validate_model(self.template, self.model)
        by_id = {feature.id: feature for feature in self.features}
        if len(by_id) != len(self.features):
            raise ValueError("duplicate feature id")
        for feature in self.features:
            if len(set(feature.parentIds)) != len(feature.parentIds):
                raise ValueError("duplicate parent feature id")
            if any(parent not in by_id for parent in feature.parentIds):
                raise ValueError("unknown parent feature id")
            if any(reference.featureId not in by_id for reference in feature.references):
                raise ValueError("unknown reference feature id")
        visiting: set[UUID] = set()
        visited: set[UUID] = set()

        def visit(feature_id: UUID) -> None:
            if feature_id in visiting:
                raise ValueError("cyclic feature dependency")
            if feature_id in visited:
                return
            visiting.add(feature_id)
            for parent in by_id[feature_id].parentIds:
                visit(parent)
            visiting.remove(feature_id)
            visited.add(feature_id)

        for feature_id in by_id:
            visit(feature_id)
        return self


def canonical_json(document: CadDocument | Mapping[str, Any]) -> str:
    """Stable canonical JSON; invalid/non-finite design documents are rejected."""
    payload = document.model_dump(mode="python") if isinstance(document, CadDocument) else document
    validated = CadDocument.model_validate(payload)
    return json.dumps(validated.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def design_hash(document: CadDocument | Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()


def make_document(template: str, model: Mapping[str, Any] | None,
                  actions: Iterable[Any], document_id: UUID | str | None = None) -> CadDocument:
    """Convert a trusted canonical template plan into a versioned document.

    The caller must compare supplied features with its canonical template plan
    before execution.  IDs are stable per template/op/index across parameter
    edits; preserve documentId when editing an existing saved design.
    """
    normalized = validate_model(template, model)
    features: list[Feature] = []
    for index, action in enumerate(actions):
        payload = action.model_dump() if isinstance(action, BaseModel) else dict(action)
        unknown = set(payload) - {"op", "label", "params", "id", "state"}
        if unknown:
            raise ValueError(f"unknown action fields: {', '.join(sorted(unknown))}")
        op = payload.get("op")
        feature_id = uuid5(_NAMESPACE, f"{template}/{index}/{op}")
        features.append(Feature(
            id=feature_id, op=op, label=payload.get("label"),
            parentIds=[features[-1].id] if features else [],
            parameters=payload.get("params", {}),
        ))
        if len(features) > 64:
            raise ValueError("maximum 64 features per document")
    identity = json.dumps({"template": template, "model": normalized,
                           "features": [f.model_dump(mode="json") for f in features]},
                          sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    resolved_id = UUID(str(document_id)) if document_id is not None else uuid5(_NAMESPACE, identity)
    return CadDocument(schemaVersion="1.0", documentId=resolved_id, template=template, model=normalized, features=features)


def load_document(value: str | bytes | Mapping[str, Any]) -> CadDocument:
    if isinstance(value, (str, bytes)):
        # parse_constant explicitly rejects JSON's nonstandard NaN/Infinity.
        def invalid_constant(constant: str) -> None:
            raise ValueError(f"non-finite JSON constant: {constant}")
        value = json.loads(value, parse_constant=invalid_constant)
    return CadDocument.model_validate(value)


def save_document(document: CadDocument, path: str | Path) -> None:
    Path(path).write_text(canonical_json(document) + "\n", encoding="utf-8")

