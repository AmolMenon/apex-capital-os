"""Cost and safety controls for the first live model evaluation, proven offline (PostgreSQL as apex_app, scripted
providers, live-mode settings, no network). Each test names the control from docs/LIVE_MODEL_EVALUATION_PLAN.md §5.

Prices are the Claude Opus 5.5 list prices used in the plan (USD 4 / 20 per million input / output tokens)."""
import logging

import pytest
import requests

import db.models as m
from agent_runtime.budget import BudgetService, period_start
from core.config import Settings, settings
from llm_gateway import LLMRequest
from llm_gateway.errors import (LLMAuthError, LLMGatewayError, LLMNotConfigured, LLMOutputTruncated, LLMRateLimited, LLMRefused,
                                LLMTimeout)
from llm_gateway.gateway import LLMGateway, bind_to_workspace
from llm_gateway.providers import AnthropicProvider
from llm_gateway.providers.base import ProviderResponse
from tests.conftest import TestingSessionLocal
from tests.support.llm_fakes import FakeHTTP, FakeHTTPResponse, ScriptedProvider
from tests.test_budgets_and_worker import _A, _run_job, _set_budget, _usage, ws  # noqa: F401 (fixture)

MODEL = "claude-opus-5-5"
PRICES = '{"anthropic:claude-opus-5-5": {"input_per_mtok": 4, "output_per_mtok": 20}}'
KEY = "sk-ant-EVAL-SECRET-DO-NOT-LOG"


def _live(**kw) -> Settings:
    base = dict(APEX_LLM_MODE="live", APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED=True, ANTHROPIC_API_KEY=KEY,
                ANTHROPIC_MODEL=MODEL, LLM_PRICES_JSON=PRICES, LLM_MAX_RETRIES=2)
    return Settings(_env_file=None, **(base | kw))


def _gw(*script, provider=None, **kw):
    s = _live(**kw)
    p = provider or ScriptedProvider(*script, name="anthropic")
    return LLMGateway({"anthropic": p}, s, sleep=lambda _: None, rand=lambda: 0.5), p


def ok(answer="a", i=1000, o=100, stop="end_turn"):
    return ProviderResponse(text=f'{{"answer": "{answer}"}}', data=None, input_tokens=i, output_tokens=o,
                            stop_reason=stop)


def _ledger(ws_id):
    s = TestingSessionLocal()
    try:
        return [(r.status, r.input_tokens, r.output_tokens, r.cost_usd, r.attempt)
                for r in s.query(m.LLMCall).filter_by(workspace_id=ws_id).order_by(m.LLMCall.id)]
    finally:
        s.close()


def _bound(gw, ws_id):
    return bind_to_workspace(gw, TestingSessionLocal, ws_id)


def _req(**kw):
    return LLMRequest(system="s", prompt="synthetic", output_model=_A, max_tokens=100, **kw)


# ---------------------------------------------------------------------------------------- 5.1 the cap is enforced
def test_workspace_cost_cap_refuses_before_sending(ws, owner_engine):  # noqa: F811
    _set_budget(owner_engine, ws.id, cost=0.0001)              # below one call's reserved upper bound
    gw, p = _gw(ok())
    job = _run_job(ws, gw)
    assert (job.status, job.error_code) == ("failed", "LLM_BUDGET_EXCEEDED")
    assert p.calls == []                                       # nothing reached the provider
    u = _usage(ws.id)
    assert u is None or (u.cost_reserved_usd, u.cost_used_usd) == (0, 0)


