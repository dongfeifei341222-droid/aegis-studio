import copy
import json
import pytest

from backend.parametric import new_id, validate_sketch_workspace
from backend.parametric.diagnostics import ParametricError


def workspace():
    sid, eid = new_id(), new_id()
    return {"schemaVersion":"sketch-1.0","documentId":new_id(),"name":"草图文件","units":"mm","revision":0,
            "parameters":{"width":40},"parameterExpressions":{},"readOnlyParameters":[],"sketches":[
                {"id":sid,"name":"轮廓","units":"mm","support":{"kind":"plane","plane":"XY","offset":0},
                 "entities":[{"id":eid,"kind":"line","geometry":{"start":[0,0],"end":["$width",0]}}],"constraints":[],"solver":{"status":"not_solved","iterations":0}}]}


def test_workspace_validation_and_roundtrip_preserve_ids():
    source=workspace(); result=validate_sketch_workspace(source)
    assert result.documentId==source["documentId"] and result.sketches[0].entities[0].id==source["sketches"][0]["entities"][0]["id"]
    reopened=validate_sketch_workspace(json.loads(result.model_dump_json()))
    assert reopened.model_dump(mode="json")==result.model_dump(mode="json")


def test_workspace_duplicate_or_bad_parameter_rejected():
    source=workspace(); source["sketches"][0]["entities"].append(copy.deepcopy(source["sketches"][0]["entities"][0]))
    with pytest.raises(ParametricError) as error: validate_sketch_workspace(source)
    assert error.value.diagnostic.code=="DUPLICATE_ID"
    source=workspace(); source["parameters"]["width"]="secret"
    with pytest.raises(ParametricError) as error: validate_sketch_workspace(source)
    assert error.value.diagnostic.code=="PARAMETER_INVALID"


def test_workspace_api_solve_returns_each_sketch(client):
    response=client.post("/api/parametric/sketch/workspace/solve",json=workspace())
    assert response.status_code==200
    payload=response.json(); assert payload["workspace"]["revision"]==1
    assert payload["results"][0]["status"]=="under_constrained"

