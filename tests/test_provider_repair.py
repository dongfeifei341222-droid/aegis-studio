from __future__ import annotations

from unittest.mock import patch
import copy
import pytest

from backend.model_provider import ProviderError, repair_with_provider
from tests.test_model_provider import document


def test_repair_requires_configured_remote_and_validates_old_document(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY",raising=False)
    with pytest.raises(ProviderError) as error:
        repair_with_provider("修复底板",provider="local",document=document(),diagnostics=[])
    assert error.value.code == "MODEL_UNAVAILABLE"
    with patch("backend.model_provider.provider_config",return_value={"providers":{"deepseek":{"available":True}}}):
        with pytest.raises(ProviderError) as error:
            repair_with_provider("修复",provider="deepseek",document={"bad":1},diagnostics=[])
    assert error.value.code == "REPAIR_INPUT_INVALID"


def test_repair_sends_bounded_diagnostics_and_canonical_graph(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    replacement=document()
    diagnostics=[{"code":"CUT_NO_EFFECT","featureId":"ledge","operation":"cut","message":"工具不相交","suggestion":"将凹角刀具移入底板"}]
    with patch("backend.model_provider.plan_with_provider",return_value={"document":replacement,"needsClarification":False,"warnings":[]}) as planner:
        result=repair_with_provider("生成底板100mm",provider="deepseek",document=document(),diagnostics=diagnostics)
    assert result["document"] == replacement
    called=planner.call_args.args
    assert called[3] == "deepseek"
    assert called[0] == "生成底板100mm"
    context=planner.call_args.kwargs["_context"]
    assert "CUT_NO_EFFECT" in context and '"ledge"' in context
    assert len(context) < 48000


def test_repair_rejects_unbounded_or_injected_diagnostics(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    base=document()
    for diagnostics in [[{"code":"x","message":"x"}]*17,[{"code":"x","evil":"path"}],[{"code":"x","message":"\x00secret"}],[{"code":"x","message":"a"*1001}]]:
        with pytest.raises(ProviderError) as error:
            repair_with_provider("修复",provider="deepseek",document=base,diagnostics=diagnostics)
        assert error.value.code == "REPAIR_INPUT_INVALID"


def test_repair_image_passes_sanitized_data_only(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    from tests.test_generative_planner import image_uri
    with patch("backend.model_provider.plan_with_provider",return_value={"document":document(),"needsClarification":False,"warnings":[]}) as planner:
        repair_with_provider("按图修复总宽100mm",image=image_uri(),provider="deepseek",document=document(),diagnostics=[])
    assert planner.call_args.args[1]["mimeType"] == "image/png"
    assert "dataBase64" in planner.call_args.args[1]


def _hole_and_chamfer_document():
    value=document()
    value["features"] += [
        {"id":"holeTool","op":"cylinder","label":"通孔工具","inputs":[],
         "params":{"diameter":12,"height":10,"position":[0,0,-1]},"suppressed":False},
        {"id":"cutHole","op":"cut","label":"直径12mm通孔","inputs":["block","holeTool"],"params":{},"suppressed":False},
        {"id":"edgeTreatment","op":"chamfer","label":"外棱倒角","inputs":["cutHole"],
         "params":{"distance":1,"selector":"vertical"},"suppressed":False},
    ]
    value["outputId"]="edgeTreatment"
    return value


@pytest.mark.parametrize("removed_op",["cut","chamfer"])
def test_repair_rejects_valid_replacement_that_deletes_hole_or_chamfer(monkeypatch,removed_op):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    old=_hole_and_chamfer_document()
    replacement=copy.deepcopy(old)
    if removed_op=="cut":
        replacement["features"]=[feature for feature in replacement["features"] if feature["id"] not in {"holeTool","cutHole"}]
        replacement["features"][-1]["inputs"]=["block"]
    else:
        replacement["features"].pop()
        replacement["outputId"]="cutHole"
    from backend.generative_schema import validate_generic_document
    validate_generic_document(replacement)  # Pure graph validity would accept it.
    with patch("backend.model_provider._request_json",return_value={"document":replacement}):
        with pytest.raises(ProviderError) as error:
            repair_with_provider("生成100mm底板，带12mm通孔和1mm外棱倒角",provider="deepseek",document=old,diagnostics=[])
    assert error.value.code=="REPAIR_FEATURE_LOSS"
    assert error.value.status==422
    assert removed_op+": 1→0" in str(error.value)
    assert "不能自动确认" in str(error.value)


def test_repair_cannot_hide_removed_chamfer_as_suppressed_node(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    old=_hole_and_chamfer_document()
    replacement=copy.deepcopy(old)
    replacement["features"][-1]["suppressed"]=True
    replacement["outputId"]="cutHole"
    with patch("backend.model_provider._request_json",return_value={"document":replacement}):
        with pytest.raises(ProviderError) as error:
            repair_with_provider("底板100mm，带12mm通孔和1mm倒角",provider="deepseek",document=old,diagnostics=[])
    assert error.value.code=="REPAIR_FEATURE_LOSS"


def test_repair_accepts_renamed_corrected_graph_with_protected_operation_counts(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    old=_hole_and_chamfer_document()
    replacement=copy.deepcopy(old)
    rename={feature["id"]:"corrected"+str(index) for index,feature in enumerate(replacement["features"])}
    replacement["outputId"]=rename[replacement["outputId"]]
    for feature in replacement["features"]:
        feature["id"]=rename[feature["id"]]
        feature["label"]="不同模型名称"
        feature["inputs"]=[rename[parent] for parent in feature["inputs"]]
    replacement["features"][1]["params"]["position"]=[10,10,-1]
    with patch("backend.model_provider._request_json",return_value={"document":replacement}):
        result=repair_with_provider("底板100mm，带12mm通孔和1mm倒角",provider="deepseek",document=old,diagnostics=[])
    assert result["document"]["outputId"]=="corrected3"
    assert result["needsClarification"] is False