def test_global_cap_spans_workspaces(ws, owner_engine, monkeypatch):  # noqa: F811
    """Two workspaces, each with a generous budget: the database-wide cap still stops the second one."""
    s = TestingSessionLocal()
    other = m.Workspace(name="Second synthetic fund")
    s.add(other); s.commit(); other_id = other.id; s.close()
    _set_budget(owner_engine, ws.id, cost=30.0)
    _set_budget(owner_engine, other_id, cost=30.0)
    gw, p = _gw(ok(), ok())
    est_cost = gw._estimate(*_route_and_call(gw))[1]
    monkeypatch.setattr(settings, "LLM_GLOBAL_COST_CAP_USD", est_cost * 1.5)   # room for one reservation only
    _bound(gw, ws.id).generate(_req())
    with pytest.raises(LLMGatewayError) as e:
        _bound(gw, other_id).generate(_req())
    assert e.value.code == "LLM_GLOBAL_COST_CAP_EXCEEDED"
    assert len(p.calls) == 1


def test_global_cap_refuses_unpriced_models(ws, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "LLM_GLOBAL_COST_CAP_USD", 30.0)
    gw, p = _gw(ok(), LLM_PRICES_JSON="")
    with pytest.raises(Exception) as e:
        _bound(gw, ws.id).generate(_req())
    assert getattr(e.value, "code", "") == "LLM_BUDGET_PRICING_UNKNOWN" and p.calls == []


def _route_and_call(gw):
    from llm_gateway import config as cfg
    from llm_gateway.providers.base import ProviderCall

    route = cfg.resolve_route("default", gw._settings)
    req = _req()
    call = ProviderCall(system=req.system, prompt=req.prompt, model=route.model, max_tokens=100, temperature=0.0,
                        timeout_s=route.timeout_s, json_schema=_A.model_json_schema())
    return route, call


# ------------------------------------------------------------------------------ 5.2 every call is in the ledger
def test_every_provider_call_is_a_ledger_row(ws):  # noqa: F811
    """A rate-limited attempt, a successful attempt with invalid JSON, and the repair round: three provider calls,
    three ledger rows, each with its own status and tokens."""
    bad = ProviderResponse(text="not json", data=None, input_tokens=900, output_tokens=40, stop_reason="end_turn")
    gw, p = _gw(LLMRateLimited("429"), bad, ok("fixed", 950, 60))
    r = _bound(gw, ws.id).generate(_req())
    assert r.output.answer == "fixed" and r.repaired
    rows = _ledger(ws.id)
    assert len(rows) == len(p.calls) == 3
    assert [x[0] for x in rows] == ["LLM_RATE_LIMITED", "succeeded", "succeeded"]
    assert rows[1][1:3] == (900, 40) and rows[2][1:3] == (950, 60)
    u = _usage(ws.id)
    assert u.tokens_used == 900 + 40 + 950 + 60 and u.tokens_reserved == 0
    assert u.cost_used_usd == pytest.approx((1850 * 4 + 100 * 20) / 1e6)


# ------------------------------------------------------------------- 5.3 the budget is reserved before the call
def test_reservation_exists_while_the_provider_runs(ws):  # noqa: F811
    seen = {}

    class Inspecting(ScriptedProvider):
        def call(self, c):
            u = _usage(ws.id)
            seen["reserved"] = (u.tokens_reserved, u.cost_reserved_usd)
            return super().call(c)

    gw, _ = _gw(provider=Inspecting(ok(), name="anthropic"))
    _bound(gw, ws.id).generate(_req())
    tokens, cost = seen["reserved"]
    assert tokens > 100 and cost > 0                              # input estimate + the whole output allowance
    u = _usage(ws.id)
    assert (u.tokens_reserved, u.cost_reserved_usd) == (0, 0)    # replaced by actual use afterwards


# --------------------------------------------------------------------------- 5.4 retries cannot bypass the budget
def test_retry_after_a_possibly_billed_timeout_needs_its_own_reservation(ws, owner_engine):  # noqa: F811
    gw, p = _gw(LLMTimeout("t", billing_unknown=True), ok())
    est_cost = gw._estimate(*_route_and_call(gw))[1]
    _set_budget(owner_engine, ws.id, cost=est_cost * 1.5)       # one reservation fits, two do not
    with pytest.raises(Exception) as e:
        _bound(gw, ws.id).generate(_req())
    assert getattr(e.value, "code", "") == "LLM_BUDGET_EXCEEDED"
    assert len(p.calls) == 1                                      # the retry was refused before sending
    u = _usage(ws.id)
    assert u.cost_used_usd == pytest.approx(est_cost) and u.cost_reserved_usd == 0


