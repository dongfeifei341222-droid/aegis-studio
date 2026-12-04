"""Explicit feature contracts and lowering extensions; no model-generated code."""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ..generative_schema import GenericFeature, GenericValidationError, OPS, resolve_params
from .diagnostics import fail
from .model import ParametricFeature
from .sketch_profile import extract_extrusion_profile


@dataclass(frozen=True)
class FeatureSpec:
    type: str
    required: frozenset[str]
    optional: frozenset[str]
    inputsMin: int
    inputsMax: int
    normalize: Callable[[ParametricFeature, Mapping[str, float]], dict[str, Any]]
    lower: Callable  # (feature, resolved params, parent output IDs, new_node, context) -> list[GenericFeature]
    compilerVersion: str = "1"
    sketchesMin: int = 0
    sketchesMax: int = 0
    referenceKinds: frozenset[str] = frozenset()
    referencesMax: int = 0


class FeatureRegistry:
    def __init__(self):
        self._specs: dict[str, FeatureSpec] = {}

    def register(self, spec: FeatureSpec):
        if spec.type in self._specs:
            raise ValueError("Feature type already registered")
        if spec.inputsMin > spec.inputsMax or spec.sketchesMin > spec.sketchesMax:
            raise ValueError("Invalid feature contract")
        self._specs[spec.type] = spec

    def get(self, feature: ParametricFeature) -> FeatureSpec:
        if feature.type not in self._specs:
            fail("UNKNOWN_FEATURE", featureId=feature.id, operation="compile", field="type")
        return self._specs[feature.type]

    def validate(self, feature: ParametricFeature, parameters: Mapping[str, float]) -> dict[str, Any]:
        spec = self.get(feature)
        location = {"featureId": feature.id, "operation": feature.type.replace(".", "_"), "field": "params"}
        if set(feature.params)-spec.required-spec.optional or spec.required-set(feature.params):
            fail("FEATURE_INPUT_INVALID", **location)
        if not spec.inputsMin <= len(feature.inputFeatureIds) <= spec.inputsMax:
            fail("FEATURE_INPUT_INVALID", **{**location, "field": "inputs"})
        if not spec.sketchesMin <= len(feature.inputSketchIds) <= spec.sketchesMax:
            fail("SKETCH_UNSUPPORTED" if spec.sketchesMax == 0 else "FEATURE_INPUT_INVALID", **{**location, "field": "inputSketchIds"})
        # Validate reference existence separately; unsupported refs fail at compile boundary.
        try:
            return spec.normalize(feature, parameters)
        except GenericValidationError as error:
            # resolve_params field names originate in the registered contract.
            field = "params."+error.field if error.field and error.field != "params" else "params"
            fail("PARAMETER_INVALID", **{**location, "field": field})
        except Exception:
            fail("PARAMETER_INVALID", **location)

    def contract(self):
        return {name: {"requiredParams": sorted(s.required), "optionalParams": sorted(s.optional),
                       "inputsMin": s.inputsMin, "inputsMax": s.inputsMax, "sketchesMin": s.sketchesMin,
                       "sketchesMax": s.sketchesMax, "referenceKinds": sorted(s.referenceKinds),
                       "referencesMax": s.referencesMax, "compilerVersion": s.compilerVersion}
                for name, s in sorted(self._specs.items())}


def legacy_registry() -> FeatureRegistry:
    registry = FeatureRegistry()
    for op, (required, optional, low, high) in OPS.items():
        def normalize(feature, parameters, op=op):
            generic = GenericFeature(id="validation", op=op, params=feature.params,
                                     inputs=["input_"+str(i) for i in range(len(feature.inputFeatureIds))])
            return resolve_params(generic, parameters)

        def lower(feature, params, parents, new_node, context=None, op=op):
            return [new_node(op=op, params=copy.deepcopy(params), inputs=parents, suppressed=feature.suppressed)]

        registry.register(FeatureSpec(type="legacy."+op, required=frozenset(required), optional=frozenset(optional),
                                      inputsMin=low, inputsMax=high, normalize=normalize, lower=lower))
    return registry


def _normalize_extrude(feature: ParametricFeature, parameters: Mapping[str, float]) -> dict[str, Any]:
    length = feature.params.get("length")
    if length is None:
        fail("FEATURE_INPUT_INVALID", featureId=feature.id, operation="sketch_extrude", field="params.length")
    try:
        value = float(parameters[length[1:]] if isinstance(length, str) and length.startswith("$") else length)
    except (KeyError, TypeError, ValueError):
        fail("PARAMETER_INVALID", featureId=feature.id, operation="sketch_extrude", field="params.length")
    if not math.isfinite(value) or value <= 0 or value > 2000:
        fail("PARAMETER_INVALID", featureId=feature.id, operation="sketch_extrude", field="params.length")
    symmetric = feature.params.get("symmetric", False)
    if not isinstance(symmetric, bool):
        fail("FEATURE_INPUT_INVALID", featureId=feature.id, operation="sketch_extrude", field="params.symmetric")
    return {"length": value, "symmetric": symmetric}


def _lower_extrude(feature: ParametricFeature, params: Mapping[str, Any], parents, new_node, context=None):
    sketch = (context or {}).get("sketches", {}).get(feature.inputSketchIds[0])
    if sketch is None:
        fail("SKETCH_PROFILE_INVALID", featureId=feature.id, operation="sketch_extrude", phase="compile", field="inputSketchIds")
    profile = extract_extrusion_profile(sketch, (context or {}).get("parameters", {}))
    position_z = profile["supportOffset"] - params["length"] / 2 if params["symmetric"] else profile["supportOffset"]
    height = params["length"]
    base = new_node(op="polygon_extrude", params={"points": profile["outer"], "height": height, "position": [0, 0, position_z]}, inputs=[])
    nodes = [base]
    current = base.id
    for index, hole in enumerate(profile["holes"]):
        if hole["kind"] == "polygon":
            cutter = new_node(op="polygon_extrude", params={"points": hole["points"], "height": height + 2, "position": [0, 0, position_z - 1]}, inputs=[])
        else:
            cutter = new_node(op="cylinder", params={"diameter": hole["radius"] * 2, "height": height + 2, "position": [hole["center"][0], hole["center"][1], position_z - 1], "axis": "Z"}, inputs=[])
        nodes.extend([cutter, new_node(op="cut", params={}, inputs=[current, cutter.id])])
        current = nodes[-1].id
    return nodes


def c_stage_registry() -> FeatureRegistry:
    registry = legacy_registry()
    registry.register(FeatureSpec(type="sketch.extrude", required=frozenset({"length"}), optional=frozenset({"symmetric"}),
                                  inputsMin=0, inputsMax=0, sketchesMin=1, sketchesMax=1,
                                  normalize=_normalize_extrude, lower=_lower_extrude, compilerVersion="c-stage-extrude-1"))
    return registry


DEFAULT_REGISTRY = c_stage_registry()
