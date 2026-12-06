"""Provider adapter contract tests: request shape, response parsing and error
mapping for every provider, against recorded-style HTTP fixtures (no network)."""
import pytest
import requests

from llm_gateway.errors import (
    LLMAuthError, LLMInvalidRequest, LLMQuotaExceeded, LLMRateLimited, LLMTimeout, LLMUnavailable,
)
from llm_gateway.providers import AnthropicProvider, GeminiProvider, OpenAIProvider, ProviderCall
from tests.support.llm_fakes import _NO_JSON, FakeHTTP, FakeHTTPResponse

pytestmark = pytest.mark.unit

KEY = "test-api-key-123"
SCHEMA = {"type": "object", "properties": {"v": {"type": "integer"}}, "required": ["v"]}

SUCCESS = {
    "anthropic": {"content": [{"type": "tool_use", "name": "submit_result", "input": {"v": 1}}],
                  "usage": {"input_tokens": 12, "output_tokens": 3}},
    "openai": {"choices": [{"message": {"content": '{"v": 1}'}}], "usage": {"prompt_tokens": 12, "completion_tokens": 3}},
    "gemini": {"candidates": [{"content": {"parts": [{"text": '{"v": 1}'}]}}],
               "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 3}},
}
CLASSES = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "gemini": GeminiProvider}


def _call(schema=SCHEMA):
    return ProviderCall(system="SYS", prompt="PROMPT", model="model-x", max_tokens=100, temperature=0.0,
                        timeout_s=9.0, json_schema=schema)


@pytest.mark.parametrize("name", CLASSES)
def test_request_shape_and_credentials(name):
    http = FakeHTTP(FakeHTTPResponse(200, SUCCESS[name]))
    CLASSES[name](KEY, http=http).call(_call())
    req = http.requests[0]
    assert KEY not in req["url"] and "key=" not in req["url"]           # never in the URL
    assert KEY in " ".join(str(v) for v in req["headers"].values())    # header only
    assert req["timeout"] == 9.0
    body = str(req["json"])
    assert "SYS" in body and "PROMPT" in body and ("model-x" in body or "model-x" in req["url"])


def test_anthropic_forces_structured_tool():
    http = FakeHTTP(FakeHTTPResponse(200, SUCCESS["anthropic"]))
    AnthropicProvider(KEY, http=http).call(_call())
    body = http.requests[0]["json"]
    assert body["tool_choice"] == {"type": "tool", "name": "submit_result"}
    assert body["tools"][0]["input_schema"] == SCHEMA
    assert http.requests[0]["headers"]["anthropic-version"]


def test_openai_uses_json_schema_response_format():
    http = FakeHTTP(FakeHTTPResponse(200, SUCCESS["openai"]))
    OpenAIProvider(KEY, http=http).call(_call())
    assert http.requests[0]["json"]["response_format"]["json_schema"]["schema"] == SCHEMA


def test_gemini_requests_json_and_states_schema():
    http = FakeHTTP(FakeHTTPResponse(200, SUCCESS["gemini"]))
    GeminiProvider(KEY, http=http).call(_call())
    body = http.requests[0]["json"]
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert '"required": ["v"]' in body["contents"][0]["parts"][0]["text"]


@pytest.mark.parametrize("name", CLASSES)
def test_success_parsing_and_usage(name):
    r = CLASSES[name](KEY, http=FakeHTTP(FakeHTTPResponse(200, SUCCESS[name]))).call(_call())
    assert (r.input_tokens, r.output_tokens) == (12, 3)
    assert r.data == {"v": 1} if name == "anthropic" else r.text == '{"v": 1}'


@pytest.mark.parametrize("name", CLASSES)
@pytest.mark.parametrize("reply, expected", [
    (FakeHTTPResponse(401, {"error": {"message": "bad key"}}), LLMAuthError),
    (FakeHTTPResponse(403, {}), LLMAuthError),
    (FakeHTTPResponse(429, {"error": {"type": "rate_limit"}}, {"retry-after": "4"}), LLMRateLimited),
    (FakeHTTPResponse(500, {}), LLMUnavailable),
    (FakeHTTPResponse(529, {"error": {"type": "overloaded_error"}}), LLMUnavailable),
    (FakeHTTPResponse(400, {"error": {"message": "bad request"}}), LLMInvalidRequest),
    (FakeHTTPResponse(200, _NO_JSON), LLMUnavailable),
    (requests.Timeout("slow"), LLMTimeout),
    (requests.ConnectionError("down"), LLMUnavailable),
])
def test_error_mapping(name, reply, expected):
    with pytest.raises(expected) as err:
        CLASSES[name](KEY, http=FakeHTTP(reply)).call(_call())
    assert KEY not in str(err.value)
    if expected is LLMRateLimited:
        assert err.value.retry_after == 4.0 and err.value.retryable


@pytest.mark.parametrize("name, body", [
    ("openai", {"error": {"code": "insufficient_quota"}}),
    ("anthropic", {"error": {"message": "Your credit balance is too low"}}),
    ("gemini", {"error": {"message": "Quota exceeded for quota metric requests per day"}}),
])
def test_quota_exhaustion_is_not_retried(name, body):
    with pytest.raises(LLMQuotaExceeded) as err:
        CLASSES[name](KEY, http=FakeHTTP(FakeHTTPResponse(429, body))).call(_call())
    assert not err.value.retryable


def test_gemini_retry_info_honoured():
    body = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"}]}}
    with pytest.raises(LLMRateLimited) as err:
        GeminiProvider(KEY, http=FakeHTTP(FakeHTTPResponse(429, body))).call(_call())
    assert err.value.retry_after == 12.0


@pytest.mark.parametrize("name", CLASSES)
def test_unconfigured_without_key(name):
    assert not CLASSES[name](None, http=object()).configured()


def test_network_guard_blocks_real_provider_calls():
    with pytest.raises(AssertionError, match="real LLM provider call"):
        requests.post("https://api.anthropic.com/v1/messages", json={}, timeout=1)
