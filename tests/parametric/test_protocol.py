import copy
import json
from pathlib import Path
from uuid import UUID

import pytest

from backend.parametric import migrate_v2, export_v2, compile_document, validate_document
from backend.parametric.model import DesignDocument, Sketch, ParametricFeature, new_id, document_hash
from backend.parametric.diagnostics import ParametricError, diagnostic, ERRORS
from scripts.write_parametric_schema import schema


def rejected(raw, code):
    with pytest.raises(ParametricError) as exc:
        validate_document(raw)
    assert exc.value.diagnostic.code == code
    return exc.value.as_dict()


def test_protocol_file_matches_code():
    saved = json.loads((Path(__file__).parents[2]/"schemas"/"aegis-parametric-v2.1.schema.json").read_text(encoding="utf-8"))
    assert saved == schema()
    assert saved["additionalProperties"] is False
    assert all(d["additionalProperties"] is False for d in saved["$defs"].values())


def test_persisted_ids_survive_reorder_rename_and_parameter_edit(branch_document):
    doc = validate_document(branch_document)
    original = {f.legacyNodeId: f.id for f in doc.features}
    doc.features.reverse()
    doc.features[0].name = "重命名"
    doc.parameters["width"] = 60.0
    restored = validate_document(json.loads(doc.model_dump_json()))
    assert {f.legacyNodeId:f.id for f in restored.features} == original
    assert restored.documentId == doc.documentId
    assert all(UUID(f.id).version == 4 for f in restored.features)
    assert all(n.id not in original.values() for n in compile_document(restored).document.features)


def test_migration_lossless_original_node_ids_and_bindings():
    old = {"schemaVersion":"2.0", "documentId":new_id(), "name":"roundtrip", "units":"mm",
           "parameters":{"w":30}, "parameterExpressions":{"h":{"op":"divide", "args":["$w",3]}},
           "features":[{"id":"custom_base", "op":"box", "label":"base", "params":{"width":"$w", "depth":20,"height":"$h"}},
                       {"id":"dormant", "op":"cylinder", "label":"future", "params":{"diameter":5,"height":2}, "suppressed":True}],
           "outputId":"custom_base"}
    from backend.generative_schema import validate_generic_document
    before = validate_generic_document(old)
    migrated = migrate_v2(before)
    assert export_v2(migrated).model_dump(mode="json") == before.model_dump(mode="json")
    assert validate_document(migrated.model_dump(mode="json")).model_dump(mode="json") == migrated.model_dump(mode="json")


@pytest.mark.parametrize("location", ["root", "feature", "params", "sketch", "entity", "constraint", "reference", "history"])
def test_unknown_fields_rejected(plate_document, location):
    raw = copy.deepcopy(plate_document)
    fid = raw["features"][0]["id"]
    if location == "root":
        raw["apiKey"] = "sensitive"
    elif location == "feature":
        raw["features"][0]["password"] = "sensitive"
    elif location == "params":
        raw["features"][0]["params"]["prompt"] = "sensitive"
    elif location in {"sketch", "entity", "constraint"}:
        eid = new_id()
        sketch = {"id":new_id(),"units":"mm","entities":[{"id":eid,"kind":"line","geometry":{"start":[0,0],"end":[1,0]}}],
                  "constraints":[{"id":new_id(),"kind":"horizontal","entities":[eid]}]}
        raw["sketches"] = [sketch]
        target = sketch if location == "sketch" else sketch["entities" if location=="entity" else "constraints"][0]
        target["prompt"] = "sensitive"
    elif location == "reference":
        raw["references"]=[{"id":new_id(),"ownerFeatureId":fid,"sourceFeatureId":fid,"kind":"edge","prompt":"sensitive"}]
    else:
        raw["history"]=[{"id":new_id(),"event":"commit","baseRevision":0,"revision":1,"beforeHash":"0"*64,"afterHash":"1"*64,"prompt":"sensitive"}]
    error = rejected(raw, "FEATURE_INPUT_INVALID" if location=="params" else "DOCUMENT_INVALID")
    assert "sensitive" not in json.dumps(error)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), True, "30"])
def test_invalid_source_parameters_rejected(plate_document, value):
    plate_document["parameters"]["width"] = value
    rejected(plate_document, "PARAMETER_INVALID")


