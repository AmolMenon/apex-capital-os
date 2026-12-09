"""Risk register (analyst risks and adopted rule suggestions), deterministic red-team challenges and top questions,
risk gates on the IC recommendation, the IC review / decision workflow (four eyes, override rationale, append-only
trail) and the external-LLM deal-data guard. Synthetic, fictional data only; no network."""
from __future__ import annotations

import pytest
from sqlalchemy import text as sql

from core.config import Settings
from llm_gateway import LLMNotConfigured, LLMRequest
from llm_gateway.gateway import LLMGateway
from reports.ic import challenge as CH
from reports.ic import compose as C
from tests.conftest import TestingSessionLocal
from tests.support.llm_fakes import ScriptedProvider, text
from tests.test_ci_api import team  # noqa: F401  (fixture)

B = "/api/v2"


# =========================================================================== pure rules
def _calc(i, metric, value, period="FY25", status="valid", module="financial"):
    return {"id": f"K{i}", "origin": "calculation", "kind": "metric", "module": module, "metric": metric,
            "period": period, "value": value, "text": f"{metric} {period} computed = {value}",
            "classification": "analyst_calculation", "attributes": {"status": status}}


def test_red_team_challenges_cite_the_items_that_trigger_them():
    items = [_calc(1, "runway_months", "7.5"), _calc(2, "cm3", "-120000", "Sep-25"), _calc(3, "cac", "277.77"),
             {**_calc(4, "claimed_tam_vs_bottom_up", None, status="warning", module="market")}]
    out = {c["key"]: c for c in CH.challenges(items)}
    assert out["rt_runway"]["attributes"]["cites"] == ["K1"] and "7.5 months" in out["rt_runway"]["text"]
    assert out["rt_negative_cm3"]["attributes"]["cites"] == ["K2"]
    assert out["rt_ltv_unproven"]["attributes"]["cites"] == ["K3"]
    assert out["rt_market_overstated"]["attributes"]["cites"] == ["K4"]
    assert "rt_no_competition_view" in out                    # no competitor item in the pack
    assert all(c["classification"] == "hypothesis" and c["kind"] == "objection" for c in out.values())
    healthy = [_calc(1, "runway_months", "30"), _calc(2, "cm3", "5000"), _calc(3, "cac", "100"),
               _calc(5, "ltv_to_cac", "3.2"), {"id": "R1", "kind": "competitor", "origin": "competitor_register"}]
    assert CH.challenges(healthy) == []


def test_top_questions_rank_unmitigated_critical_risks_first_and_cap_at_five():
    risk = lambda i, impact, mit=None: {"id": f"X{i}", "origin": "risk_register", "kind": "risk",  # noqa: E731
                                        "attributes": {"title": f"risk {i}", "impact": impact, "status": "open",
                                                       "mitigation": mit}}
    items = [risk(1, "medium"), risk(2, "critical"), risk(3, "high", "board oversight"),
             {"id": "Q1", "kind": "information_request", "text": "Provide bank statements", "attributes": {"priority": "high"}},
             _calc(9, "cash_bridge", None, status="warning"), risk(4, "low"), risk(5, "low", "x"), risk(6, "medium", "y")]
    qs = CH.top_questions(items)
    assert len(qs) == 5 and [q["attributes"]["rank"] for q in qs] == [1, 2, 3, 4, 5]
    assert qs[0]["attributes"]["cites"] == ["X2"] and "mitigation" in qs[0]["text"]
    assert qs[1]["attributes"]["cites"] == ["X3"]
    assert {q["classification"] for q in qs} == {"unavailable"}


