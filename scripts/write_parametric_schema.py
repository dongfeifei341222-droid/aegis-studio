"""Reproducible A-stage protocol artifact. Does not import provider settings."""
import json
from pathlib import Path

from backend.parametric.model import DesignDocument, SketchWorkspace


def schema(model=DesignDocument, name="aegis-parametric-v2.1.schema.json"):
    result = model.model_json_schema()
    result["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    result["$id"] = "https://aegis.local/schemas/" + name
    result["description"] = "A-stage structural schema. Registered feature parameters, graph, duplicate IDs, finite numbers and expression ASTs also require validate_document before OCCT."
    # Default factories are for object creation, not repeated JSON loading.
    result.setdefault("required", []).append("documentId")
    for definition in result["$defs"].values():
        if "id" in definition.get("properties", {}):
            definition.setdefault("required", []).append("id")
    return result


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1]/"schemas"/"aegis-parametric-v2.1.schema.json"
    path.write_text(json.dumps(schema(), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(path)
    workspace_path = path.parent/"aegis-sketch-v1.schema.json"
    workspace_path.write_text(json.dumps(schema(SketchWorkspace, workspace_path.name), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(workspace_path)
