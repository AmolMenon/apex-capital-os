"""M6: five specialists (Deal, Financial, Market Intelligence, Consumer Intelligence, Investment Analyst). Synthetic
data room, scripted test model; no live model calls.

Mock evaluation per specialist: each report validates against its schema, every citation resolves to a stored
segment whose text contains the quote, every item has a confidence grade with its reason, and the review points the
synthetic case is built to raise are raised (the deck's overstated revenue, the missing cash balance, management's
market sizes, the absence of consumer evidence). The Investment Analyst synthesises the other four and inherits their
critical points. Review points are resolved with a reason (append-only). The agent loop is bounded: a job that
reaches its tool-call cap ends cleanly, keeps its checkpoints and is not retried; tool calls are logged without
argument values.
"""
import json

import pytest

import db.models as m
from agent_runtime.agents.diligence import DiligenceWorkflowAgent
from agent_runtime.service import JobService
from diligence import store
from specialists import build as SB
from specialists import service as SP
from specialists.schemas import SpecialistReport
from tests.conftest import TestingSessionLocal
from tests.test_diligence_workflow import completed, deal, gateway, start, work  # noqa: F401  (fixtures)

B = "/api/v2"


def _reports(run_id):
    s = TestingSessionLocal()
    try:
        return SP.reports(s, store.get_run(s, run_id))
    finally:
        s.close()


def _points(rep, rule):
    return [p for p in rep.review_points if p.rule == rule]


# ------------------------------------------------------------------ mock evaluation per specialist
def test_every_report_is_schema_valid_cited_and_graded(completed):  # noqa: F811
    reps = _reports(completed.run_id)
    assert list(reps) == list(SB.ORDER)
    s = TestingSessionLocal()
    try:
        checked = 0
        for key, rep in reps.items():
            SpecialistReport.model_validate(rep.model_dump(mode="json"))       # round-trips the schema
            assert rep.title == SB.CATALOG[key]["title"] and rep.run_id == completed.run_id
            for it in rep.items:
                assert it.confidence in ("high", "medium", "low", "none") and it.confidence_reason
                for c in it.citations:
                    seg = s.get(m.DocSegment, c.segment_id)
                    assert seg is not None and " ".join(c.quote.split()) in " ".join(seg.text.split()), (key, it.id)
                    checked += 1
                if it.basis == "management_claim":
                    assert it.confidence == "low"      # self-reported is never graded above low
                if it.basis == "unavailable":
                    assert it.confidence == "none"
            assert rep.confidence and sum(rep.confidence.values()) == len(rep.items)
            assert all(p.reason and p.key for p in rep.review_points)
        assert checked > 20
    finally:
        s.close()


def test_deal_specialist(completed):  # noqa: F811
    rep = _reports(completed.run_id)["deal"]
    assert rep.status == "complete" and rep.stages_used == ["intake", "founders"]
    people = [i for i in rep.items if i.kind == "person"]
    assert {i.text.split(" (")[0] for i in people} == {"Maya Chen", "Daniel Okafor"}
    assert all(i.citations for i in people)
    # the deck's profile is the company's own account: low confidence, not a fact
    assert all(i.confidence == "low" for i in rep.items if i.kind == "profile" and i.basis == "management_claim")


def test_financial_specialist(completed):  # noqa: F811
    rep = _reports(completed.run_id)["financial"]
    assert rep.stages_used == ["business_model", "commercial", "financial"]
    contra = " ".join(p.reason for p in _points(rep, "contradiction"))
    assert "revenue for FY2025" in contra and "active_customers" in contra
    assert [p.severity for p in _points(rep, "critical_gap")] == ["critical"]
    assert "cash" in _points(rep, "critical_gap")[0].reason.lower()
    figs = {i.id: i for i in rep.items if i.kind == "figure"}
    assert any(i.confidence == "high" for i in figs.values()) and any(i.confidence == "low" for i in figs.values())
    # a computed metric is never graded above its weakest input
    for mt in (i for i in rep.items if i.kind == "metric" and i.basis == "calculation"):
        ins = [figs[x].confidence for x in mt.derived_from if x in figs]
        if ins:
            assert SB.RANK[mt.confidence] <= min(SB.RANK[c] for c in ins), mt.id
    assert rep.overall_confidence != "high"       # a critical open point caps the overall grade


