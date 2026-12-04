"""Explicit, lossless v2.0 bridge with a persisted legacy ID mapping."""
from __future__ import annotations

from ..generative_schema import GenericDocument, validate_generic_document
from .diagnostics import fail
from .model import DesignDocument, new_id, validate_document


def migrate_v2(value: GenericDocument | dict) -> DesignDocument:
    try:
        old = validate_generic_document(value)
    except Exception:
        fail("DOCUMENT_INVALID", phase="migrate")
    mapping = {feature.id: new_id() for feature in old.features}
    raw = old.model_dump(mode="json")
    raw.update(schemaVersion="2.1", outputFeatureId=mapping[old.outputId], features=[
        {"id": mapping[f.id], "legacyNodeId": f.id, "type": "legacy."+f.op, "name": f.label or f.id,
         "params": f.params, "inputFeatureIds": [mapping[p] for p in f.inputs], "suppressed": f.suppressed}
        for f in old.features])
    raw.pop("outputId")
    return validate_document(raw)


def export_v2(value: DesignDocument | dict) -> GenericDocument:
    doc = validate_document(value)
    if doc.sketches or doc.references or any(not f.type.startswith("legacy.") or f.inputReferenceIds or f.inputSketchIds for f in doc.features):
        fail("MIGRATION_UNSUPPORTED", phase="migrate")
    mapping = {f.id: f.legacyNodeId or "feature_"+f.id.replace("-", "") for f in doc.features}
    if len(set(mapping.values())) != len(mapping):
        fail("MIGRATION_UNSUPPORTED", phase="migrate")
    try:
        return validate_generic_document({"schemaVersion": "2.0", "documentId": doc.documentId,
            "name": doc.name, "units": doc.units, "coordinateSystem": doc.coordinateSystem,
            "tolerance": doc.tolerance, "parameters": doc.parameters, "parameterExpressions": doc.parameterExpressions,
            "readOnlyParameters": doc.readOnlyParameters, "features": [
                {"id": mapping[f.id], "op": f.type[7:], "label": f.name, "inputs": [mapping[p] for p in f.inputFeatureIds],
                 "params": f.params, "suppressed": f.suppressed} for f in doc.features], "outputId": mapping[doc.outputFeatureId]})
    except Exception:
        fail("MIGRATION_UNSUPPORTED", phase="migrate")
