import json
import urllib.error
from unittest.mock import patch

import pytest

from backend.model_provider import ProviderError, _request_json, plan_with_provider
from backend.telemetry import start_measurement, finish_measurement, record_call


class Wire:
    def __init__(self, body): self.body = body
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, _limit): return json.dumps(self.body).encode()


def configured():
    return patch("backend.model_provider.provider_config", return_value={"providers":{"deepseek":{"available":True,"supportsImages":True,"model":"deepseek-flash"}}})


def test_metrics_only_copy_bounded_token_fields():
    token, started = start_measurement()
    record_call("deepseek", started, {"prompt_tokens":100,"completion_tokens":50,"total_tokens":150,"prompt_cache_hit_tokens":80,"apiKey":"secret","image":"base64","input_tokens":True})
    result = finish_measurement(token, started)
    assert result["usageReported"] and result["callCount"] == 1
    assert result["calls"][0]["inputTokens"] == 100
    assert "secret" not in json.dumps(result) and "base64" not in json.dumps(result)


@pytest.mark.parametrize("status,code", [(401,"MODEL_AUTH_FAILED"),(402,"MODEL_QUOTA_EXCEEDED"),(404,"MODEL_NOT_FOUND"),(429,"MODEL_RATE_LIMIT"),(503,"MODEL_UPSTREAM_ERROR")])
def test_upstream_errors_are_distinct_and_body_is_not_echoed(status, code):
    failure = urllib.error.HTTPError("https://example.invalid", status, "SECRET_UPSTREAM_BODY", {}, None)
    with configured(), patch("backend.model_provider._credentials",return_value={"apiKey":"test-only-secret"}), patch("urllib.request.urlopen",side_effect=failure):
        with pytest.raises(ProviderError) as error: _request_json("deepseek","20mm",None,{})
    assert error.value.code == code
    assert "SECRET" not in str(error.value)


@pytest.mark.parametrize("failure,code", [(TimeoutError(),"MODEL_TIMEOUT"),(urllib.error.URLError("network-secret"),"MODEL_NETWORK_FAILED")])
def test_timeout_and_connection_failure_are_distinct(failure,code):
    with configured(), patch("backend.model_provider._credentials",return_value={"apiKey":"test-only-secret"}), patch("urllib.request.urlopen",side_effect=failure):
        with pytest.raises(ProviderError) as error: _request_json("deepseek","20mm",None,{})
    assert error.value.code == code and "network-secret" not in str(error.value)


def test_real_wire_usage_attached_to_plan_not_document():
    payload={"document":{"schemaVersion":"2.0","documentId":"00000000-0000-4000-8000-000000000001","parameters":{"width":20},"features":[{"id":"base","op":"box","params":{"width":"$width","depth":15,"height":10}}],"outputId":"base"},"questions":[]}
    wire={"choices":[{"message":{"content":json.dumps(payload)}}],"usage":{"prompt_tokens":100,"completion_tokens":30,"total_tokens":130}}
    with configured(), patch("backend.model_provider._credentials",return_value={"apiKey":"test-only-secret"}), patch("urllib.request.urlopen",return_value=Wire(wire)):
        result=plan_with_provider("宽20mm、深15mm、高10mm",provider="deepseek")
    assert result["requestMetrics"]["calls"][0]["outputTokens"] == 30
    assert "requestMetrics" not in result["document"]


def test_schema_correction_is_included_in_call_count():
    valid={"document":None,"questions":["请补充尺寸"]}
    first={"choices":[{"message":{"content":"invalid JSON"}}],"usage":{"prompt_tokens":10,"completion_tokens":5}}
    second={"choices":[{"message":{"content":json.dumps(valid)}}],"usage":{"prompt_tokens":20,"completion_tokens":6}}
    with configured(), patch("backend.model_provider._credentials",return_value={"apiKey":"test-only-secret"}), patch("urllib.request.urlopen",side_effect=[Wire(first),Wire(second)]):
        result=plan_with_provider("宽20mm",provider="deepseek")
    assert result["requestMetrics"]["callCount"] == 2