def test_retries_are_bounded(ws):  # noqa: F811
    gw, p = _gw(*(LLMRateLimited("429") for _ in range(5)), LLM_MAX_RETRIES=2)
    with pytest.raises(LLMRateLimited):
        _bound(gw, ws.id).generate(_req())
    assert len(p.calls) == 3 and len(_ledger(ws.id)) == 3


# --------------------------------------------------------------------------- 5.5 failed calls are accounted for
def test_http_error_is_not_billed(ws):  # noqa: F811
    gw, _ = _gw(LLMAuthError("401"))
    with pytest.raises(LLMAuthError):
        _bound(gw, ws.id).generate(_req())
    u = _usage(ws.id)
    assert (u.tokens_reserved, u.tokens_used, u.cost_used_usd) == (0, 0, 0)
    assert _ledger(ws.id) == [("LLM_AUTH_FAILED", 0, 0, 0.0, 1)]


@pytest.mark.parametrize("status, charged", [(500, True), (502, True), (503, True), (504, True), (529, True),
                                             (408, True), (409, False), (400, False), (413, False), (429, False)])
def test_server_errors_are_possible_charges_and_rejections_are_not(ws, status, charged):  # noqa: F811
    """The published pricing is silent on failed requests: a 5xx or 408 may follow processing, so the reservation is
    kept as spent; a 4xx rejection is refused before processing and releases it."""
    provider = AnthropicProvider(KEY, http=FakeHTTP(FakeHTTPResponse(status, {"error": {"message": "x"}})))
    gw, _ = _gw(provider=provider, LLM_MAX_RETRIES=0)
    est_tokens, est_cost = gw._estimate(*_route_and_call(gw))
    with pytest.raises(LLMGatewayError):
        _bound(gw, ws.id).generate(_req())
    u = _usage(ws.id)
    assert u.tokens_reserved == 0
    assert u.cost_used_usd == (pytest.approx(est_cost) if charged else 0)
    [(_status, _i, _o, cost, _)] = _ledger(ws.id)
    assert cost == (pytest.approx(est_cost) if charged else 0)


def test_provider_spend_limit_stops_without_charge_or_retry(ws):  # noqa: F811
    msg = "You have reached your specified workspace API usage limits. You will regain access on 2027-01-01."
    http = FakeHTTP(*[FakeHTTPResponse(400, {"type": "error", "error": {"type": "invalid_request_error",
                                                                        "message": msg}})] * 3)
    gw, _ = _gw(provider=AnthropicProvider(KEY, http=http))
    with pytest.raises(LLMGatewayError) as e:
        _bound(gw, ws.id).generate(_req())
    assert e.value.code == "LLM_PROVIDER_SPEND_LIMIT_REACHED" and len(http.requests) == 1
    u = _usage(ws.id)
    assert (u.tokens_reserved, u.cost_used_usd) == (0, 0)
    assert [r[0] for r in _ledger(ws.id)] == ["LLM_PROVIDER_SPEND_LIMIT_REACHED"]


def test_timeout_is_charged_as_a_possible_charge(ws):  # noqa: F811
    gw, _ = _gw(LLMTimeout("t", billing_unknown=True), LLM_MAX_RETRIES=0)
    est_tokens, est_cost = gw._estimate(*_route_and_call(gw))
    with pytest.raises(LLMTimeout):
        _bound(gw, ws.id).generate(_req())
    u = _usage(ws.id)
    assert (u.tokens_reserved, u.tokens_used) == (0, est_tokens)
    assert u.cost_used_usd == pytest.approx(est_cost)
    [(status, i, o, cost, _)] = _ledger(ws.id)
    assert (status, i, o) == ("LLM_TIMEOUT", 0, 0) and cost == pytest.approx(est_cost)


