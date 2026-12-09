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
    "anthropic": {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": '{"v": 1}'}],
                  "stop_reason": "end_turn", "usage": {"input_tokens": 12, "output_tokens": 3}},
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


def test_anthropic_uses_json_outputs_without_forced_tools_or_sampling():
    # Current Claude models (Opus 5.5, Sonnet 5.5, Fable 5.1/5.2) return HTTP 400 for a forced tool_choice and for
    # any sampling parameter, so the adapter asks for structured output through output_config.format instead.
    http = FakeHTTP(FakeHTTPResponse(200, SUCCESS["anthropic"]))
    r = AnthropicProvider(KEY, http=http).call(_call())
    req = http.requests[0]
    body = req["json"]
    assert req["url"] == "https://api.anthropic.com/v1/messages"
    assert "tool_choice" not in body and "tools" not in body
    assert not {"temperature", "top_p", "top_k"} & set(body)
    assert "thinking" not in body                     # the model's default (adaptive) is used
    assert body["output_config"]["format"] == {"type": "json_schema",
                                               "schema": SCHEMA | {"additionalProperties": False}}
    assert "effort" not in body["output_config"]      # only when LLM_EFFORT is configured
    assert req["headers"]["anthropic-version"]
    assert (r.text, r.data, r.stop_reason) == ('{"v": 1}', None, "end_turn")   # thinking block skipped


def test_anthropic_effort_and_local_base_url():
    http = FakeHTTP(FakeHTTPResponse(200, SUCCESS["anthropic"]))
    AnthropicProvider(KEY, http=http, base_url="http://127.0.0.1:9999/", effort="medium").call(_call())
    assert http.requests[0]["url"] == "http://127.0.0.1:9999/v1/messages"
    assert http.requests[0]["json"]["output_config"]["effort"] == "medium"
    with pytest.raises(ValueError):
        AnthropicProvider(KEY, http=http, effort="extreme")


def test_strict_schema_drops_unsupported_constraints_and_closes_objects():
    from llm_gateway.providers.anthropic import strict_schema

    schema = {"type": "object", "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 9, "pattern": "^a"},
        "n": {"type": "integer", "minimum": 0, "maximum": 5},
        "when": {"type": "string", "format": "date-time"}, "odd": {"type": "string", "format": "x-custom"},
        "items": {"type": "array", "maxItems": 3, "items": {"$ref": "#/$defs/Item"}}},
        "$defs": {"Item": {"type": "object", "properties": {"q": {"type": "string", "maxLength": 4}}}}}
    out = strict_schema(schema)
    assert out["additionalProperties"] is False and out["$defs"]["Item"]["additionalProperties"] is False
    assert out["properties"]["name"] == {"type": "string"} and out["properties"]["n"] == {"type": "integer"}
    assert out["properties"]["when"]["format"] == "date-time" and "format" not in out["properties"]["odd"]
    assert "maxItems" not in out["properties"]["items"] and "maxLength" not in str(out)
    assert schema["properties"]["name"]["maxLength"] == 9     # the caller's schema is not modified


def test_strict_schema_refuses_recursive_definitions():
    from llm_gateway.providers.anthropic import strict_schema

    rec = {"type": "object", "properties": {"n": {"$ref": "#/$defs/Node"}},
           "$defs": {"Node": {"type": "object", "properties": {"child": {"$ref": "#/$defs/Node"}}}}}
    with pytest.raises(LLMInvalidRequest):
        strict_schema(rec)


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_anthropic_reports_stop_reason(stop):
    body = SUCCESS["anthropic"] | {"stop_reason": stop}
    r = AnthropicProvider(KEY, http=FakeHTTP(FakeHTTPResponse(200, body))).call(_call())
    assert r.stop_reason == stop


def test_anthropic_cache_tokens_are_counted_conservatively():
    """No cache_control is sent; if the API still reports cache tokens they must not be missed by the ledger."""
    body = SUCCESS["anthropic"] | {"usage": {"input_tokens": 100, "output_tokens": 50,
                                             "cache_creation_input_tokens": 10, "cache_read_input_tokens": 7}}
    r = AnthropicProvider(KEY, http=FakeHTTP(FakeHTTPResponse(200, body))).call(_call())
    assert (r.input_tokens, r.output_tokens) == (100 + 2 * 10 + 7, 50)
    plain = SUCCESS["anthropic"] | {"usage": {"input_tokens": 100, "output_tokens": 50}}
    assert AnthropicProvider(KEY, http=FakeHTTP(FakeHTTPResponse(200, plain))).call(_call()).input_tokens == 100


@pytest.mark.parametrize("status, message, extra", [
    (400, "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01.", {}),
    (400, "You have reached your specified API usage limits. You will regain access on 2027-01-01.", {}),
    (429, "Monthly spend cap reached", {"details": {"error_code": "enforced_spend_limit_reached"}}),
])
def test_anthropic_provider_spend_limits_are_their_own_fatal_error(status, message, extra):
    from llm_gateway.errors import LLMProviderSpendLimit

    body = {"type": "error", "error": {"type": "x", "message": message, **extra}}
    with pytest.raises(LLMProviderSpendLimit) as e:
        AnthropicProvider(KEY, http=FakeHTTP(FakeHTTPResponse(status, body))).call(_call())
    assert e.value.code == "LLM_PROVIDER_SPEND_LIMIT_REACHED" and not e.value.retryable
    assert not e.value.billing_unknown                                     # refused before processing


def test_anthropic_workspace_pin():
    from llm_gateway.errors import LLMProviderWorkspaceMismatch

    ok = FakeHTTPResponse(200, SUCCESS["anthropic"], headers={"Anthropic-Workspace-Id": "wrkspc_eval"})
    assert AnthropicProvider(KEY, http=FakeHTTP(ok), expected_workspace="wrkspc_eval").call(_call()).text
    assert AnthropicProvider(KEY, http=FakeHTTP(ok)).call(_call()).text            # unpinned: header not needed
    for headers in ({"anthropic-workspace-id": "wrkspc_other"}, {}):
        http = FakeHTTP(FakeHTTPResponse(200, SUCCESS["anthropic"], headers=headers),
                        FakeHTTPResponse(200, SUCCESS["anthropic"], headers={"anthropic-workspace-id": "wrkspc_eval"}))
        p = AnthropicProvider(KEY, http=http, expected_workspace="wrkspc_eval")
        with pytest.raises(LLMProviderWorkspaceMismatch) as e:
            p.call(_call())
        assert e.value.billing_unknown and not e.value.retryable           # it may have been billed elsewhere
        with pytest.raises(LLMProviderWorkspaceMismatch):
            p.call(_call())                                                # latched: nothing more is sent
        assert len(http.requests) == 1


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
    assert r.text == '{"v": 1}'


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
