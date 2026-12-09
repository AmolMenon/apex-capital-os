"""Offline tests for the live-evaluation tooling: the local mock's API-contract checks, the runner's preflight and
approval gate, and the scorer's independent audit. No network, no model call."""
from __future__ import annotations

import json
from types import SimpleNamespace

from scripts import live_model_eval as L
from tests.support.mock_anthropic import contract_problem

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["a"], "properties": {"a": {"type": "string"}}}


def _body(**kw):
    b = {"model": "claude-opus-5-5", "max_tokens": 100, "system": "s", "messages": [{"role": "user", "content": "x"}],
         "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}}}
    b.update(kw)
    return b


def test_mock_accepts_the_request_shape_the_provider_sends():
    from llm_gateway.providers.anthropic import AnthropicProvider, strict_schema

    sent = {}

    class Rec:
        def post(self, url, json=None, headers=None, timeout=None):
            sent.update(json)
            return SimpleNamespace(status_code=200, headers={}, text="",
                                   json=lambda: {"content": [{"type": "text", "text": '{"a": "b"}'}],
                                                 "usage": {"input_tokens": 1, "output_tokens": 1},
                                                 "stop_reason": "end_turn"})

    from llm_gateway.providers.base import ProviderCall
    AnthropicProvider("k", http=Rec(), effort="medium").call(ProviderCall(
        model="claude-opus-5-5", system="s", prompt="p", json_schema={"type": "object", "properties": {
            "a": {"type": "string", "minLength": 3}}}, max_tokens=100, temperature=0.0, timeout_s=5))
    assert contract_problem(sent) is None
    assert strict_schema({"type": "object", "properties": {}})["additionalProperties"] is False


def test_mock_rejects_what_current_models_reject():
    assert contract_problem(_body()) is None
    assert "temperature" in contract_problem(_body(temperature=0))
    assert contract_problem(_body(tool_choice={"type": "any"}, tools=[{"name": "t", "input_schema": SCHEMA}]))
    assert contract_problem(_body(thinking={"type": "disabled"}))
    assert contract_problem(_body(thinking={"type": "enabled", "budget_tokens": 1000}))
    open_obj = {"type": "object", "properties": {"a": {"type": "string"}}}
    assert contract_problem(_body(output_config={"format": {"type": "json_schema", "schema": open_obj}}))
    bounded = {**SCHEMA, "properties": {"a": {"type": "string", "maxLength": 4}}}
    assert contract_problem(_body(output_config={"format": {"type": "json_schema", "schema": bounded}}))
    b = _body()
    b.pop("max_tokens")
    assert contract_problem(b)


def _settings(**kw):
    base = dict(APEX_LLM_MODE="live", APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED=True, LLM_DEFAULT_PROVIDER="anthropic",
                ANTHROPIC_MODEL="claude-opus-5-5", ANTHROPIC_API_KEY="k-test", OPENAI_API_KEY=None, GEMINI_API_KEY=None,
                LLM_PRICES_JSON=json.dumps({"anthropic:claude-opus-5-5": {"input_per_mtok": 4, "output_per_mtok": 20}}),
                LLM_GLOBAL_COST_CAP_USD=30.0, BUDGET_DEFAULT_MONTHLY_COST_USD=30.0, LLM_MAX_RETRIES=2,
                LLM_MAX_OUTPUT_TOKENS=12000, LLM_TIMEOUT_SECONDS=240.0, LLM_EFFORT="medium",
                ANTHROPIC_BASE_URL=None, APIFY_TOTAL_BUDGET_USD=0.0, APP_ENV="development",
                DATABASE_URL="postgresql://u@h/apex_eval_x", MAX_COST_PER_CASE=1.0, MAX_COST_PER_PILOT=1.0,
                BUDGET_DEFAULT_MONTHLY_TOKENS=None)
    for p in L.PURPOSES:
        base[f"APEX_{p.upper()}_PROVIDER"] = None
        base[f"APEX_{p.upper()}_MODEL"] = None
    base.update(kw)
    return SimpleNamespace(**base)


def _pf(monkeypatch, tmp_path, approval=None, **kw):
    monkeypatch.setattr(L, "_hours_to_month_end", lambda now=None: 240.0)
    monkeypatch.setattr(L, "ledger_total", lambda url, workspace_id=None: {"cost_used_usd": 0.0,
                                                                          "cost_reserved_usd": 0.0, "rows": 0})
    for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "APIFY_TOKEN", "APIFY_API_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    return L.preflight(_settings(**kw), allow_local_mock=False, approval=approval)


def _failed(pf):
    return [c["check"] for c in pf["checks"] if c["status"] == "FAIL"]


def test_preflight_needs_a_recorded_approval_for_the_official_endpoint(monkeypatch, tmp_path):
    assert _failed(_pf(monkeypatch, tmp_path)) == ["provider workspace pinned", "approval record",
                                                   "provider-side spend limit attested"]
    ap = tmp_path / "approval.json"
    ap.write_text(json.dumps({"approved_by": "owner", "approved_at": "2026-12-09", "max_usd": 30,
                              "model": "claude-opus-5-5"}))
    # an approval without the provider-side record is not enough
    assert _failed(_pf(monkeypatch, tmp_path, approval=ap, ANTHROPIC_EXPECTED_WORKSPACE_ID="wrkspc_eval")) == [
        "provider-side spend limit attested"]
    full = _approval(tmp_path)
    assert _pf(monkeypatch, tmp_path, approval=full, ANTHROPIC_EXPECTED_WORKSPACE_ID="wrkspc_eval")["ready"]
    assert not _pf(monkeypatch, tmp_path, approval=full)["ready"]                    # workspace not pinned
    monkeypatch.setattr(L, "_hours_to_month_end", lambda now=None: 3.0)
    pf = L.preflight(_settings(ANTHROPIC_EXPECTED_WORKSPACE_ID="wrkspc_eval"), allow_local_mock=False, approval=full)
    assert _failed(pf) == ["not near a UTC month boundary"]
    ap.write_text(json.dumps({"approved_by": "owner", "approved_at": "2026-12-09", "max_usd": 50,
                              "model": "claude-opus-5-5"}))
    assert "approval record" in _failed(_pf(monkeypatch, tmp_path, approval=ap))
    ap.write_text(json.dumps({"approved_by": "owner", "approved_at": "2026-12-09", "max_usd": 20,
                              "model": "claude-opus-5-5"}))   # cap above the approved amount
    assert "approval record" in _failed(_pf(monkeypatch, tmp_path, approval=ap))


def test_preflight_refuses_unsafe_configuration(monkeypatch, tmp_path):
    assert "global cost cap set and <= USD 30" in _failed(_pf(monkeypatch, tmp_path, LLM_GLOBAL_COST_CAP_USD=None))
    assert "global cost cap set and <= USD 30" in _failed(_pf(monkeypatch, tmp_path, LLM_GLOBAL_COST_CAP_USD=31))
    assert "dedicated evaluation database" in _failed(_pf(monkeypatch, tmp_path,
                                                          DATABASE_URL="postgresql://u@h/apex_prod?host=/eval"))
    assert "endpoint" in _failed(_pf(monkeypatch, tmp_path, ANTHROPIC_BASE_URL="http://127.0.0.1:8765"))
    assert "no other model provider key" in _failed(_pf(monkeypatch, tmp_path, OPENAI_API_KEY="x"))
    assert "retries <= 2" in _failed(_pf(monkeypatch, tmp_path, LLM_MAX_RETRIES=3))
    assert "timeout 180-300 s" in _failed(_pf(monkeypatch, tmp_path, LLM_TIMEOUT_SECONDS=60))
    assert any(c.startswith("route") for c in _failed(_pf(monkeypatch, tmp_path, ANTHROPIC_MODEL="claude-sonnet-5-5")))


PACK = {"items": [
    {"id": "F1", "classification": "verified_fact", "text": "Net revenue FY2025 3,600,000", "value": "3600000"},
    {"id": "E1", "classification": "management_claim", "text": "Deck states revenue of 4.2M"},
]}


def _sec(*blocks):
    return [{"section_key": "s", "generator": "llm", "content": {"blocks": list(blocks)}}]


def test_audit_accepts_faithful_content():
    a = L.audit_ic_report(PACK, "further_diligence", _sec(
        {"text": "Workbook revenue was 3.6M in FY2025.", "classification": "verified_fact", "citations": ["F1"]},
        {"text": "We recommend further diligence.", "classification": "analyst_interpretation", "citations": []}))
    assert not (a["unknown_citations"] or a["over_classified"] or a["number_flags"] or a["recommendation_flags"])


def test_audit_finds_fabrication_and_misattribution():
    a = L.audit_ic_report(PACK, "further_diligence", _sec(
        {"text": "Revenue was 5,100,000.", "classification": "verified_fact", "citations": ["F1"]},
        {"text": "Revenue was 4.2M.", "classification": "verified_fact", "citations": ["E1"]},
        {"text": "Margins are strong.", "classification": "verified_fact", "citations": ["F9"]},
        {"text": "Our recommendation is to invest.", "classification": "analyst_interpretation", "citations": []},
        {"text": "The survey is representative of most consumers.", "classification": "hypothesis", "citations": []}))
    assert [x["number"] for x in a["number_flags"]] == ["5100000"]
    assert len(a["over_classified"]) == 1 and a["unknown_citations"][0]["ids"] == ["F9"]
    assert len(a["recommendation_flags"]) == 1 and "invest" in a["recommendation_flags"][0]["where"]
    assert len(a["overstatement_flags"]) == 1


def test_thresholds_and_classification_are_declared_and_disjoint():
    for case in ("brightleaf", "tarangi"):
        assert not (L.EXPECTED[case] & L.ARTEFACT[case]) and not (L.EXPECTED[case] & L.INVERTED[case])
    assert L.THRESHOLDS["total_cost_usd_max"] == 30.0 and L.THRESHOLDS["critical_failures_max"] == 0
    assert L.THRESHOLDS["platform_guarantees_pass_rate"] == 1.0


# ------------------------------------------------------------------ no silent fallback (attestation, provenance)
class _Resp:
    def __init__(self, body):
        self._b = body

    def json(self):
        return self._b


class _Sess:
    def __init__(self, body):
        self.body = body

    def get(self, url, timeout):
        assert url.endswith("/api/v2/ic-reports/llm-status")
        return _Resp(self.body)


GOOD = {"mode": "live", "llm_available": True, "anthropic_endpoint": "official",
        "routes": {p: f"anthropic:{L.EVAL_MODEL}" for p in L.PURPOSES}}


def test_api_attestation_accepts_only_the_evaluated_configuration():
    assert L.attest_api(_Sess(GOOD), "http://api", L.OFFICIAL) == []
    assert L.attest_api(_Sess({**GOOD, "anthropic_endpoint": "local_mock"}), "http://api", "http://127.0.0.1:9")== []
    for bad in ({"mode": "test"}, {"llm_available": False}, {"anthropic_endpoint": "local_mock"}, {"routes": {}},
                {"routes": {**GOOD["routes"], "synthesis": "anthropic:another-model"}},
                {"routes": {**GOOD["routes"], "grader": "openai:gpt"}}):
        assert L.attest_api(_Sess({**GOOD, **bad}), "http://api", L.OFFICIAL), bad
    # a rehearsal runner must not accept an API on the official endpoint either
    assert L.attest_api(_Sess(GOOD), "http://api", "http://127.0.0.1:9")
    # the API must enforce the same global cap as the runner
    assert L.attest_api(_Sess({**GOOD, "global_cost_cap_usd": 29.5}), "http://api", L.OFFICIAL, 29.5) == []
    assert L.attest_api(_Sess({**GOOD, "global_cost_cap_usd": 100.0}), "http://api", L.OFFICIAL, 29.5)
    assert L.attest_api(_Sess({**GOOD, "global_cost_cap_usd": None}), "http://api", L.OFFICIAL, 29.5)


def test_llm_status_attests_endpoint_and_routes_without_url_or_key(monkeypatch):
    from core.config import settings
    from routes import v2_ic_reports as R

    monkeypatch.setattr(settings, "ANTHROPIC_BASE_URL", None)
    a = R._attestation()
    assert a["anthropic_endpoint"] == "official" and set(a["routes"]) == set(L.PURPOSES)
    monkeypatch.setattr(settings, "ANTHROPIC_BASE_URL", "http://127.0.0.1:8765")
    a = R._attestation()
    assert a["anthropic_endpoint"] == "local_mock" and "127.0.0.1" not in json.dumps(a)


def test_worker_ids_carry_their_endpoint_and_cap_and_the_stand_in_is_marked():
    from agent_runtime.worker import endpoint_tag, tagged_worker_id
    from scripts.local_mock_worker import STANDIN_TAG

    off = SimpleNamespace(ANTHROPIC_BASE_URL=None, LLM_GLOBAL_COST_CAP_USD=29.5)
    assert endpoint_tag(off) == "anthropic-official-cap29.50-wsnone"
    assert endpoint_tag(SimpleNamespace(ANTHROPIC_BASE_URL="http://127.0.0.1:8765", LLM_GLOBAL_COST_CAP_USD=1.9)) \
        == "anthropic-localmock-cap1.90-wsnone"
    assert endpoint_tag(SimpleNamespace(ANTHROPIC_BASE_URL=None, LLM_GLOBAL_COST_CAP_USD=None)).endswith("-capnone-wsnone")
    want = L.expected_worker_tag(L.OFFICIAL, 29.5)
    wid = tagged_worker_id(endpoint_tag(off))
    assert wid.endswith(want) and len(wid) <= 100
    assert not tagged_worker_id(STANDIN_TAG).endswith(want)
    assert not tagged_worker_id("anthropic-localmock-cap29.50-wsnone").endswith(want)
    assert not tagged_worker_id("anthropic-official-cap100.00-wsnone").endswith(want)


def _prov_db(monkeypatch, rows, actors):
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import StaticPool

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with eng.begin() as c:
        c.execute(text("CREATE TABLE llm_calls (workspace_id int, provider text, model text)"))
        c.execute(text("CREATE TABLE agent_job_events (workspace_id int, actor text)"))
        for p, m in rows:
            c.execute(text("INSERT INTO llm_calls VALUES (1, :p, :m)"), {"p": p, "m": m})
        for a in actors:
            c.execute(text("INSERT INTO agent_job_events VALUES (1, :a)"), {"a": a})
    eng.dispose = lambda: None
    monkeypatch.setattr(L, "_engine", lambda url: eng)


def test_provenance_voids_any_call_or_job_not_from_the_evaluated_model(monkeypatch):
    ok_rows = [("anthropic", L.EVAL_MODEL)] * 3
    ok_actors = ["user:1", "worker:host-1a2b3c4d-anthropic-official-cap29.50-wsnone"]
    _prov_db(monkeypatch, ok_rows, ok_actors)
    assert L.provenance("x", L.OFFICIAL, 29.5)["ok"]
    for rows, actors in ((ok_rows + [("anthropic", "red-team-model-test")], ok_actors),
                         (ok_rows + [("openai", "gpt")], ok_actors),
                         (ok_rows, ok_actors + ["worker:host-1a2b3c4d-rulebased-standin"]),
                         (ok_rows, ok_actors + ["worker:host-1a2b3c4d-anthropic-localmock-cap29.50-wsnone"]),
                         (ok_rows, ok_actors + ["worker:host-1a2b3c4d-anthropic-official-cap100.00-wsnone"]),
                         (ok_rows, ok_actors + ["worker:host-1a2b3c4d"])):          # untagged (older) worker
        _prov_db(monkeypatch, rows, actors)
        assert not L.provenance("x", L.OFFICIAL, 29.5)["ok"], (rows, actors)
    _prov_db(monkeypatch, ok_rows, ["worker:h-1-anthropic-localmock-cap1.90-wsnone"])
    assert L.provenance("x", "http://127.0.0.1:8765", 1.9)["ok"]          # the offline rehearsal's own tag
    assert not L.provenance("x", L.OFFICIAL, 1.9)["ok"]


def test_worker_and_api_carry_the_workspace_pin_fingerprint_not_the_id():
    from agent_runtime.worker import endpoint_tag
    from llm_gateway.providers.anthropic import workspace_fingerprint

    pin = workspace_fingerprint("wrkspc_eval")
    s = SimpleNamespace(ANTHROPIC_BASE_URL=None, LLM_GLOBAL_COST_CAP_USD=29.5, ANTHROPIC_EXPECTED_WORKSPACE_ID="wrkspc_eval")
    assert endpoint_tag(s) == f"anthropic-official-cap29.50-ws{pin}" and "wrkspc_eval" not in endpoint_tag(s)
    assert ("worker:h-1-" + endpoint_tag(s)).endswith(L.expected_worker_tag(L.OFFICIAL, 29.5, pin))
    assert not ("worker:h-1-anthropic-official-cap29.50-wsnone").endswith(L.expected_worker_tag(L.OFFICIAL, 29.5, pin))
    good = {**GOOD, "global_cost_cap_usd": 29.5, "anthropic_workspace_pin": pin}
    assert L.attest_api(_Sess(good), "http://api", L.OFFICIAL, 29.5, pin) == []
    assert L.attest_api(_Sess({**good, "anthropic_workspace_pin": "none"}), "http://api", L.OFFICIAL, 29.5, pin)


def _approval(tmp_path, **psl):
    rec = {"approved_by": "approver", "approved_at": "2026-12-10", "max_usd": 30, "model": L.EVAL_MODEL,
           "provider_spend_limit": {"workspace_id": "wrkspc_eval", "monthly_limit_usd": 30,
                                    "dedicated_workspace": True, "key_in_workspace": True,
                                    "verified_by": "approver", "verified_at": "2026-12-10", **psl}}
    f = tmp_path / "approval.json"
    f.write_text(json.dumps(rec))
    return f


def test_provider_side_limit_must_be_attested_or_the_run_does_not_start(tmp_path):
    ok = L._provider_limit_ok(_approval(tmp_path), "wrkspc_eval", 29.5)
    assert ok[0], ok
    assert not L._provider_limit_ok(_approval(tmp_path), None, 29.5)[0]                  # not pinned
    assert not L._provider_limit_ok(_approval(tmp_path), "wrkspc_other", 29.5)[0]         # other workspace
    for bad in ({"monthly_limit_usd": 31}, {"monthly_limit_usd": 0}, {"monthly_limit_usd": None},
                {"dedicated_workspace": False}, {"key_in_workspace": None}, {"verified_at": ""}):
        assert not L._provider_limit_ok(_approval(tmp_path, **bad), "wrkspc_eval", 29.5)[0], bad
    f = tmp_path / "plain.json"
    f.write_text(json.dumps({"approved_by": "a", "approved_at": "b", "max_usd": 30, "model": L.EVAL_MODEL}))
    assert not L._provider_limit_ok(f, "wrkspc_eval", 29.5)[0]
    assert not L._provider_limit_ok(None, "wrkspc_eval", 29.5)[0]


def test_month_boundary_hours():
    import datetime as dt
    ts = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()  # noqa: E731
    assert L._hours_to_month_end(ts(2026, 12, 31, 18)) == 6
    assert L._hours_to_month_end(ts(2026, 12, 10, 0)) == 22 * 24
    assert L._hours_to_month_end(ts(2026, 2, 28, 23, 30)) == 0.5


def test_register_marks_duplicates_and_priority_without_dropping_rows():
    base = {"case": "brightleaf", "origin": "stage run 1", "basis_or_classification": "x", "automated_flags": ""}
    claims = [{**base, "repeat": 1, "location": "memo.memo.thesis[0]", "claim": "A", "cited_evidence": "q"},
              {**base, "repeat": 2, "location": "memo.memo.thesis[0]", "claim": "A ", "cited_evidence": "q"},
              {**base, "repeat": 2, "location": "intake.profile[0]", "claim": "B", "cited_evidence": "q"},
              {**base, "repeat": 2, "location": "intake.profile[1]", "claim": "C", "cited_evidence": "q",
               "automated_flags": "no_citation"},
              {**base, "origin": "ic_report 3", "repeat": 1, "location": "valuation / Terms #0", "claim": "D",
               "cited_evidence": ""},
              {**base, "origin": "ic_report 3", "repeat": 1, "location": "company_overview / X #0", "claim": "E",
               "cited_evidence": ""}]
    rows = L.register_rows(claims)
    assert len(rows) == 6 and rows[1]["duplicate_of"] == "C0001" and not rows[0]["duplicate_of"]
    assert [r["priority"] for r in rows] == ["A", "A", "B", "A", "A", "B"]


def test_claim_register_and_recheck_sample_files(tmp_path):
    import csv
    claims = [{"case": "tarangi", "repeat": 1, "origin": "stage run 1", "location": f"memo.x[{i}]", "claim": f"c{i}",
               "basis_or_classification": "b", "cited_evidence": "q", "automated_flags": ""} for i in range(40)]
    L.claim_register(tmp_path, claims + [dict(claims[0], repeat=2)])
    reg = list(csv.DictReader(open(tmp_path / "human_review" / "claim_register.csv")))
    sample = list(csv.DictReader(open(tmp_path / "human_review" / "recheck_sample.csv")))
    assert len(reg) == 41 and reg[-1]["duplicate_of"] == "C0001"
    assert len(sample) == 4 and {r["claim_id"] for r in sample} <= {r["claim_id"] for r in reg[:40]}
    assert set(sample[0]) == {"claim_id", "material_y_n", "human_verdict", "reviewer", "rejudged_at"}