@pytest.mark.parametrize("collection", ["features", "sketches", "references"])
def test_duplicate_global_ids(plate_document, collection):
    fid = plate_document["features"][0]["id"]
    if collection=="features":
        plate_document[collection].append(copy.deepcopy(plate_document[collection][0]))
    elif collection=="sketches":
        plate_document[collection]=[{"id":fid,"units":"mm"}]
    else:
        plate_document[collection]=[{"id":fid,"ownerFeatureId":fid,"sourceFeatureId":fid,"kind":"edge"}]
    rejected(plate_document, "DUPLICATE_ID")


def test_missing_id_does_not_mint_identity_on_validation(plate_document):
    plate_document["features"][0].pop("id")
    rejected(plate_document, "DOCUMENT_INVALID")


def test_mutable_model_revalidated(plate_document):
    doc = validate_document(plate_document)
    doc.features[0].params["width"] = -1
    with pytest.raises(ParametricError) as exc:
        compile_document(doc)
    assert exc.value.diagnostic.featureId == doc.features[0].id
    assert exc.value.diagnostic.field == "params.width"


@pytest.mark.parametrize("change,code", [("feature","UNKNOWN_FEATURE"), ("input","UNKNOWN_INPUT"), ("reference","UNKNOWN_REFERENCE"), ("output","OUTPUT_INVALID")])
def test_unknown_objects(plate_document, change, code):
    f = plate_document["features"][-1]
    if change=="feature": f["type"]="unregistered"
    if change=="input": f["inputFeatureIds"][0]=new_id()
    if change=="reference": f["inputReferenceIds"]=[new_id()]
    if change=="output": plate_document["outputFeatureId"]=new_id()
    rejected(plate_document,code)


def test_reference_contract_stores_evidence_but_does_not_claim_resolution(plate_document):
    source = plate_document["features"][0]["id"]
    owner = plate_document["features"][-1]["id"]
    rid=new_id()
    plate_document["references"]=[{"id":rid,"ownerFeatureId":owner,"sourceFeatureId":source,"kind":"edge",
        "persistentKey":"edge:example","geometrySignature":{"curve":"line","lengthMm":40,"direction":[1,0,0],"midpointMm":[0,0,4]},
        "lineage":[{"featureId":source,"kind":"generated"}],"resolution":{"status":"resolved","confidence":1}}]
    plate_document["features"][-1]["inputReferenceIds"]=[rid]
    doc=validate_document(plate_document)
    with pytest.raises(ParametricError) as exc:
        compile_document(doc)
    assert exc.value.diagnostic.code=="REFERENCE_UNSUPPORTED"
    assert exc.value.diagnostic.featureId==owner and exc.value.diagnostic.referenceId==rid
    with pytest.raises(ParametricError) as exc:
        export_v2(doc)
    assert exc.value.diagnostic.code=="MIGRATION_UNSUPPORTED"


def test_unbound_sketch_roundtrip_does_not_trust_saved_solver(plate_document):
    eid=new_id()
    plate_document["sketches"]=[{"id":new_id(),"units":"mm","entities":[{"id":eid,"kind":"circle","geometry":{"center":[0,0],"radius":"$width"}}],
       "constraints":[{"id":new_id(),"kind":"radius","entities":[eid],"value":"$width"}],"solver":{"status":"solved","iterations":2,"residual":0}}]
    doc=validate_document(plate_document)
    assert validate_document(json.loads(doc.model_dump_json())).sketches[0].entities[0].id==eid
    doc.features[0].inputSketchIds=[doc.sketches[0].id]
    with pytest.raises(ParametricError) as exc:
        compile_document(doc)
    assert exc.value.diagnostic.code=="SKETCH_UNSUPPORTED"


def test_all_diagnostics_have_fixed_complete_contract():
    for code in ERRORS:
        data=diagnostic(code).model_dump(mode="json")
        assert {"code","featureId","operation","phase","field","referenceId","message","suggestion","recoverable"} <= data.keys()
        assert data["message"] and data["suggestion"] and data["recoverable"] is True


@pytest.mark.parametrize("secret", ["sk-12345-SECRET", "data:image/png;base64,private", "API_KEY=confidential", "full model response"])
def test_untrusted_validation_text_is_not_echoed(plate_document, secret):
    plate_document[secret] = secret
    error=rejected(plate_document,"DOCUMENT_INVALID")
    assert secret not in json.dumps(error)
