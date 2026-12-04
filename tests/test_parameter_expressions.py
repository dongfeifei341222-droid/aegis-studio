"""Derived geometry dimensions stay linked to source edits without code eval."""
import copy
import math
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from backend.generative_engine import build_generated, clear_generated_cache
from backend.generative_schema import GenericDocument, operation_contract, resolve_document_parameters, validate_generic_document


def expression(op,*args): return {"op":op,"args":list(args)}


def linked_document():
    return {"schemaVersion":"2.0","name":"linked mounting plate","parameters":{"width":100,"depth":60,"height":8,"edge":10,"holeDiameter":6},
            "parameterExpressions":{"holeCutHeight":expression("add","$height",2),
                "holeX":expression("subtract",expression("divide","$width",2),"$edge"),
                "holeY":expression("subtract",expression("divide","$depth",2),"$edge"),
                "negativeX":expression("negate","$holeX"),"negativeY":expression("multiply",-1,"$holeY")},
            "features":[{"id":"plate","op":"box","params":{"width":"$width","depth":"$depth","height":"$height"}},
                        {"id":"hole","op":"cylinder","params":{"diameter":"$holeDiameter","height":"$holeCutHeight","position":["$holeX","$holeY",-1]}},
                        {"id":"finished","op":"cut","inputs":["plate","hole"],"params":{}}],"outputId":"finished"}


def test_source_edit_updates_hole_height_position_and_cache():
    clear_generated_cache(); raw=linked_document()
    first=build_generated(raw); assert first["status"]=="ok"
    assert first["stats"]["volumeMm3"]==pytest.approx(100*60*8-math.pi*9*8)
    assert first["resolvedParameters"]["holeCutHeight"]==10
    assert first["resolvedParameters"]["holeX"]==40
    changed=copy.deepcopy(raw); changed["parameters"].update(width=140,height=24)
    second=build_generated(changed)
    assert second["status"]=="ok"
    assert second["stats"]["volumeMm3"]==pytest.approx(140*60*24-math.pi*9*24)
    assert second["resolvedParameters"]["holeCutHeight"]==26
    assert second["resolvedParameters"]["holeX"]==60
    assert second["stats"]["cacheHits"]==0
    assert set(second["document"]["parameters"])==set(raw["parameters"])
    assert "holeCutHeight" not in second["document"]["parameters"]
    assert second["document"]["parameterExpressions"]==raw["parameterExpressions"]
    assert raw["parameters"]["width"]==100
    third=build_generated(changed); assert third["stats"]["cacheHits"]==3


def test_dependency_dag_order_independent_nested_ast_all_operators():
    raw=linked_document(); raw["parameterExpressions"]={
        "last":expression("max","$low","$product",-4),
        "low":expression("min",expression("subtract",10,3),"$product"),
        "product":expression("multiply",expression("divide","$width",20),expression("negate",-3)),
        "holeCutHeight":expression("add","$height",2),"holeX":expression("add",0),"holeY":0,
    }
    validated=validate_generic_document(raw)
    result=validated.resolved_parameters()
    assert result["product"]==15 and result["last"]==15 and result["low"]==7
    assert result["holeX"]==0 and result["holeY"]==0


def test_revalidate_mutated_model_recomputes_expressions():
    model=validate_generic_document(linked_document()); model.parameters["height"]=30
    assert model.resolved_parameters()["holeCutHeight"]==32
    result=build_generated(model); assert result["status"]=="ok"
    assert result["stats"]["volumeMm3"]==pytest.approx(100*60*30-math.pi*9*30)


@pytest.mark.parametrize("bad",[
    {"op":"eval","args":[1]}, {"op":"add","args":[1],"code":"x"},
    {"op":"divide","args":[1,0]}, {"op":"divide","args":[1]},
    {"op":"negate","args":[1,2]}, {"op":"add","args":[]},
    {"op":"multiply","args":[1]*9}, {"op":"max","args":"$width"},
    {"op":"add","args":[True,1]}, {"op":"add","args":[float("nan"),1]},
    {"op":"add","args":[10**1000,1]},
    {"op":"multiply","args":[1e308,1e308]}, "$missing", "1+2",
    "__import__('os').system('echo bad')", {"op":["add"],"args":[1,2]},
])
def test_ast_rejects_invalid_without_kernel(bad):
    raw=linked_document(); raw["parameterExpressions"]["bad"]=bad
    with patch("backend.generative_engine._operation",side_effect=AssertionError("kernel called")) as kernel:
        with pytest.raises((ValueError,ValidationError)): build_generated(raw)
        kernel.assert_not_called()


def test_expression_cycle_and_missing_references():
    raw=linked_document(); raw["parameterExpressions"].update(a=expression("add","$b",1),b=expression("add","$a",1))
    with pytest.raises((ValueError,ValidationError),match="循环"): validate_generic_document(raw)
    raw=linked_document(); raw["parameterExpressions"]["missing"]=expression("add","$unknown",1)
    with pytest.raises((ValueError,ValidationError),match="未知"): validate_generic_document(raw)


def test_derived_cannot_collision_with_source():
    raw=linked_document(); raw["parameterExpressions"]["width"]=expression("add",50,50)
    with pytest.raises((ValueError,ValidationError),match="同名"): validate_generic_document(raw)


def test_ast_depth_and_total_nodes_bounded_before_evaluation():
    raw=linked_document(); nested=1
    for _ in range(9): nested=expression("negate",nested)
    raw["parameterExpressions"]["deep"]=nested
    with pytest.raises((ValueError,ValidationError),match="深度"): validate_generic_document(raw)
    raw=linked_document(); raw["parameterExpressions"]={f"n{i}":expression("add",*[1]*8) for i in range(30)}
    with pytest.raises((ValueError,ValidationError),match="256"): validate_generic_document(raw)


def test_source_readonly_metadata_persists_and_is_advisory():
    raw=linked_document(); raw["readOnlyParameters"]=["width","depth"]
    model=validate_generic_document(raw)
    assert model.readOnlyParameters==["width","depth"]
    raw["parameters"]["width"]=120
    assert validate_generic_document(raw).parameters["width"]==120
    raw["readOnlyParameters"]=["width","width"]
    with pytest.raises((ValueError,ValidationError)): validate_generic_document(raw)
    raw["readOnlyParameters"]=["holeCutHeight"]
    with pytest.raises((ValueError,ValidationError)): validate_generic_document(raw)


def test_contract_describes_ast_without_expression_text_execution():
    contract=operation_contract()["parameterExpressions"]
    assert set(contract["operations"])=={"add","subtract","multiply","divide","min","max","negate"}
    assert contract["maxDepth"]==8 and contract["maxNodes"]==256