def test_market_specialist(completed):  # noqa: F811
    rep = _reports(completed.run_id)["market"]
    sizes = [i for i in rep.items if i.kind == "market_size"]
    assert {i.confidence for i in sizes} == {"medium", "low"}          # third-party vs management
    assert len(_points(rep, "management_market_size")) == 2            # deck TAM and SAM
    assert any("$5.1B" in p.reason or "5.1" in p.reason for p in _points(rep, "contradiction"))
    assert [i for i in rep.items if i.kind == "competitor"]


def test_consumer_specialist_without_and_with_evidence(completed):  # noqa: F811
    rep = _reports(completed.run_id)["consumer"]
    assert rep.status == "unavailable" and rep.items == []
    assert [p.severity for p in _points(rep, "no_consumer_evidence")] == ["high"]
    snap = {"insights": {"sample": {"analysed_items": 12}}, "evidence_document_id": "x",
            "risks": [{"code": "ci_negative_sentiment", "title": "Negative consumer sentiment",
                       "text": "40% of 12 analysed public consumer items are negative (rule-based).",
                       "quotes": [{"segment_id": 1, "quote": "stale and too sweet"}]}],
            "risks_without_citable_quotes": ["ci_switching"], "coverage_gaps": ["reddit: not collected"]}
    rep = SB._consumer("r", snap)
    assert rep.status == "complete"
    sig = [i for i in rep.items if i.kind == "consumer_signal"]
    assert sig and all(i.confidence == "low" and i.citations for i in sig)
    assert _points(rep, "consumer_sample_small") and _points(rep, "consumer_signal_uncited")
    # evidence that raised no risk signal is still graded (low), not reported as "none"
    quiet = SB._consumer("r", {"insights": {"sample": {"analysed_items": 40}}, "risks": [],
                               "coverage_gaps": ["reddit: not collected"]})
    assert quiet.overall_confidence == "low" and not _points(quiet, "consumer_sample_small")
    assert next(i for i in quiet.items if i.id == "consumer:sample").text.startswith("40 public consumer items")


def test_investment_analyst_synthesises_the_others(completed):  # noqa: F811
    reps = _reports(completed.run_id)
    inv = reps["investment"]
    assert [i.specialist for i in inv.inputs] == ["deal", "financial", "market", "consumer"]
    rec = next(i for i in inv.items if i.kind == "recommendation")
    assert "further diligence" in rec.text and rec.confidence in ("medium", "low")
    inherited = [p for p in inv.review_points if p.inherited_from]
    assert any(p.inherited_from == "financial" and p.rule == "critical_gap" for p in inherited)
    assert _points(inv, "specialist_incomplete")                       # consumer evidence is missing
    assert _points(inv, "recommendation_capped")                       # the model proposed more than the rules allow
    assert inv.review_points[0].severity == "critical"                 # most severe first


# ------------------------------------------------------------------ review points through the API
@pytest.fixture
def analyst(client, completed, monkeypatch):  # noqa: F811
    from core.config import settings
    from auth.jwt_handler import create_access_token

    monkeypatch.setattr(settings, "ENABLE_AUTH", True)
    s = TestingSessionLocal()
    u = s.get(m.User, completed.deal.a.user.id)
    tok = create_access_token({"sub": str(u.id), "role": u.role})
    s.close()
    return {"Authorization": f"Bearer {tok}"}