def test_top_questions_group_warnings_per_metric_and_rank_red_team_challenges():
    warn = lambda i, period: {**_calc(i, "cm2", None, period=period, status="warning"),  # noqa: E731
                              "text": f"cm2 {period} [warning: not reported for {period} and therefore not deducted: fees]"}
    items = [warn(1, "2025-04"), warn(2, "2025-05"), warn(3, "2025-06"), _calc(4, "cac", "100"),
             {**_calc(5, "claimed_tam_vs_bottom_up", None, status="warning", module="market"), "period": None}]
    for k, c in enumerate(CH.challenges(items), 1):
        items.append({"id": f"T{k}", **c})
    qs = CH.top_questions(items)
    texts = [q["text"] for q in qs]
    cm2 = [t for t in texts if t.startswith("Explain cm2")]
    assert cm2 == ["Explain cm2 (2025-04 to 2025-06, 3 period(s)): not reported and therefore not deducted: fees"]
    assert next(q for q in qs if q["text"] == cm2[0])["attributes"]["cites"] == ["K1", "K2", "K3"]
    assert texts[0] == ("How does management answer the challenge that the market size claimed in the materials is "
                        "not supported by the bottom-up estimate?")                       # high-severity challenge
    assert "How does management answer the challenge that cAC is measured but lifetime value is not?" not in texts
    assert any(t.startswith("How does management answer the challenge that CAC is measured") for t in texts)
    assert not any(t.startswith("Explain claimed_tam") for t in texts)   # the warning is asked via its challenge


def test_pack_ranks_challenges_in_top_questions():
    """The pack derives top questions after appending the red-team challenges, so a P# item can cite a T# item."""
    import inspect
    from reports.ic import pack
    src = inspect.getsource(pack)
    assert "derive(items)" in src and "CH.top_questions(items))" not in src


def test_open_register_risks_gate_the_recommendation():
    base = {"items": [{"kind": "metric", "value": "0.5", "origin": "evidence_store"}], "consumer": {"data_status": "live"},
            "memo": {"recommendation": "invest", "capped_by": [], "conditions": []}}
    reg = lambda i, impact, mit=None, status="open": {"id": f"X{i}", "kind": "risk", "origin": "risk_register",  # noqa: E731
                                                       "attributes": {"title": f"t{i}", "impact": impact,
                                                                      "mitigation": mit, "status": status}}
    assert C.recommendation(base)["category"] == "invest"
    hi = C.recommendation({**base, "items": base["items"] + [reg(1, "high")]})
    assert hi["category"] == "invest_with_conditions" and any("[X1]" in c for c in hi["conditions"])
    crit = C.recommendation({**base, "items": base["items"] + [reg(1, "critical")]})
    assert crit["category"] == "further_diligence" and any("X1" in r for r in crit["reasons"])
    mitigated = C.recommendation({**base, "items": base["items"] + [reg(1, "critical", "escrow")]})
    assert mitigated["category"] == "invest_with_conditions"
    closed = C.recommendation({**base, "items": base["items"] + [reg(1, "critical", status="accepted")]})
    assert closed["category"] == "invest"
    passed = C.recommendation({**base, "memo": {"recommendation": "pass"}, "items": base["items"] + [reg(1, "high")]})
    assert passed["category"] == "pass"                       # rules only ever lower a recommendation


# =========================================================================== external LLM guard
def test_gateway_refuses_deal_data_to_external_provider_unless_authorised():
    live = Settings(_env_file=None, APEX_LLM_MODE="live")
    p = ScriptedProvider(text("ok"), text("ok"))
    with pytest.raises(LLMNotConfigured, match="not authorised"):
        LLMGateway({"anthropic": p}, live).generate(LLMRequest(system="s", prompt="deal data"))
    assert p.calls == []                                       # nothing reached the provider
    assert LLMGateway({"anthropic": p}, live, carries_deal_data=False).generate(
        LLMRequest(system="s", prompt="2+3")).data == "ok"
    authorised = Settings(_env_file=None, APEX_LLM_MODE="live", APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED=True)
    # authorised deal data still needs a workspace budget and a usage ledger bound to the call (fail closed)
    with pytest.raises(LLMNotConfigured, match="budget"):
        LLMGateway({"anthropic": p}, authorised).generate(LLMRequest(system="s", prompt="x"))
    rows, held = [], []

    class Budget:
        def reserve(self, tokens, cost):
            held.append(tokens)
            return len(held)

        def settle(self, r, tokens, cost):
            pass

        def release(self, r):
            pass

    assert LLMGateway({"anthropic": p}, authorised).generate(
        LLMRequest(system="s", prompt="x"), recorder=rows.append, budget=Budget()).data == "ok"
    assert held and rows                                     # reserved before the call, and recorded


