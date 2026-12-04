"""A-stage lowering boundary. Future sketch features register their own compiler."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from ..generative_schema import GenericDocument, GenericFeature, GenericValidationError, resolve_document_parameters, validate_generic_document
from .dependency import DependencyGraph
from .diagnostics import ParametricError, fail
from .model import DesignDocument, validate_document
from .registry import DEFAULT_REGISTRY, FeatureRegistry


@dataclass
class Compilation:
    document: GenericDocument
    sourceFeatureIds: dict[str, str]
    featureOutputIds: dict[str, str]

    def as_dict(self):
        # Provenance sidecar keeps the strict v2.0 execution wire protocol unchanged.
        nodes = [{**f.model_dump(mode="json"), "executionNodeId": f.id,
                  "sourceFeatureId": self.sourceFeatureIds[f.id]} for f in self.document.features]
        return {"executionDocument": self.document.model_dump(mode="json"), "nodes": nodes,
                "sourceFeatureIds": dict(self.sourceFeatureIds), "featureOutputIds": dict(self.featureOutputIds)}


def compile_document(value: DesignDocument | dict, registry: FeatureRegistry = DEFAULT_REGISTRY) -> Compilation:
    doc = validate_document(value, registry=registry)
    graph = DependencyGraph(doc)
    parameters = resolve_document_parameters(doc)
    nodes, sources, outputs = [], {}, {}
    for fid in graph.order:
        feature = graph.features[fid]
        spec = registry.get(feature)
        loc = {"featureId": fid, "operation": feature.type.replace(".", "_"), "phase": "compile"}
        if feature.inputReferenceIds:
            for rid in feature.inputReferenceIds:
                ref = graph.references[rid]
                if ref.kind not in spec.referenceKinds or len(feature.inputReferenceIds) > spec.referencesMax:
                    fail("REFERENCE_UNSUPPORTED", **loc, field="inputReferenceIds", referenceId=rid)
        if feature.inputSketchIds and spec.sketchesMax == 0:
            fail("SKETCH_UNSUPPORTED", **loc, field="inputSketchIds")
        try:
            params = registry.validate(feature, parameters)
            def new_node(**kwargs):
                return GenericFeature(id="exec_"+uuid4().hex, label=feature.name, **kwargs)
            context = {"parameters": parameters, "sketches": graph.sketches}
            compiled = spec.lower(feature, params, [outputs[p] for p in feature.inputFeatureIds], new_node, context)
            if not compiled or any(not isinstance(n, GenericFeature) for n in compiled):
                fail("COMPILATION_FAILED", **loc)
            for node in compiled:
                if node.id in sources:
                    fail("COMPILATION_FAILED", **loc)
                sources[node.id] = fid
                nodes.append(node)
            outputs[fid] = compiled[-1].id
        except ParametricError:
            raise
        except Exception:
            fail("COMPILATION_FAILED", **loc)
    try:
        execution = validate_generic_document({"schemaVersion": "2.0", "documentId": doc.documentId,
            "name": doc.name, "units": doc.units, "coordinateSystem": doc.coordinateSystem,
            "tolerance": doc.tolerance, "features": [n.model_dump(mode="json") for n in nodes],
            "outputId": outputs[doc.outputFeatureId]})
    except GenericValidationError as exc:
        fail("FEATURE_INPUT_INVALID", featureId=sources.get(exc.featureId), phase="compile", field="features")
    except Exception:
        fail("COMPILATION_FAILED", phase="compile")
    return Compilation(execution, sources, outputs)