@pytest.mark.parametrize("stop, err", [("refusal", LLMRefused), ("max_tokens", LLMOutputTruncated)])
def test_refusal_and_truncation_are_billed_and_not_retried(ws, stop, err):  # noqa: F811
    gw, p = _gw(ok(i=1200, o=100, stop=stop), ok())
    with pytest.raises(err):
        _bound(gw, ws.id).generate(_req())
    assert len(p.calls) == 1                                      # no retry and no repair round
    u = _usage(ws.id)
    assert u.tokens_used == 1300 and u.cost_used_usd == pytest.approx((1200 * 4 + 100 * 20) / 1e6)
    assert [r[0] for r in _ledger(ws.id)] == [err.code]


def test_failed_job_reports_its_cost_in_the_ledger(ws):  # noqa: F811
    gw, _ = _gw(ok(stop="refusal"))
    job = _run_job(ws, gw)
    assert (job.status, job.error_code) == ("failed", "LLM_REFUSED")
    assert [r[0] for r in _ledger(ws.id)] == ["LLM_REFUSED"]


# --------------------------------------------------------------------------- 5.6 credentials never appear
def test_key_never_appears_in_logs_ledger_or_errors(ws, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    http = FakeHTTP(requests.Timeout("read timed out"), FakeHTTPResponse(500, {"error": {"message": "overloaded"}}),
                    FakeHTTPResponse(401, {"error": {"message": "invalid x-api-key"}}))
    provider = AnthropicProvider(KEY, http=http)
    gw, _ = _gw(provider=provider)
    with pytest.raises(LLMAuthError) as e:
        _bound(gw, ws.id).generate(_req())
    assert all(r["headers"]["x-api-key"] == KEY for r in http.requests)     # sent only in the header
    seen = " ".join([caplog.text, str(e.value), repr(e.value), str(_ledger(ws.id))])
    assert KEY not in seen and "EVAL-SECRET" not in seen
    s = TestingSessionLocal()
    try:
        assert KEY not in str([(j.error_message, j.output_json) for j in s.query(m.AgentJob)])
    finally:
        s.close()


# ----------------------------------------------------------------------------- 5.7 / 5.8 fail closed, no bypass
def test_live_call_without_budget_or_ledger_is_refused(ws):  # noqa: F811
    gw, p = _gw(ok())
    with pytest.raises(LLMNotConfigured, match="budget"):
        gw.generate(_req())
    with pytest.raises(LLMNotConfigured, match="ledger"):
        gw.generate(_req(), budget=object())
    assert p.calls == []


def test_live_call_without_deal_data_authorisation_is_refused(ws):  # noqa: F811
    gw, p = _gw(ok(), APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED=False)
    with pytest.raises(LLMNotConfigured, match="not authorised"):
        _bound(gw, ws.id).generate(_req())
    assert p.calls == []


def test_ic_report_sections_are_reserved_and_ledgered(ws, monkeypatch):  # noqa: F811
    """The model-written IC report path (outside the agent runtime) is bound to the workspace budget and ledger."""
    from llm_gateway import gateway as G
    from reports.ic import service as S

    live = _live()
    http = FakeHTTP(FakeHTTPResponse(200, {"content": [{"type": "text", "text": '{"answer": "x"}'}],
                                           "stop_reason": "end_turn",
                                           "usage": {"input_tokens": 700, "output_tokens": 90}}))
    for k in ("APEX_LLM_MODE", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "LLM_PRICES_JSON",
              "APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED"):
        monkeypatch.setattr(settings, k, getattr(live, k))
    real = G.build_gateway
    monkeypatch.setattr(G, "build_gateway", lambda s=None, **kw: real(s, http=http, **kw))
    gw = S.gateway_or_none(ws.id, TestingSessionLocal)
    assert isinstance(gw, G.BoundGateway)
    gw.generate(_req())
    assert _ledger(ws.id) == [("succeeded", 700, 90, pytest.approx((700 * 4 + 90 * 20) / 1e6), 1)]
    assert _usage(ws.id).tokens_used == 790


def test_ic_report_tool_uses_the_job_context(ws, monkeypatch):  # noqa: F811
    from agent_runtime import tools as T

    calls = []

    class Ctx:
        def llm(self, req):
            calls.append(req)
            return "result"

    assert T._JobGateway(Ctx()).generate("req") == "result" and calls == ["req"]


def test_budget_period_is_the_calendar_month():
    from datetime import datetime

    assert period_start(datetime(2026, 12, 9, 15)).isoformat() == "2026-12-01"
    assert BudgetService  # imported: the reservation path above is the one exercised


# ------------------------------------------------------------- every schema Apex sends is one JSON outputs accepts
def test_every_application_schema_is_accepted_by_json_outputs():
    """Recursive schemas are refused by the API; this would otherwise surface only on the first live call."""
    from agent_runtime.agents.evidence_extraction import _ModelOutput
    from diligence.engine import DRAFTS
    from llm_gateway.providers.anthropic import strict_schema
    from llm_gateway.smoke import SmokeAnswer
    from reports.ic.compose import SCHEMA

    schemas = {f"draft:{k}": v.model_json_schema() for k, v in DRAFTS.items()}
    schemas |= {"ic_section": SCHEMA, "evidence_extraction": _ModelOutput.model_json_schema(),
                "smoke": SmokeAnswer.model_json_schema()}
    for name, schema in schemas.items():
        out = strict_schema(schema)                         # raises on recursion
        text = str(out)
        assert "maxLength" not in text and "minimum" not in text and "pattern" not in text, name


# ----------------------------------------------------------------- the reservation is a true upper bound
def test_reservation_bounds_input_by_utf8_bytes(ws):  # noqa: F811
    """One token per UTF-8 byte plus framing: rupee signs and other multi-byte text cannot push the true input
    above the reservation, whatever the tokenizer does."""
    from llm_gateway.providers.base import ProviderCall

    gw, _ = _gw(ok())
    route, call = _route_and_call(gw)
    text = "Revenue ₹152,000,000 vs deck ₹18.4 Cr. " * 50
    rich = ProviderCall(system=call.system, prompt=text, model=call.model, max_tokens=call.max_tokens,
                        temperature=0.0, timeout_s=call.timeout_s, json_schema=call.json_schema)
    tokens, _cost = gw._estimate(route, rich)
    sent = rich.system + rich.prompt + __import__("json").dumps(rich.json_schema)
    assert tokens >= len(sent.encode("utf-8")) + rich.max_tokens > len(sent) + rich.max_tokens


@pytest.mark.parametrize("exc", [KeyboardInterrupt(), RuntimeError("unwrapped library error")])
def test_interrupted_call_is_charged_as_possible_cost(ws, exc):  # noqa: F811
    """A provider call that ends in anything other than a typed outcome may have been billed: the full
    reservation is kept as spent and a ledger row records it."""
    class Raising(ScriptedProvider):
        def call(self, c):
            self.calls.append(c)
            raise exc

    gw, p = _gw(provider=Raising(name="anthropic"))
    est_cost = gw._estimate(*_route_and_call(gw))[1]
    with pytest.raises(type(exc)):
        _bound(gw, ws.id).generate(_req())
    u = _usage(ws.id)
    assert u.cost_reserved_usd == 0 and u.cost_used_usd == pytest.approx(est_cost)
    rows = _ledger(ws.id)
    assert [r[0] for r in rows] == ["LLM_INTERRUPTED"] and rows[0][3] == pytest.approx(est_cost)
    assert len(p.calls) == 1                     # not retried