def test_ic_report_llm_generation_refused_without_authorisation(client, team, monkeypatch):  # noqa: F811
    from core.config import settings

    H, _ = team
    did = _deal(client, H["Analyst"])
    monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
    r = client.post(f"{B}/decisions/{did}/ic-reports", headers=H["Analyst"], json={"generator": "llm"})
    assert r.status_code == 403 and r.json()["code"] == "EXTERNAL_LLM_NOT_AUTHORISED"
    assert client.get(f"{B}/ic-reports/llm-status", headers=H["Analyst"]).json()["external_deal_data_authorised"] is False


# =========================================================================== risk register API
def _deal(client, h):
    r = client.post(f"{B}/deals", headers=h, json={"company_name": "Synthetic Risk Co", "business_model": "d2c_brand"})
    assert r.status_code == 201, r.text
    return r.json()["decision_id"]


def test_risk_register_crud_rules_and_access(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    reg = client.get(f"{B}/decisions/{did}/risks", headers=H["Viewer"]).json()
    rules = {s["rule"]: s for s in reg["suggestions"]}
    assert {"market_unsized", "competition_unassessed"} <= set(rules) and not rules["market_unsized"]["adopted"]
    assert client.get(f"{B}/decisions/{did}/risks", headers=H["Outsider"]).status_code == 404
    body = {"title": "Founder concentration", "category": "team", "likelihood": "medium", "impact": "high"}
    assert client.post(f"{B}/decisions/{did}/risks", headers=H["Viewer"], json=body).status_code == 403
    for bad, code in (({**body, "category": "vibes"}, "INVALID_CATEGORY"), ({**body, "impact": "huge"}, "INVALID_IMPACT"),
                      ({"category": "team", "likelihood": "low", "impact": "low"}, "TITLE_REQUIRED"),
                      ({**body, "evidence": [{"x": 1}]}, "INVALID_EVIDENCE")):
        resp = client.post(f"{B}/decisions/{did}/risks", headers=H["Analyst"], json=bad)
        assert resp.status_code == 422 and resp.json()["code"] == code, (bad, resp.text)
    r = client.post(f"{B}/decisions/{did}/risks", headers=H["Analyst"], json=body)
    assert r.status_code == 201, r.text
    risk = r.json()
    assert risk["rating"] == 6 and risk["origin"] == "analyst" and risk["status"] == "open"

    ad = client.post(f"{B}/decisions/{did}/risks/adopt", headers=H["Analyst"], json={"rule": "market_unsized"})
    assert ad.status_code == 201 and ad.json()["origin"] == "engine_rule" and ad.json()["risk_key"] == "rule:market_unsized"
    again = client.post(f"{B}/decisions/{did}/risks/adopt", headers=H["Analyst"], json={"rule": "market_unsized"})
    assert again.status_code == 409
    assert client.post(f"{B}/decisions/{did}/risks/adopt", headers=H["Analyst"],
                       json={"rule": "runway_short"}).status_code == 404   # the rule does not flag this deal

    st = client.post(f"{B}/risks/{risk['id']}/status", headers=H["Analyst"], json={"status": "mitigating"})
    assert st.status_code == 422 and st.json()["code"] == "MITIGATION_REQUIRED"
    up = client.patch(f"{B}/risks/{risk['id']}", headers=H["Partner"],
                      json={"mitigation": "Hire a COO before close", "expected_version": 1})
    assert up.status_code == 200 and up.json()["version_no"] == 2
    stale = client.patch(f"{B}/risks/{risk['id']}", headers=H["Analyst"], json={"impact": "low", "expected_version": 1})
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    assert client.post(f"{B}/risks/{risk['id']}/status", headers=H["Analyst"], json={"status": "mitigating"}).status_code == 200
    assert client.post(f"{B}/risks/{risk['id']}/status", headers=H["Analyst"],
                       json={"status": "closed"}).json()["code"] == "REASON_REQUIRED"
    closed = client.post(f"{B}/risks/{risk['id']}/status", headers=H["Analyst"],
                         json={"status": "closed", "reason": "COO hired (offer letter in data room)"})
    assert closed.status_code == 200 and closed.json()["status"] == "closed"

    reg = client.get(f"{B}/decisions/{did}/risks", headers=H["Viewer"]).json()
    assert reg["summary"]["open"] == 1 and len(reg["items"]) == 2
    assert next(s for s in reg["suggestions"] if s["rule"] == "market_unsized")["adopted"] is True
    assert len(client.get(f"{B}/decisions/{did}/risks?include_closed=false", headers=H["Viewer"]).json()["items"]) == 1
    kinds = {a["kind"] for a in client.get(f"{B}/decisions/{did}/activity", headers=H["Viewer"]).json()["items"]}
    assert {"risk_added", "risk_updated", "risk_status"} <= kinds
    s = TestingSessionLocal()
    try:
        with pytest.raises(Exception):
            s.execute(sql("DELETE FROM deal_risks"))
            s.commit()
    finally:
        s.rollback()
        s.close()


# =========================================================================== IC review workflow API
def _report(client, h, did):
    r = client.post(f"{B}/decisions/{did}/ic-reports", headers=h, json={"generator": "evidence_only"})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def test_ic_review_four_eyes_override_and_append_only_trail(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    client.post(f"{B}/decisions/{did}/risks", headers=H["Analyst"],
                json={"title": "Runway under six months", "category": "financial", "likelihood": "high",
                      "impact": "critical"})
    rid = _report(client, H["Analyst"], did)
    md = client.get(f"{B}/ic-reports/{rid}/export?format=markdown", headers=H["Analyst"]).content.decode()
    assert "Runway under six months" in md and "[X1]" in md and "[P1]" in md    # register and top questions cited
    rv = lambda h, **b: client.post(f"{B}/ic-reports/{rid}/review", headers=h, json=b)  # noqa: E731
    assert client.get(f"{B}/ic-reports/{rid}/review", headers=H["Viewer"]).json()["state"] == "draft"
    assert rv(H["Viewer"], action="comment", rationale="hi").status_code == 403
    assert rv(H["Partner"], action="approved").json()["code"] == "INVALID_TRANSITION"
    assert rv(H["Analyst"], action="submitted").status_code == 201
    assert rv(H["Analyst"], action="approved").json()["code"] == "APPROVER_REQUIRED"
    assert rv(H["Partner"], action="changes_requested").json()["code"] == "RATIONALE_REQUIRED"
    assert rv(H["Partner"], action="changes_requested", rationale="Add the cohort analysis").status_code == 201
    assert rv(H["Analyst"], action="submitted").status_code == 201
    assert rv(H["Partner"], action="decision_recorded", decision="pass", rationale="x").json()["code"] == \
        "INVALID_TRANSITION"
    assert rv(H["Partner"], action="approved", decision="invest").json()["code"] == "DECISION_NOT_ALLOWED"
    assert rv(H["Partner"], action="approved").status_code == 201
    assert rv(H["Partner"], action="decision_recorded", decision="invest_with_conditions",
              rationale="Strong team").json()["code"] == "CONDITIONS_REQUIRED"
    short = rv(H["Partner"], action="decision_recorded", decision="pass", rationale="Too early")
    assert short.status_code == 422 and short.json()["code"] == "OVERRIDE_RATIONALE_REQUIRED"
    ok = rv(H["Partner"], action="decision_recorded", decision="pass",
            rationale="Runway under six months with no bridge commitment; revisit after the next quarter's numbers.")
    assert ok.status_code == 201, ok.text
    v = ok.json()
    assert v["state"] == "decided" and v["recommendation"] == "further_diligence"
    assert v["decision"]["decision"] == "pass" and v["decision"]["overrides_recommendation"] is True
    assert v["decision"]["role"] == "Partner"
    assert [t["action"] for t in v["trail"]] == ["submitted", "changes_requested", "submitted", "approved",
                                                "decision_recorded"]
    assert rv(H["Partner"], action="decision_recorded", decision="pass", rationale="y" * 60).status_code == 409
    assert rv(H["Principal"], action="comment", rationale="Noted for the portfolio review").status_code == 201
    kinds = {a["kind"] for a in client.get(f"{B}/decisions/{did}/activity", headers=H["Viewer"]).json()["items"]}
    assert {"ic_submitted", "ic_approved", "ic_decision_recorded"} <= kinds
    s = TestingSessionLocal()
    try:
        with pytest.raises(Exception):
            s.execute(sql("UPDATE ic_report_reviews SET decision = 'invest'"))
            s.commit()
    finally:
        s.rollback()
        s.close()

    # four eyes: a Partner cannot approve what they submitted; another Partner can
    rid2 = _report(client, H["Partner"], did)
    rv2 = lambda h, **b: client.post(f"{B}/ic-reports/{rid2}/review", headers=h, json=b)  # noqa: E731
    assert rv2(H["Partner"], action="submitted").status_code == 201
    assert rv2(H["Partner"], action="approved").json()["code"] == "FOUR_EYES"
    assert rv2(H["Partner2"], action="approved").status_code == 201
    assert client.get(f"{B}/ic-reports/{rid2}/review", headers=H["Outsider"]).status_code == 404

    # while a version is under IC review (submitted or approved), no new version is generated: it would hide the
    # review. Once the decision is recorded, a new version is allowed.
    busy = client.post(f"{B}/decisions/{did}/ic-reports", headers=H["Analyst"], json={"generator": "evidence_only"})
    assert busy.status_code == 409 and busy.json()["code"] == "REVIEW_IN_PROGRESS", busy.text
    assert rv2(H["Partner2"], action="decision_recorded", decision="further_diligence",
               rationale="Agree: the runway risk needs answers first").status_code == 201

    # only the latest version can be submitted: a superseded draft would be a submission no reviewer is shown
    rid3 = _report(client, H["Analyst"], did)
    rid4 = _report(client, H["Analyst"], did)
    old = client.post(f"{B}/ic-reports/{rid3}/review", headers=H["Analyst"], json={"action": "submitted"})
    assert old.status_code == 409 and old.json()["code"] == "SUPERSEDED", old.text
    assert client.get(f"{B}/ic-reports/{rid3}/review", headers=H["Analyst"]).json()["state"] == "draft"
    assert client.post(f"{B}/ic-reports/{rid4}/review", headers=H["Analyst"],
                       json={"action": "submitted"}).status_code == 201
    again = client.post(f"{B}/decisions/{did}/ic-reports", headers=H["Analyst"], json={"generator": "evidence_only"})
    assert again.status_code == 409 and "v4 is submitted" in again.json()["title"], \
        again.text


# =========================================================================== durable generation
def test_ic_report_generation_runs_as_a_durable_agent_job(clean_db):
    from agent_runtime.agent import default_registry
    from agent_runtime.service import JobService
    from agent_runtime.worker import Worker
    from db import models as m
    from reports.ic import service as S
    from tests.test_diligence_workflow import make_tenant

    s = TestingSessionLocal()
    try:
        t = make_tenant(s, "icjob")
        s.commit()
        r = S.create(s, t.ws, t.decision, t.user.id, "evidence_only")
        assert r.status == "generating"
        job = JobService(s).enqueue(t.user, "ic_report_generation", {"report_id": r.public_id},
                                    decision_id=t.decision)
        assert Worker(TestingSessionLocal, None, registry=default_registry(), worker_id="ic").run_until_idle(5) == 1
        s.expire_all()
        assert s.get(m.AgentJob, job.id).status == "succeeded"
        r = s.get(m.ICReport, r.id)
        assert r.status == "complete" and len(S.current_sections(s, r)) == 22
        # a report of another decision cannot be generated through this decision's job
        t2 = make_tenant(s, "icjob2")
        s.commit()
        other = S.create(s, t2.ws, t2.decision, t2.user.id, "evidence_only")
        bad = JobService(s).enqueue(t.user, "ic_report_generation", {"report_id": other.public_id},
                                    decision_id=t.decision)
        Worker(TestingSessionLocal, None, registry=default_registry(), worker_id="ic2").run_until_idle(5)
        s.expire_all()
        assert s.get(m.AgentJob, bad.id).status in ("failed", "queued")
        assert s.get(m.ICReport, other.id).status in ("generating", "failed")
        assert not S.current_sections(s, s.get(m.ICReport, other.id))
    finally:
        s.close()
