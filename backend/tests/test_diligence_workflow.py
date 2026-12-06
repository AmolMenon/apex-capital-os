"""Phase 4 diligence workflow end to end on PostgreSQL as apex_app: synthetic
consumer data room -> document intelligence -> ten-stage workflow on the durable
job queue (real LLM gateway, rule-based test model, ledger, budgets) -> validated
stage outputs -> IC memo. Also: anti-fabrication gates, contradictions, gaps,
independent red team, recommendation limits, checkpoint resume, tenancy, API."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.pool import NullPool

import db.models as m
from agent_runtime.agent import default_registry
from agent_runtime.worker import Worker
from core.config import settings
from diligence import store
from diligence.playbook import STAGE_ORDER
from docintel.service import DocumentService
from tests.conftest import TestingSessionLocal
from tests.support import database as testdb
from tests.support import synthetic_dataroom as DR
from tests.support.diligence_fakes import GRADER_MODEL, RuleBasedAnalyst, analyst_gateway

gateway = analyst_gateway


def make_tenant(s, tag):
    ws = m.Workspace(name=f"Synthetic Fund {tag}")
    u = m.User(email=f"dil-{tag}@example.test", name=tag, hashed_password="x", role="Analyst", is_active=True)
    subj = m.DecisionSubject(name=f"Brightleaf {tag}")
    s.add_all([ws, u, subj]); s.flush()
    s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Admin"))
    d = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"Brightleaf Series A {tag}")
    s.add(d); s.flush()
    return SimpleNamespace(ws=ws.id, user=SimpleNamespace(id=u.id), decision=d.id)


@pytest.fixture
def deal(clean_db):
    s = TestingSessionLocal()
    a, b = make_tenant(s, "a"), make_tenant(s, "b")
    s.commit(); s.close()
    for name, data in DR.files():
        s = TestingSessionLocal()
        v = DocumentService(s).ingest(a.user, a.decision, name, data)
        assert v.status == "ready", (name, v.error_code)
        s.close()
    return SimpleNamespace(a=a, b=b)


def start(t):
    s = TestingSessionLocal()
    run = store.create_run(s, t.user, t.decision, t.ws, "consumer")
    pid = run.public_id
    s.close()
    return pid


def work(gw, limit=5):
    return Worker(TestingSessionLocal, gw, registry=default_registry(), worker_id="dil").run_until_idle(limit)


def outputs(run_id):
    s = TestingSessionLocal()
    run = store.get_run(s, run_id)
    rows = {r.stage: r.output for r in store.stage_rows(s, run)}
    status = (run.status, run.recommendation, run.error_code)
    s.close()
    return rows, status


@pytest.fixture
def completed(deal):
    gw, provider = gateway()
    run_id = start(deal.a)
    work(gw)
    rows, status = outputs(run_id)
    return SimpleNamespace(run_id=run_id, rows=rows, status=status, provider=provider, deal=deal)


# --------------------------------------------------------------------------- end to end
def test_workflow_completes_all_ten_stages(completed):
    assert list(completed.rows) == list(STAGE_ORDER)
    # cash balance is missing from the synthetic data room: a blocking, decision-critical gap
    assert completed.status == ("succeeded", "further_diligence", None)
    assert [c[0] for c in completed.provider.calls] == list(STAGE_ORDER)


@pytest.fixture
def session():
    s = TestingSessionLocal()
    yield s
    s.close()   # never leave a transaction open (it would block the next test's TRUNCATE)


def test_every_statement_is_labelled_and_every_citation_verifies(completed, session):
    s = session
    from docintel import retrieval

    labels = {"evidence", "management_claim", "inference", "unverified", "unavailable"}
    checked = 0
    for out in completed.rows.values():
        for f in out["findings"]:
            st = f["statement"]
            assert st["basis"] in labels
            if st["basis"] in ("evidence", "management_claim"):
                assert st["evidence"], f["id"]
            for q in st["evidence"]:
                assert retrieval.verify_quote(s, workspace_id=completed.deal.a.ws,
                                              decision_id=completed.deal.a.decision,
                                              segment_id=q["segment_id"], quote=q["quote"])
                checked += 1
            if st["basis"] == "evidence":   # a fact needs a data-room record, not only the deck
                assert any(out["sources"][str(q["segment_id"])]["source_class"] == "data_room"
                           for q in st["evidence"])
        for c in out["citations"]:      # every citation anywhere in the stage output
            sid = int(c["source_id"].split(":")[1])
            assert c["verified"] and str(sid) in out["sources"]
            assert retrieval.verify_quote(s, workspace_id=completed.deal.a.ws, decision_id=completed.deal.a.decision,
                                          segment_id=sid, quote=c["quote"])
            checked += 1
    assert checked >= 50


def test_fabrications_are_removed_or_relabelled(completed):
    r = completed.rows
    intake_figs = {(f["metric"], f["period"]) for f in r["intake"]["figures"]}
    assert ("revenue", "FY2023") not in intake_figs and ("round_size", "SERIESA") in intake_figs
    assert r["intake"]["validation"]["reasons"]["figure_value_not_in_quote"] == 1
    assert "SOM" not in {s["kind"] for s in r["market"]["market_sizes"]}          # unsourced market size dropped
    assert all("12%" not in f["statement"]["text"] for f in r["market"]["findings"])   # unsourced growth rejected
    assert r["market"]["validation"]["reasons"]["unsupported_numbers"] >= 1
    assert {c["name"] for c in r["competition"]["competitors"]} == {"Oatful", "Crunchwell"}   # no SnackCo
    assert all(x["target_id"] != "FIN-F99" for x in r["red_team"]["objections"])
    bad_cite = [x for x in r["red_team"]["objections"] if x["objection"]["text"].startswith("Survey sample")]
    assert bad_cite and bad_cite[0]["objection"]["basis"] == "unverified"
    assert not any(x["title"] == "Labelling regulation" for x in r["risks"]["risks"])


def test_market_sizes_are_sourced_and_labelled(completed):
    sizes = {(s["kind"], s["value"]): s for s in completed.rows["market"]["market_sizes"]}
    assert sizes[("TAM", 38e9)]["basis"] == "management_claim"
    assert sizes[("SAM", 6.5e9)]["source_type"] == "management_estimate"
    assert sizes[("SAM", 5.1e9)]["source_type"] == "third_party" and sizes[("SAM", 5.1e9)]["basis"] == "evidence"
    assert not [g for g in completed.rows["market"]["gaps"] if g["id"].endswith("-tam")]


def test_financial_metrics_are_deterministic_and_traceable(completed):
    metrics = {mt["id"]: mt for mt in completed.rows["financial"]["metrics"]}
    figs = {f["id"]: f for o in completed.rows.values() for f in o["figures"]}
    expect = {"M-gross_margin-FY2025": "0.4500", "M-revenue_growth-FY2025": "1.4000", "M-cac-FY2025": "30.00",
              "M-aov-FY2025": "30.00", "M-contribution_margin-FY2025": "-0.0300",
              "M-repeat_rate-FY2025": "0.3100", "M-period_gp_per_customer_to_cac-FY2025": "0.93"}
    for mid, value in expect.items():
        assert metrics[mid]["status"] == "computed" and metrics[mid]["value"] == value, mid
        for fid in metrics[mid]["inputs"]:
            assert figs[fid]["source_class"] == "data_room"   # records beat the deck
    assert "M-runway_months-LATEST" not in metrics           # no cash data: never estimated
    gaps = {g["id"]: g for g in completed.rows["financial"]["gaps"]}
    assert gaps["GAP-financial-cash"]["critical"]


def test_contradictions_are_detected_deterministically_and_by_analysis(completed):
    r = completed.rows
    det = [c for o in r.values() for c in o["contradictions"] if c["origin"] == "deterministic"]
    descs = " ".join(c["description"] for c in det)
    assert "revenue for FY2025" in descs and "active_customers for FY2025" in descs
    analysis = [c for o in r.values() for c in o["contradictions"] if c["origin"] == "analysis"]
    assert len(analysis) >= 2 and all(len(c["evidence"]) >= 2 for c in analysis)


def test_risks_are_evidence_backed_and_cover_open_issues(completed):
    risks = completed.rows["risks"]["risks"]
    for r in risks:
        assert r["description"]["evidence"] or r["linked_ids"], r["id"]
    det = [r for r in risks if r["origin"] == "deterministic"]
    assert any("GAP-financial-cash" in r["linked_ids"] for r in det)


def test_red_team_is_independent_and_challenges_the_analysis(completed):
    calls = dict(completed.provider.calls)
    assert calls["red_team"] == GRADER_MODEL and calls["financial"] != GRADER_MODEL   # separate model route
    objs = completed.rows["red_team"]["objections"]
    assert {o["origin"] for o in objs} == {"red_team_model", "deterministic"}
    assert any(o["target_id"] == "M-period_gp_per_customer_to_cac-FY2025" and o["severity"] == "high" for o in objs)
    assert any(o["target_id"] == "GAP-financial-cash" for o in objs)
    s = TestingSessionLocal()
    purposes = {c.purpose for c in s.query(m.LLMCall).all()}
    s.close()
    assert {"grader", "synthesis", "reasoning", "extraction"} <= purposes


def test_memo_separates_facts_claims_inferences_risks_and_judgement(completed):
    memo = completed.rows["memo"]["memo"]
    md = completed.rows["memo"]["memo_markdown"]
    assert memo["model_recommendation"] == "invest" and memo["recommendation"] == "further_diligence"
    reasons = " ".join(memo["recommendation_capped_by"])
    assert "Decision-critical information missing: Current cash balance" in reasons   # plain language
    assert "Deal-breaker check not possible" in reasons                 # runway check could not be run
    assert memo["conviction"] == "low" and memo["model_conviction"] == "medium"
    assert any(c.startswith("Reconcile the conflicting figures") and "revenue" in c for c in memo["conditions"])
    assert "It is limited by the decision gates" in md
    stances = {r["stance"] for r in memo["responses"]}
    assert "accept" in stances and "rebut" in stances
    ltv = [r for r in memo["responses"] if r["response"]["text"].startswith("Retention will improve")]
    assert ltv and ltv[0]["stance"] == "open"          # an unsupported rebuttal does not close an objection
    for heading in ("Recommendation and investment judgement", "Facts (verified in data-room records)",
                    "Management claims", "Assumptions and inferences", "Key metrics", "Contradictions",
                    "Risk register", "Red-team objections and responses", "Information gaps", "Sources"):
        assert heading in md
    assert "*(Fact)*" in md and "*(Management claim)*" in md and "*(Inference)*" in md
    assert "Brightleaf_financials_FY2024_FY2025.xlsx" in md and "sha256" in md
    for fabricated in ("SnackCo", "12% annually", "900,000"):
        assert fabricated not in md


# --------------------------------------------------------------------------- durability, budgets, tenancy
def test_failed_run_resumes_from_its_last_checkpoint(deal, monkeypatch):
    gw, provider = gateway()
    original = RuleBasedAnalyst._financial

    def outage(self):
        from llm_gateway.errors import LLMInvalidRequest

        raise LLMInvalidRequest("provider rejected the request", provider=self.name)

    monkeypatch.setattr(RuleBasedAnalyst, "_financial", outage)
    run_id = start(deal.a)
    work(gw)
    rows, status = outputs(run_id)
    assert status[0] == "failed" and status[2] and list(rows) == list(STAGE_ORDER[:5])

    monkeypatch.setattr(RuleBasedAnalyst, "_financial", original)
    s = TestingSessionLocal()
    store.resume_run(s, deal.a.user, store.get_run(s, run_id))
    s.close()
    provider.calls.clear()
    work(gw)
    rows, status = outputs(run_id)
    assert status[0] == "succeeded" and list(rows) == list(STAGE_ORDER)
    assert [c[0] for c in provider.calls] == list(STAGE_ORDER[5:])    # completed stages were not re-run


def test_budget_exhaustion_stops_the_run_cleanly(deal):
    eng = create_engine(testdb.owner_url(), poolclass=NullPool)
    with eng.begin() as c:
        c.execute(text("INSERT INTO workspace_budgets (workspace_id, monthly_token_limit, updated_at) "
                       "VALUES (:w, 3000, now())"), {"w": deal.a.ws})
    eng.dispose()
    gw, _ = gateway()
    run_id = start(deal.a)
    work(gw)
    rows, status = outputs(run_id)
    assert status[0] == "failed" and status[2] == "LLM_BUDGET_EXCEEDED"
    assert len(rows) < len(STAGE_ORDER)


def test_runs_and_tools_are_tenant_scoped(deal):
    run_id = start(deal.a)
    s = TestingSessionLocal()
    with pytest.raises(store.RunNotFound):
        store.get_run(s, run_id, workspace_id=deal.b.ws)
    s.close()
    from agent_runtime.service import JobService

    s = TestingSessionLocal()
    job = JobService(s).enqueue(deal.b.user, "diligence_intake", {"run_id": run_id}, decision_id=deal.b.decision)
    jid = job.public_id
    s.close()
    gw, _ = gateway()
    work(gw, limit=10)
    s = TestingSessionLocal()
    j = s.query(m.AgentJob).filter_by(public_id=jid).one()
    assert (j.status, j.error_code) == ("failed", "TOOL_ERROR")   # b cannot read a's run
    s.close()


def test_standalone_specialist_uses_only_its_own_decision(deal):
    from agent_runtime.service import JobService

    s = TestingSessionLocal()
    jid = JobService(s).enqueue(deal.b.user, "diligence_market", {}, decision_id=deal.b.decision).public_id
    s.close()
    gw, _ = gateway()
    work(gw)
    s = TestingSessionLocal()
    j = s.query(m.AgentJob).filter_by(public_id=jid).one()
    out = json.loads(j.result_json)
    s.close()
    assert j.status == "succeeded" and out["sources"] == {} and out["market_sizes"] == []   # b has no documents
    assert any(g["id"] == "GAP-market-tam" for g in out["gaps"])


@pytest.mark.parametrize("sql", ["UPDATE diligence_stage_results SET output = '{}'",
                                 "DELETE FROM diligence_stage_results", "DELETE FROM diligence_runs"])
def test_stage_results_are_an_insert_only_record(completed, sql):
    eng = create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool)
    try:
        with pytest.raises(ProgrammingError, match="permission denied"):
            with eng.begin() as c:
                c.execute(text(sql))
    finally:
        eng.dispose()
    eng = create_engine(testdb.owner_url(), poolclass=NullPool)
    try:
        if sql.startswith("UPDATE"):
            with pytest.raises(IntegrityError, match="immutable"):
                with eng.begin() as c:
                    c.execute(text(sql))
    finally:
        eng.dispose()


def test_document_content_and_quotes_stay_out_of_logs(deal, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    gw, _ = gateway()
    run_id = start(deal.a)
    work(gw)
    assert outputs(run_id)[1][0] == "succeeded"
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in ("PackRight", "Northfield", "1260000", "crumbled", "Maya Chen"):
        assert secret not in logged


# --------------------------------------------------------------------------- API
@pytest.fixture
def api(client, monkeypatch, clean_db):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)

    def tenant(name):
        email = f"{name}@example.test"
        client.post("/api/v1/auth/register", json={"email": email, "password": "pw-Dil-12345", "name": name})
        tok = client.post("/api/v1/auth/login", data={"username": email, "password": "pw-Dil-12345"}).json()
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        did = client.post("/api/v1/decisions/", json={"title": f"Deal {name}"}, headers=h).json()["id"]
        return h, did

    return tenant


def test_api_runs_the_workflow_and_serves_the_memo(client, api):
    h, did = api("dil-api-a")
    hb, _ = api("dil-api-b")
    for name, data in DR.files():
        r = client.post(f"/api/v2/decisions/{did}/documents", headers=h,
                        files={"file": (name, data, "application/octet-stream")})
        assert r.status_code == 201, r.text
    assert client.get("/api/v2/diligence/playbooks", headers=h).json()["items"][0]["id"] == "consumer"
    r = client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=h, json={"playbook": "consumer"})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    run_id = r.json()["id"]
    assert client.get(f"/api/v2/diligence-runs/{run_id}/memo", headers=h).status_code == 409
    assert client.get(f"/api/v2/diligence-runs/{run_id}", headers=hb).status_code == 404
    assert client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=hb, json={}).status_code == 404
    bad = client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=h, json={"playbook": "fintech"})
    assert bad.status_code == 422 and bad.json()["code"] == "UNKNOWN_PLAYBOOK"
    r = client.post(f"/api/v2/decisions/{did}/jobs", headers=h,
                    json={"agent": "diligence_workflow", "input": {"run_id": run_id}})
    assert r.json()["code"] == "UNKNOWN_AGENT"       # the workflow is started only through this API

    gw, _ = gateway()
    work(gw)
    view = client.get(f"/api/v2/diligence-runs/{run_id}", headers=h).json()
    assert view["status"] == "succeeded" and all(st["status"] == "completed" for st in view["stages"])
    assert view["recommendation"] == "further_diligence"
    fin = client.get(f"/api/v2/diligence-runs/{run_id}/stages/financial", headers=h).json()
    assert any(mt["name"] == "gross_margin" for mt in fin["metrics"])
    md = client.get(f"/api/v2/diligence-runs/{run_id}/memo?format=markdown", headers=h)
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert md.text.startswith("# Investment Committee Memo: Brightleaf Oat Co.")
    assert client.post(f"/api/v2/diligence-runs/{run_id}/resume", headers=h).status_code == 409
    assert len(client.get(f"/api/v2/decisions/{did}/diligence-runs", headers=h).json()) == 1


def test_api_cancel_marks_the_run_cancelled(client, api):
    h, did = api("dil-api-c")
    run_id = client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=h, json={}).json()["id"]
    r = client.post(f"/api/v2/diligence-runs/{run_id}/cancel", headers=h)
    assert r.status_code == 202 and r.json()["status"] == "cancelled"
    assert client.post(f"/api/v2/diligence-runs/{run_id}/resume", headers=h).status_code == 202