def test_review_points_are_resolved_with_a_reason_and_flow_into_the_synthesis(client, completed, analyst):  # noqa: F811
    run = completed.run_id
    lst = client.get(f"{B}/diligence-runs/{run}/specialists", headers=analyst)
    assert lst.status_code == 200, lst.text
    fin = next(x for x in lst.json()["items"] if x["specialist"] == "financial")
    assert fin["critical_open"] == 1
    key = "critical_gap:GAP-financial-cash"
    url = f"{B}/diligence-runs/{run}/specialists/financial/review-points"
    assert client.post(url, params={"point": key}, headers=analyst,
                       json={"action": "resolved", "reason": ""}).status_code == 422
    r = client.post(url, params={"point": key}, headers=analyst,
                    json={"action": "resolved", "reason": "Synthetic: bank statement received, 9 months runway"})
    assert r.status_code == 201, r.text
    pt = next(p for p in r.json()["review_points"] if p["key"] == key)
    assert pt["state"] == "resolved" and "bank statement" in pt["state_reason"]
    assert client.post(url, params={"point": key}, headers=analyst,
                       json={"action": "resolved", "reason": "again, twice"}).status_code == 409
    inv = client.get(f"{B}/diligence-runs/{run}/specialists/investment", headers=analyst).json()
    inh = next(p for p in inv["review_points"] if p["key"] == key)
    assert inh["state"] == "resolved" and inh["inherited_from"] == "financial"
    assert next(i for i in inv["inputs"] if i["specialist"] == "financial")["critical_review_points"] == 0
    # an inherited point is resolved where it was raised
    assert client.post(f"{B}/diligence-runs/{run}/specialists/investment/review-points", params={"point": key},
                       headers=analyst, json={"action": "reopened", "reason": "not here"}).status_code == 409
    # reopening is recorded, not deleted
    r = client.post(url, params={"point": key}, headers=analyst,
                    json={"action": "reopened", "reason": "Synthetic: statement was for the wrong entity"})
    assert next(p for p in r.json()["review_points"] if p["key"] == key)["state"] == "open"
    s = TestingSessionLocal()
    assert [a.action for a in s.query(m.SpecialistReviewAction).order_by(m.SpecialistReviewAction.id)] == \
        ["resolved", "reopened"]
    s.close()
    assert client.get(f"{B}/diligence-runs/{run}/specialists/nope", headers=analyst).status_code == 404


# ------------------------------------------------------------------ standalone agents and the bounded loop
def _job(t, agent, inp):
    s = TestingSessionLocal()
    job = JobService(s).enqueue(s.get(m.User, t.user.id), agent, inp, decision_id=t.decision)
    pid = job.public_id
    s.close()
    return pid


def _job_row(pid):
    s = TestingSessionLocal()
    j = s.query(m.AgentJob).filter_by(public_id=pid).one()
    ev = [(e.event_type, json.loads(e.detail_json or "{}"))
          for e in s.query(m.AgentJobEvent).filter_by(job_id=j.id).order_by(m.AgentJobEvent.id)]
    out = (j.status, j.error_code, j.attempts, json.loads(j.result_json) if j.result_json else None, ev)
    s.close()
    return out


def test_each_specialist_runs_on_its_own(completed):  # noqa: F811
    t = completed.deal.a
    gw, _ = gateway()
    fin = _job(t, "specialist_financial", {"playbook_id": "consumer"})                      # standalone
    inv = _job(t, "specialist_investment", {"run_id": completed.run_id})
    no_run = _job(t, "specialist_investment", {})
    work(gw, limit=10)
    status, code, _, res, ev = _job_row(fin)
    assert status == "succeeded", (code, ev[-3:])
    rep = SpecialistReport.model_validate(res["report"])
    assert rep.specialist == "financial" and rep.run_id == "standalone" and rep.items
    assert any(e == "tool_called" for e, _ in ev)
    assert all(set(d) == {"tool", "n", "ok", "ms", "args"} for e, d in ev if e == "tool_called")
    status, _, _, res, _ = _job_row(inv)
    assert status == "succeeded"
    rep = SpecialistReport.model_validate(res["report"])
    assert [i.specialist for i in rep.inputs] == ["deal", "financial", "market", "consumer"]
    status, code, _, _, _ = _job_row(no_run)
    assert status == "failed" and code == "TOOL_ERROR"


def test_the_workflow_loop_is_bounded_and_keeps_its_checkpoints(deal, monkeypatch):  # noqa: F811
    monkeypatch.setattr(DiligenceWorkflowAgent, "max_tool_calls", 25)
    gw, _ = gateway()
    run_id = start(deal.a)
    work(gw)
    s = TestingSessionLocal()
    run = store.get_run(s, run_id)
    stages = [r.stage for r in store.stage_rows(s, run)]
    job = s.get(m.AgentJob, run.job_id)
    events = [e.event_type for e in s.query(m.AgentJobEvent).filter_by(job_id=job.id)]
    s.close()
    assert run.status == "failed" and run.error_code == "STEP_LIMIT"
    assert job.status == "failed" and job.attempts == 1                 # not retried
    assert "step_limit_reached" in events and events.count("tool_called") == 25
    assert stages and len(stages) < 10                                  # partial results kept
