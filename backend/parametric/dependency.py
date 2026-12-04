"""Graph, dirty explanations and versioned feature keys (no geometry execution)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping

from ..generative_schema import resolve_document_parameters
from .diagnostics import fail
from .model import DesignDocument


def parameter_refs(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value[1:]} if value.startswith("$") else set()
    if isinstance(value, dict):
        return set().union(*(parameter_refs(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(parameter_refs(v) for v in value)) if value else set()
    return set()


def digest(payload) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class CacheVersions:
    solver: str = "b-stage-solver-1"
    kernel: Mapping[str, Any] = field(default_factory=lambda: {"runtime": "unspecified"})
    referenceResolver: str = "not-implemented-A"
    compiler: str = "parametric-C-extrude-1"


class DependencyGraph:
    def __init__(self, doc: DesignDocument):
        self.document = doc
        self.features = {f.id: f for f in doc.features}
        self.sketches = {s.id: s for s in doc.sketches}
        self.references = {r.id: r for r in doc.references}
        self.parents = {f.id: set() for f in doc.features}
        self.children = {f.id: set() for f in doc.features}
        self.parameterToFeatures: dict[str, set[str]] = {}
        self.parameterDependencies: dict[str, set[str]] = {}
        for ref in doc.references:
            if ref.ownerFeatureId not in self.features or ref.sourceFeatureId not in self.features or any(l.featureId not in self.features for l in ref.lineage):
                fail("UNKNOWN_REFERENCE", featureId=ref.ownerFeatureId, referenceId=ref.id, field="references")

        parameter_names = set(doc.parameters) | set(doc.parameterExpressions)
        def expanded(names, seen=None):
            result = set(names)
            for name in list(names):
                if name not in parameter_names:
                    fail("PARAMETER_INVALID", field="parameters")
                if name in doc.parameterExpressions and name not in (seen or set()):
                    result |= expanded(parameter_refs(doc.parameterExpressions[name]), (seen or set()) | {name})
            return result

        # Validate bindings even in an unused, stored sketch.
        for sketch in doc.sketches:
            expanded(parameter_refs(sketch.model_dump(mode="json", exclude={"name", "solver"})))
            if sketch.support.kind == "reference" and sketch.support.referenceId not in self.references:
                fail("UNKNOWN_REFERENCE", referenceId=sketch.support.referenceId, field="sketches.support")

        for feature in doc.features:
            loc = {"featureId": feature.id, "operation": feature.type.replace(".", "_"), "phase": "dependency"}
            for values, name in ((feature.inputFeatureIds, "inputFeatureIds"), (feature.inputSketchIds, "inputSketchIds"), (feature.inputReferenceIds, "inputReferenceIds")):
                if len(values) != len(set(values)):
                    fail("FEATURE_INPUT_INVALID", **loc, field=name)
            parents = set(feature.inputFeatureIds)
            if not parents <= self.features.keys():
                fail("UNKNOWN_INPUT", **loc, field="inputFeatureIds")
            refs = list(feature.inputReferenceIds)
            params = parameter_refs(feature.params)
            for sid in feature.inputSketchIds:
                if sid not in self.sketches:
                    fail("UNKNOWN_SKETCH", **loc, field="inputSketchIds")
                sketch = self.sketches[sid]
                params |= parameter_refs(sketch.model_dump(mode="json", exclude={"name", "solver"}))
                if sketch.support.kind == "reference":
                    refs.append(sketch.support.referenceId)
            for rid in refs:
                if rid not in self.references:
                    fail("UNKNOWN_REFERENCE", **loc, field="inputReferenceIds", referenceId=rid)
                ref = self.references[rid]
                if ref.ownerFeatureId != feature.id:
                    fail("REFERENCE_OWNER", **loc, referenceId=rid, field="inputReferenceIds")
                parents.add(ref.sourceFeatureId)
            if any(self.features[p].suppressed for p in parents) and not feature.suppressed:
                fail("SUPPRESSED_DEPENDENCY", **loc, field="inputs")
            self.parents[feature.id] = parents
            for parent in parents:
                self.children[parent].add(feature.id)
            self.parameterDependencies[feature.id] = expanded(params)
            for name in self.parameterDependencies[feature.id]:
                self.parameterToFeatures.setdefault(name, set()).add(feature.id)
        self.order = self._topological()

    def _topological(self):
        count = {fid: len(parents) for fid, parents in self.parents.items()}
        queue = deque(f.id for f in self.document.features if count[f.id] == 0)
        order = []
        while queue:
            fid = queue.popleft()
            order.append(fid)
            for child in sorted(self.children[fid]):
                count[child] -= 1
                if count[child] == 0:
                    queue.append(child)
        if len(order) != len(self.features):
            blocked = next(fid for fid, n in count.items() if n)
            fail("DEPENDENCY_CYCLE", featureId=blocked, phase="dependency", field="inputs")
        return order

    def propagate(self, seeds: Mapping[str, set[str]]) -> dict[str, list[str]]:
        reasons = {fid: set(values) for fid, values in seeds.items() if fid in self.features}
        queue = deque(reasons)
        while queue:
            fid = queue.popleft()
            for child in sorted(self.children[fid]):
                reason = "upstream:"+fid
                if reason not in reasons.setdefault(child, set()):
                    reasons[child].add(reason)
                    queue.append(child)
        return {fid: sorted(values) for fid, values in reasons.items()}

    def dirty_parameters(self, names: set[str]):
        seeds: dict[str, set[str]] = {}
        for name in names:
            for fid in self.parameterToFeatures.get(name, set()):
                seeds.setdefault(fid, set()).add("parameter:"+name)
        return self.propagate(seeds)

    def cache_keys(self, versions: CacheVersions, registry=None):
        from .registry import DEFAULT_REGISTRY
        registry = registry or DEFAULT_REGISTRY
        parameters = resolve_document_parameters(self.document)
        keys = {}
        for fid in self.order:
            feature = self.features[fid]
            spec = registry.get(feature)
            reference_ids = set(feature.inputReferenceIds)
            for sid in feature.inputSketchIds:
                if self.sketches[sid].support.kind == "reference":
                    reference_ids.add(self.sketches[sid].support.referenceId)
            keys[fid] = digest({
                "type": feature.type, "params": registry.validate(feature, parameters), "suppressed": feature.suppressed,
                # Input order matters for subtraction; do not hash only a sorted parent set.
                "inputs": [keys[p] for p in feature.inputFeatureIds],
                "referenceParents": [keys[p] for p in sorted(self.parents[fid]-set(feature.inputFeatureIds))],
                "sketches": [self.sketches[s].model_dump(mode="json", exclude={"name", "solver"}) for s in feature.inputSketchIds],
                "references": [self.references[r].model_dump(mode="json") for r in sorted(reference_ids)],
                "boundParameters": {p: parameters[p] for p in sorted(self.parameterDependencies[fid])},
                "solverVersion": versions.solver, "kernelVersion": dict(versions.kernel),
                "referenceResolverVersion": versions.referenceResolver, "compilerVersion": versions.compiler,
                "featureCompilerVersion": spec.compilerVersion, "units": self.document.units,
                "coordinates": self.document.coordinateSystem, "tolerance": self.document.tolerance,
            })
        return keys


@dataclass
class IncrementalPlan:
    order: list[str]
    dirty: dict[str, list[str]]
    cacheKeys: dict[str, str]
    reusable: list[str]

    def as_dict(self):
        return {"order": self.order, "dirty": self.dirty, "cacheKeys": self.cacheKeys, "reusable": self.reusable}


def plan_changes(previous: DesignDocument | None, current: DesignDocument, versions: CacheVersions, *, previousVersions=None, registry=None) -> IncrementalPlan:
    graph = DependencyGraph(current)
    keys = graph.cache_keys(versions, registry)
    seeds: dict[str, set[str]] = {}
    if previous is None:
        seeds = {fid: {"initial"} for fid in graph.order}
    else:
        old_graph = DependencyGraph(previous)
        old_keys = old_graph.cache_keys(previousVersions or versions, registry)
        names = set(previous.parameters) | set(current.parameters) | set(previous.parameterExpressions) | set(current.parameterExpressions)
        changed = {name for name in names if previous.parameters.get(name) != current.parameters.get(name) or previous.parameterExpressions.get(name) != current.parameterExpressions.get(name)}
        for fid, reasons in graph.dirty_parameters(changed).items():
            seeds[fid] = set(reasons)
        for fid in graph.order:
            if fid not in old_keys:
                seeds.setdefault(fid, set()).add("added")
            elif keys[fid] != old_keys[fid]:
                seeds.setdefault(fid, set()).add("content-or-version-changed")
    dirty = graph.propagate(seeds)
    return IncrementalPlan(graph.order, dirty, keys, [fid for fid in graph.order if fid not in dirty])
