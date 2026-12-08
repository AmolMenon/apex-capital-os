"""M8: the offline live-model readiness check. No model call is made; a dummy key is used only to show that a
key's *value* never appears in the output."""
import json

from llm_gateway import readiness as RD

DUMMY = "dummy-key-for-readiness-test-0123456789"
PRICES = json.dumps({"anthropic:claude-sonnet-5-5": {"input_per_mtok": 3, "output_per_mtok": 15}})


def _settings(**kw):
    from core.config import settings
    return settings.model_copy(update=kw)


def test_the_default_configuration_is_not_ready_and_says_why(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    rep = RD.check(_settings(LLM_PRICES_JSON="", BUDGET_DEFAULT_MONTHLY_COST_USD=None, ANTHROPIC_API_KEY=None,
                             OPENAI_API_KEY=None, GEMINI_API_KEY=None))
    assert rep["ready"] is False
    blocking = " ".join(rep["blocking"])
    assert "LLM_PRICES_JSON is empty" in blocking and "key MISSING" in blocking
    assert "BUDGET_DEFAULT_MONTHLY_COST_USD is not set" in blocking


def test_a_priced_keyed_budgeted_configuration_is_ready_and_never_prints_the_key(monkeypatch, capsys):
    s = _settings(LLM_PRICES_JSON=PRICES, BUDGET_DEFAULT_MONTHLY_COST_USD=10.0, ANTHROPIC_API_KEY=DUMMY,
                  LLM_DEFAULT_PROVIDER="anthropic", APEX_EXTRACTION_PROVIDER=None, APEX_REASONING_PROVIDER=None,
                  APEX_SYNTHESIS_PROVIDER=None, APEX_GRADER_PROVIDER=None, APEX_AGENT_PROVIDER=None,
                  APEX_EXTRACTION_MODEL=None, APEX_REASONING_MODEL=None, APEX_SYNTHESIS_MODEL=None,
                  APEX_GRADER_MODEL=None, APEX_AGENT_MODEL=None, ANTHROPIC_MODEL="claude-sonnet-5-5")
    rep = RD.check(s)
    assert rep["ready"] is True, rep["blocking"]
    assert DUMMY not in json.dumps(rep)
    import core.config as cfg
    monkeypatch.setattr(cfg, "settings", s)
    assert RD.main([]) == 0
    printed = capsys.readouterr().out
    assert "READY" in printed and DUMMY not in printed


def test_an_unpriced_route_or_insane_limits_block_readiness():
    base = dict(LLM_PRICES_JSON=PRICES, BUDGET_DEFAULT_MONTHLY_COST_USD=10.0, ANTHROPIC_API_KEY=DUMMY,
                LLM_DEFAULT_PROVIDER="anthropic", ANTHROPIC_MODEL="claude-sonnet-5-5")
    rep = RD.check(_settings(**base, APEX_GRADER_MODEL="unpriced-model"))
    assert not rep["ready"] and any(b.startswith("route:grader") and "price MISSING" in b for b in rep["blocking"])
    rep = RD.check(_settings(**base, LLM_TIMEOUT_SECONDS=600))
    assert not rep["ready"] and any(b.startswith("timeout") for b in rep["blocking"])
    rep = RD.check(_settings(**{**base, "BUDGET_DEFAULT_MONTHLY_COST_USD": 0.0}))
    assert not rep["ready"] and any(b.startswith("monthly cost budget") for b in rep["blocking"])


def test_cost_estimate():
    prices = json.loads(PRICES)
    e = RD.estimate(prices, "anthropic", "claude-sonnet-5-5", calls=39, input_tokens=1_000_000, output_tokens=100_000)
    assert e["cost_usd"] == 4.5
    assert RD.estimate(prices, "openai", "x", 1, 1, 1)["cost_usd"] is None
