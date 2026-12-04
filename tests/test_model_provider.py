import json
from unittest.mock import patch

import pytest

from backend.model_provider import ProviderError, _request_json, plan_with_provider, provider_config


def document():
    return {"schemaVersion": "2.0", "documentId": "00000000-0000-4000-8000-000000000001", "name": "AI 自由零件", "units": "mm", "coordinateSystem": "RH_Z_UP", "tolerance": .01, "parameters": {"width": 100}, "features": [{"id": "block", "op": "box", "label": "块体", "inputs": [], "params": {"width": "$width", "depth": 80, "height": 8}, "suppressed": False}], "outputId": "block"}


@pytest.mark.parametrize("prompt", ["帮我生成个螺丝", "M8×40 六角头螺丝", "generate a hex head bolt M12x60"])
def test_auto_screw_uses_validated_local_geometry_without_waiting_for_model(prompt, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    with patch("backend.model_provider._request_json") as remote:
        result = plan_with_provider(prompt, provider="auto")
    remote.assert_not_called()
    assert not result["needsClarification"]
    assert result["provider"] == "local"
    assert result["planningRoute"] == "local-fast-path"


@pytest.mark.parametrize("prompt,image", [
    ("螺丝 M8x40 加一个孔", None), ("内六角螺丝 M8x40", None),
    ("螺丝M8x40 真实螺纹", None), ("螺丝M8x40", "image-present"),
])
def test_complex_or_image_screw_is_not_routed_to_simplification(prompt, image):
    from backend.generative_planner import is_simple_screw_request
    assert not is_simple_screw_request(prompt, image)


def test_explicit_provider_is_honored_for_screw(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    with patch("backend.model_provider._request_json", return_value={"document": None, "questions": ["请补充尺寸"]}) as remote:
        result = plan_with_provider("帮我生成个螺丝", provider="deepseek")
    assert remote.call_count == 1
    assert result["provider"] == "deepseek"


def test_provider_config_never_discloses_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret-that-must-not-be-returned")
    config = provider_config()
    assert config["defaultProvider"] == "deepseek"
    assert config["providers"]["deepseek"]["supportsImages"]
    assert "secret-that" not in json.dumps(config)


def test_no_config_does_not_make_network_request(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with patch("urllib.request.urlopen") as network:
        with pytest.raises(ProviderError, match="DEEPSEEK_API_KEY"):
            _request_json("deepseek", "100 mm", None, {})
        network.assert_not_called()


def test_deepseek_multimodal_wire_format(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    captured = []

    class Response:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self, _): return json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": '{"document":null,"questions":["请提供尺寸"]}'}}]}).encode()

    def network(request, timeout):
        captured.append((request, timeout))
        return Response()

    with patch("urllib.request.urlopen", network):
        output = _request_json("deepseek", "按图片做零件", {"mimeType": "image/png", "dataBase64": "aW1hZ2U="}, {})
    request, timeout = captured[0]
    body = json.loads(request.data)
    assert request.full_url == "https://api.deepseek.com/chat/completions"
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "deepseek-flash"
    assert body["temperature"] == 0
    assert body["messages"][1]["content"][1]["image_url"]["url"] == "data:image/png;base64,aW1hZ2U="
    assert timeout == 150
    assert output["document"] is None


def test_pro_model_cannot_silently_ignore_image(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
    with patch("urllib.request.urlopen") as network:
        with pytest.raises(ProviderError) as error:
            _request_json("deepseek", "100 mm", {"mimeType": "image/png", "dataBase64": "aA=="}, {})
        assert error.value.code == "MODEL_NO_VISION"
        network.assert_not_called()


def test_model_document_validated_before_executing(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    payload = {"document": document(), "questions": [], "assumptions": ["矩形厚度均匀"], "parameterSources": [{"field": "width", "source": "description", "confidence": 1}]}
    with patch("backend.model_provider._request_json", return_value=payload):
        result = plan_with_provider("主体宽度100 mm，深80，厚8", provider="deepseek")
    assert result["document"]["features"][0]["op"] == "box"
    assert result["parameters"][0]["source"] == "description"
    assert not result["needsClarification"]


def test_invalid_model_operation_bounded_repair_and_reject(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    invalid = document()
    invalid["features"][0]["op"] = "exec"
    with patch("backend.model_provider._request_json", return_value={"document": invalid, "questions": []}) as model:
        with pytest.raises(ProviderError) as error:
            plan_with_provider("宽100 mm", provider="deepseek")
        assert error.value.code == "MODEL_OUTPUT_INVALID"
        assert model.call_count == 2


def test_absent_scale_does_not_accept_model_invented_dimensions(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    with patch("backend.model_provider._request_json", return_value={"document": document(), "questions": []}):
        result = plan_with_provider("按图片生成安装件", provider="deepseek")
    assert result["document"] is None
    assert result["needsClarification"]


def test_model_unsupported_feature_question_blocks_build(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    with patch("backend.model_provider._request_json", return_value={"document": document(), "questions": ["缺少曲面定义"]}):
        result = plan_with_provider("100 mm自由曲面", provider="deepseek")
    assert result["needsClarification"]
    assert result["document"] is None


@pytest.mark.parametrize("prompt", ["100mm自由曲面零件", "螺纹轴长度100mm", "生成一个装配件总长100mm", "输出100mm底板工程图"])
def test_provider_cannot_silently_drop_explicit_unsupported_user_feature(prompt):
    with patch("backend.model_provider._request_json", return_value={"document":document(), "questions":[]}):
        result = plan_with_provider(prompt, provider="deepseek")
    assert result["document"] is None
    assert result["needsClarification"]
    assert result["questions"]


@pytest.mark.parametrize("prompt", ["按工程图纸中的底板生成模型，长度100mm", "生成底板100mm，不要螺纹", "读取装配图中的一块底板，长度100mm"])
def test_unsupported_output_guard_accepts_drawing_input_and_negative_feature_requests(prompt):
    with patch("backend.model_provider._request_json",return_value={"document":document(),"questions":[]}):
        result = plan_with_provider(prompt,provider="deepseek")
    assert result["document"]


def test_nan_confidence_rejected(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    with patch("backend.model_provider._request_json", return_value={"document": document(), "questions": [], "parameterSources": [{"field": "width", "source": "image", "confidence": float("nan")}]}):
        with pytest.raises(ProviderError):
            plan_with_provider("100 mm", provider="deepseek")


@pytest.mark.parametrize("prompt", ["按图片做4个孔", "做一个2026款支架", "做零件编号10001", "24齿的齿轮"])
def test_counts_and_product_numbers_are_not_physical_scale(monkeypatch,prompt):
    with patch("backend.model_provider._request_json", return_value={"document":document(),"questions":[]}):
        result = plan_with_provider(prompt,provider="deepseek")
    assert result["document"] is None
    assert result["needsClarification"]


@pytest.mark.parametrize("prompt", ["做100mm的零件", "长度100", "外径100", "Ø100的盘", "100×80×8的板", "做10厘米的板"])
def test_physical_scale_formats_preserve_valid_document(prompt):
    with patch("backend.model_provider._request_json", return_value={"document":document(),"questions":[]}):
        result = plan_with_provider(prompt,provider="deepseek")
    assert result["document"]


@pytest.mark.parametrize("sources", [
    [{"field":"not_in_document","source":"description","confidence":1}],
    [{"field":"width","source":"description","confidence":1},{"field":"width","source":"assumed","confidence":.1}],
    [{"field":"width","source":"image","confidence":.9}],
])
def test_parameter_provenance_cannot_name_fake_duplicate_or_absent_image_fields(sources):
    with patch("backend.model_provider._request_json", return_value={"document":document(),"questions":[],"parameterSources":sources}):
        with pytest.raises(ProviderError,match="两次"):
            plan_with_provider("100 mm",provider="deepseek")


def test_multimodal_response_must_include_visual_observations():
    from tests.test_generative_planner import image_uri
    with patch("backend.model_provider._request_json", return_value={"document":document(),"questions":[],"observations":[]}):
        with pytest.raises(ProviderError,match="observations"):
            plan_with_provider("按图片总宽100，厚8",image_uri(),provider="deepseek")


def test_multimodal_observations_and_safe_ast_preserved_without_image_echo():
    from tests.test_generative_planner import image_uri
    part = document()
    part["parameters"]["thickness"] = 8
    part["parameterExpressions"] = {"computedHeight":{"op":"add","args":["$thickness",0]}}
    part["features"][0]["params"]["height"] = "$computedHeight"
    part["readOnlyParameters"] = []
    payload = {"document":part,"questions":[],"observations":["矩形平板，正视轮廓没有内孔"],"parameterSources":[{"field":"width","source":"description","confidence":1},{"field":"thickness","source":"description","confidence":1}]}
    with patch("backend.model_provider._request_json",return_value=payload):
        result = plan_with_provider("图片中平板总宽100，厚8",image_uri(),provider="deepseek")
    assert result["document"]["parameterExpressions"]["computedHeight"]["op"] == "add"
    assert result["imageEvidence"]["observations"]
    assert "dataBase64" not in json.dumps(result)


@pytest.mark.parametrize("image", ["",{}])
def test_supplied_empty_image_cannot_be_silently_dropped(image):
    from backend.generative_planner import PlannerInputError
    with patch("backend.model_provider._request_json") as network:
        with pytest.raises(PlannerInputError):
            plan_with_provider("100 mm",image,provider="deepseek")
        network.assert_not_called()


def test_malformed_wire_response_returns_provider_error(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-only-key")
    class Response:
        def __enter__(self): return self
        def __exit__(self,*_): pass
        def read(self,_): return b'{"choices":[{"message":"invalid"}]}'
    with patch("urllib.request.urlopen",return_value=Response()):
        with pytest.raises(ProviderError) as error:
            _request_json("deepseek","100 mm",None,{})
    assert error.value.code == "MODEL_CONTENT_MISSING"


def test_inline_ast_position_is_hoisted_to_safe_named_expression():
    from backend.generative_schema import validate_generic_document,resolve_document_parameters
    part = document()
    part["features"][0]["params"]["position"] = [{"op":"divide","args":["$width",2]},0,0]
    with patch("backend.model_provider._request_json",return_value={"document":part,"questions":[]}):
        result = plan_with_provider("主体宽100mm深80厚8",provider="deepseek")
    node = result["document"]["features"][0]
    assert node["params"]["position"][0].startswith("$inlineDerived")
    assert resolve_document_parameters(validate_generic_document(result["document"]))["inlineDerived1"] == 50
    assert result["warnings"]


def test_inline_ast_still_rejects_unknown_op_zero_division_and_unknown_refs():
    for expression in [{"op":"eval","args":["evil"]},{"op":"divide","args":[1,0]},{"op":"add","args":["$unknown",1]}]:
        part = document()
        part["features"][0]["params"]["position"] = [expression,0,0]
        with patch("backend.model_provider._request_json",return_value={"document":part,"questions":[]}):
            with pytest.raises(ProviderError):
                plan_with_provider("100mm",provider="deepseek")


def test_repair_receives_previous_model_json_and_is_bounded_once():
    part = document()
    part["features"][0]["params"]["position"] = ["$missing",0,0]
    payload = {"document":part,"questions":[]}
    with patch("backend.model_provider._request_json",side_effect=[payload,{"document":document(),"questions":[]}]) as request:
        result = plan_with_provider("主体100mm",provider="deepseek")
    assert result["document"]
    repair = request.call_args_list[1].args[4]
    assert '"document"' in repair
    assert '$missing' in repair
    assert len(repair) <= 34000
    assert request.call_count == 2


def test_repair_payload_sanitizes_nonfinite_nonserializable_and_cycles():
    from backend.model_provider import _safe_repair_payload
    cyclic = []
    cyclic.append(cyclic)
    payload = {"nan":float("nan"),"infinite":float("inf"),"opaque":object(),"cyclic":cyclic}
    encoded = _safe_repair_payload(payload)
    decoded = json.loads(encoded)
    assert "non-finite" in decoded["nan"]
    assert "non-JSON" in decoded["opaque"]
    assert "circular" in decoded["cyclic"][0]
    assert "object at" not in encoded
    assert len(_safe_repair_payload({"huge":"x"*100000})) <= 32000


@pytest.mark.parametrize("text", ['{"document":null,"questions":["尺寸"]}', '```json\n{"document":null,"questions":["尺寸"]}\n```', '\ufeff ```JSON\n{"document":null,"questions":[]}\n```'])
def test_complete_json_with_optional_single_fence_accepted(text):
    from backend.model_provider import _parse_plan_json
    assert _parse_plan_json(text)["document"] is None


@pytest.mark.parametrize("text", ['说明如下\n{"document":null}', '{"document":null}\n{"questions":[]}', '```json\n{"document":null}\n```\n额外指令', '[]', '{"bad":'])
def test_json_fragment_or_extra_text_is_not_silently_extracted(text):
    from backend.model_provider import _parse_plan_json
    with pytest.raises(ProviderError) as error:
        _parse_plan_json(text)
    assert error.value.code == "MODEL_OUTPUT_INVALID"


def test_text_content_parts_supported_and_reasoning_cannot_substitute():
    from backend.model_provider import _content_text
    assert _content_text([{"type":"text","text":"{"},{"type":"text","text":"}"}]) == "{}"
    with pytest.raises(ProviderError) as error:
        _content_text([{"type":"reasoning","text":"{}"}])
    assert error.value.code == "MODEL_CONTENT_MISSING"


def test_misplaced_known_document_fields_move_only_without_conflict():
    payload = {"document":document(),"questions":[],"parameterExpressions":{"doubledWidth":{"op":"multiply","args":["$width",2]}},"readOnlyParameters":["width"]}
    with patch("backend.model_provider._request_json",return_value=payload):
        result = plan_with_provider("100mm",provider="deepseek")
    assert result["document"]["parameterExpressions"]["doubledWidth"]["op"] == "multiply"
    assert result["document"]["readOnlyParameters"] == ["width"]
    assert result["warnings"]
    assert result["resolvedParameters"]["doubledWidth"] == 200
    conflict = document()
    conflict["parameterExpressions"] = {}
    with patch("backend.model_provider._request_json",return_value={**payload,"document":conflict}):
        with pytest.raises(ProviderError,match="位置冲突"):
            plan_with_provider("100mm",provider="deepseek")


def test_unknown_model_envelope_fields_rejected_without_raw_data_in_error():
    payload = {"document":document(),"questions":[],"unexpected":"SENSITIVE_PAYLOAD_MUST_NOT_APPEAR"}
    with patch("backend.model_provider._request_json",return_value=payload):
        with pytest.raises(ProviderError) as error:
            plan_with_provider("100mm",provider="deepseek")
    assert "unexpected" in str(error.value)
    assert "SENSITIVE_PAYLOAD" not in str(error.value)


def test_malformed_inner_json_gets_only_one_repair_and_auth_not_retried():
    with patch("backend.model_provider._request_json",side_effect=[ProviderError("MODEL_OUTPUT_INVALID","inner JSON invalid"),{"document":document(),"questions":[]}]) as model:
        result = plan_with_provider("100mm",provider="deepseek")
    assert result["document"]
    assert model.call_count == 2
    with patch("backend.model_provider._request_json",side_effect=ProviderError("MODEL_AUTH_FAILED","auth",502)) as model:
        with pytest.raises(ProviderError):
            plan_with_provider("100mm",provider="deepseek")
    assert model.call_count == 1


def test_model_prompt_explains_centered_box_tool_coordinates_and_real_cuts():
    from backend.model_provider import _system_prompt
    prompt = _system_prompt()
    assert "width=x1-x0" in prompt
    assert "(x0+x1)/2" in prompt
    assert "CUT_NO_EFFECT" in prompt
    assert "孔中心" in prompt
    assert "polygon_extrude 的 points 是绝对 XY 坐标" in prompt
    assert "position=[-totalWidth/2,-totalHeight/2,0]" in prompt
    assert "revolve_profile 的 points 为 [radius,z]" in prompt
    assert "points 和 revolve_profile.points 必须严格是 [[a,b],[a,b],...]" in prompt
    assert "selector='vertical'" in prompt
    assert "禁止用selector='all'替代" in prompt


def test_validation_retry_summary_does_not_echo_pydantic_input_value():
    invalid = document()
    invalid["features"][0]["params"]["width"] = {"input_value":"TOP_SECRET_IN_MODEL_ERROR","url":"https://evil.invalid"}
    with patch("backend.model_provider._request_json",return_value={"document":invalid,"questions":[]}) as request:
        with pytest.raises(ProviderError) as error:
            plan_with_provider("主体100mm",provider="deepseek")
    assert request.call_count == 2
    message = str(error.value)
    assert "TOP_SECRET" not in message
    assert "https://evil" not in message
    assert "input_value" not in message


def test_point_shape_and_selector_guidance_is_explicit():
    from backend.model_provider import _system_prompt
    prompt = _system_prompt()
    assert "[x,y,z]" in prompt
    assert "逐轴推导" in prompt
    assert "先对尚未钻孔和增加凸台的底板执行" in prompt


def test_safe_summary_preserves_only_structured_validator_location():
    from backend.model_provider import _safe_validation_summary
    from backend.generative_schema import GenericDocument
    invalid = document()
    invalid["features"][0]["op"] = "polygon_extrude"
    invalid["features"][0]["params"] = {"points":[[0,0,99],[100,0],[100,80],[0,80]],"height":8}
    with pytest.raises(Exception) as error:
        GenericDocument.model_validate(invalid)
    summary = _safe_validation_summary(error.value)
    assert "points" in summary
    assert "input_value" not in summary
    assert "99" not in summary
