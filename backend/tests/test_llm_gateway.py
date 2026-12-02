"""LLM gateway: routing, retries, validation/repair, accounting, compatibility (no network)."""
import pytest
from pydantic import BaseModel

from core.config import Settings
from llm_gateway import (
    LLMAuthError, LLMInvalidOutput, LLMNotConfigured, LLMRateLimited, LLMRequest, LLMTimeout, LLMUnavailable,
)
from llm_gateway.config import resolve_route
from llm_gateway.gateway import GatewayLLMProvider, LLMGateway
from services.llm_provider import LLMNotConfiguredError, LLMProviderException
from tests.support.llm_fakes import ScriptedProvider, scripted_gateway, structured, text

pytestmark = pytest.mark.unit


class Answer(BaseModel):
    value: int
    label: str


def _req(**kw):
    return LLMRequest(system="sys", prompt="SECRET-PROMPT-TEXT", output_model=Answer, **kw)


# --------------------------------------------------------------------------- routing / configuration
def test_claude_is_the_default_provider_for_every_purpose():
    s = Settings(_env_file=None)
    for purpose in ("default", "extraction", "reasoning", "synthesis", "grader", "agent"):
        r = resolve_route(purpose, s)
        assert (r.provider, r.model) == ("anthropic", s.ANTHROPIC_MODEL)


def test_purpose_can_be_rerouted_centrally():
    s = Settings(_env_file=None, APEX_EXTRACTION_PROVIDER="openai", APEX_GRADER_PROVIDER="gemini",
                 APEX_GRADER_MODEL="gemini-x", LLM_DEFAULT_PROVIDER="anthropic")
    assert resolve_route("extraction", s).provider == "openai"
    assert (resolve_route("grader", s).provider, resolve_route("grader", s).model) == ("gemini", "gemini-x")
    assert resolve_route("reasoning", s).provider == "anthropic"


@pytest.mark.parametrize("field", ["LLM_DEFAULT_PROVIDER", "APEX_AGENT_PROVIDER"])
def test_unknown_provider_rejected_at_startup(field):
    with pytest.raises(ValueError):
        Settings(_env_file=None, **{field: "mystery-llm"})


def test_unconfigured_provider_raises_not_configured():
    s = Settings(_env_file=None)
    gw = LLMGateway({"anthropic": ScriptedProvider(configured=False)}, s)
    with pytest.raises(LLMNotConfigured) as err:
        gw.generate(_req())
    assert isinstance(err.value, LLMNotConfiguredError)  # API keeps its 503 mapping


# --------------------------------------------------------------------------- retries
def test_retryable_errors_back_off_then_succeed():
    sleeps = []
    gw, p = scripted_gateway(LLMRateLimited("429", retry_after=7.0), LLMUnavailable("503"),
                             structured({"value": 1, "label": "ok"}), sleeps=sleeps)
    r = gw.generate(_req())
    assert r.output == Answer(value=1, label="ok") and r.attempts == 3
    assert sleeps[0] == 7.0           # Retry-After honoured
    assert sleeps[1] == pytest.approx(2.0)   # base * 2**1 * (0.5 + 0.5)


@pytest.mark.parametrize("exc", [LLMAuthError("401"), LLMInvalidOutput("x")])
def test_non_retryable_errors_fail_fast(exc):
    gw, p = scripted_gateway(exc, structured({"value": 1, "label": "never"}))
    with pytest.raises(type(exc)):
        gw.generate(_req())
    assert len(p.calls) == 1


def test_retries_are_bounded():
    gw, p = scripted_gateway(*[LLMTimeout("t")] * 3, LLM_MAX_RETRIES=2)
    with pytest.raises(LLMTimeout):
        gw.generate(_req())
    assert len(p.calls) == 3


# --------------------------------------------------------------------------- structured output
def test_invalid_output_gets_exactly_one_repair_round():
    gw, p = scripted_gateway(text("not json"), structured({"value": 2, "label": "fixed"}, 7, 3))
    r = gw.generate(_req())
    assert r.repaired and r.output.value == 2
    assert r.usage.input_tokens == 17 and r.usage.output_tokens == 8
    assert "previous answer was rejected" in p.calls[1].prompt


def test_still_invalid_after_repair_is_a_typed_failure():
    gw, p = scripted_gateway(structured({"value": "nope"}), structured({"label": "missing value"}))
    with pytest.raises(LLMInvalidOutput) as err:
        gw.generate(_req())
    assert "value" in str(err.value) and "SECRET" not in str(err.value)
    assert isinstance(err.value, LLMProviderException)  # API keeps its 502 mapping


def test_fenced_json_text_is_accepted():
    gw, _ = scripted_gateway(text('```json\n{"value": 3, "label": "x"}\n```'))
    assert gw.generate(_req()).output.value == 3


def test_schema_is_sent_to_the_provider():
    gw, p = scripted_gateway(structured({"value": 1, "label": "a"}))
    gw.generate(_req())
    assert p.calls[0].json_schema["properties"].keys() == {"value", "label"}


def test_free_text_call():
    gw, _ = scripted_gateway(text("plain answer"))
    r = gw.generate(LLMRequest(system="s", prompt="p"))
    assert r.data == "plain answer" and r.output is None


# --------------------------------------------------------------------------- accounting
def test_cost_uses_configured_prices_only():
    prices = '{"anthropic:claude-sonnet-5-5": {"input_per_mtok": 3, "output_per_mtok": 15}}'
    gw, _ = scripted_gateway(structured({"value": 1, "label": "a"}, 1_000_000, 100_000), LLM_PRICES_JSON=prices)
    assert gw.generate(_req()).cost_usd == pytest.approx(4.5)
    gw2, _ = scripted_gateway(structured({"value": 1, "label": "a"}))
    assert gw2.generate(_req()).cost_usd is None  # unpriced: never guessed


def test_bad_price_table_rejected():
    with pytest.raises(ValueError):
        scripted_gateway(LLM_PRICES_JSON='{"claude": {"input_per_mtok": 1}}')


def test_ledger_records_every_attempt_without_content():
    records = []
    gw, _ = scripted_gateway(LLMUnavailable("503"), structured({"value": 1, "label": "a"}, 11, 4))
    gw.generate(_req(metadata={"job_id": 9}), recorder=records.append)
    assert [r.status for r in records] == ["LLM_UNAVAILABLE", "succeeded"]
    assert records[1].usage.input_tokens == 11 and records[1].metadata == {"job_id": 9}
    assert "SECRET-PROMPT-TEXT" not in repr(records)


# --------------------------------------------------------------------------- v1 compatibility
def test_v1_adapter_returns_data_and_usage():
    gw, _ = scripted_gateway(structured({"items": []}, 5, 2))
    data, usage = GatewayLLMProvider(gw).generate_structured("s", "u", {"type": "object"})
    assert data == {"items": []} and (usage["input"], usage["output"], usage["provider"]) == (5, 2, "anthropic")


def test_get_llm_provider_live_requires_default_provider_key(monkeypatch):
    from core.config import settings
    from services.llm_provider import get_llm_provider

    monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", None)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "only-gemini-key")
    with pytest.raises(LLMNotConfiguredError):
        get_llm_provider()
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key-not-used")
    assert isinstance(get_llm_provider(), GatewayLLMProvider)
