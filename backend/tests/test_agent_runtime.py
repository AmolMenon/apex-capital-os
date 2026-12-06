"""Agent runtime on PostgreSQL as apex_app: lifecycle, idempotency, retries,
cancellation, crash recovery, concurrency, tenant isolation, tool boundary,
audit trail. Test agents live here (never in the production registry)."""
import json
import threading
from types import SimpleNamespace
from datetime import datetime, timedelta

import pytest
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

import db.models as m
from agent_runtime.agent import Agent, AgentRegistry
from agent_runtime.agents.evidence_extraction import EvidenceExtractionAgent
from agent_runtime.errors import (
    IdempotencyConflict, InvalidAgentInput, JobNotFound, RetryableAgentError, UnknownAgent,
)
from agent_runtime.schemas import AgentInput, AgentOutput, Citation
from agent_runtime.service import JobService
from agent_runtime.worker import Worker
from llm_gateway import LLMRateLimited, LLMRequest
from llm_gateway.errors import LLMAuthError
from tests.conftest import TestingSessionLocal
from tests.support.llm_fakes import scripted_gateway, structured, text as text_reply


# --------------------------------------------------------------------------- test agents
class TopicIn(AgentInput):
    topic: str


class TopicOut(AgentOutput):
    answer: str


class _Answer(BaseModel):
    answer: str


class LLMAgent(Agent):
    name, version, input_model, output_model = "test_llm", "1", TopicIn, TopicOut

    def run(self, ctx, inp):
        r = ctx.llm(LLMRequest(system="s", prompt=f"topic={inp.topic}", output_model=_Answer, purpose="agent"))
        return TopicOut(answer=r.output.answer,
                        citations=[Citation(source_type="document", source_id="synthetic-1")])


class FlakyAgent(Agent):
    name, version, input_model, output_model = "test_flaky", "1", TopicIn, TopicOut
    max_attempts = 3
    failures_left = 0

    def run(self, ctx, inp):
        if FlakyAgent.failures_left > 0:
            FlakyAgent.failures_left -= 1
            raise RetryableAgentError("transient")
        return TopicOut(answer="done")


class CrashAgent(Agent):
    name, version, input_model, output_model = "test_crash", "1", TopicIn, TopicOut

    def run(self, ctx, inp):
        raise RuntimeError("secret detail that must not be stored: SSN 000-00-0000")


class CancelMidRunAgent(Agent):
    name, version, input_model, output_model = "test_cancel_mid", "1", TopicIn, TopicOut
    on_step = None

    def run(self, ctx, inp):
        for step in range(3):
            ctx.check_cancelled()
            if step == 1 and CancelMidRunAgent.on_step:
                CancelMidRunAgent.on_step()
        return TopicOut(answer="should not finish")


class ToolAbuseAgent(Agent):
    name, version, input_model, output_model = "test_tool_abuse", "1", TopicIn, TopicOut
    allowed_tools = frozenset()

    def run(self, ctx, inp):
        ctx.tool("document_chunks", document_id=1)
        return TopicOut(answer="x")


class WrongOutputAgent(Agent):
    name, version, input_model, output_model = "test_wrong_output", "1", TopicIn, TopicOut

    def run(self, ctx, inp):
        return AgentOutput()


REGISTRY = AgentRegistry([LLMAgent(), FlakyAgent(), CrashAgent(), CancelMidRunAgent(), ToolAbuseAgent(),
                          WrongOutputAgent(), EvidenceExtractionAgent()])


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 2, 9, 0, 0)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


# --------------------------------------------------------------------------- fixtures
@pytest.fixture
def world(clean_db):
    """Two tenants (workspaces) with one member and one decision each. Synthetic."""
    s = TestingSessionLocal()
    out = {}
    for t in ("a", "b"):
        ws = m.Workspace(name=f"Synthetic Fund {t.upper()}")
        user = m.User(email=f"member-{t}@example.test", name=t, hashed_password="x", role="Analyst",
                      is_active=True)
        subj = m.DecisionSubject(name=f"Synthetic Co {t.upper()}")
        s.add_all([ws, user, subj]); s.flush()
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=user.id, role="Admin"))
        dec = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"Deal {t}")
        s.add(dec); s.flush()
        out[t] = {"ws": ws.id, "user": SimpleNamespace(id=user.id), "decision": dec.id}
    s.commit()
    s.close()
    return out


@pytest.fixture
def clock():
    return Clock()


_OPEN_SESSIONS = []


@pytest.fixture(autouse=True)
def _close_service_sessions():
    """Service sessions left idle in a transaction would block the next test's TRUNCATE."""
    yield
    while _OPEN_SESSIONS:
        _OPEN_SESSIONS.pop().close()


def _service(clock):
    s = TestingSessionLocal()
    _OPEN_SESSIONS.append(s)
    return JobService(s, registry=REGISTRY, clock=clock)


def _worker(gateway, clock, wid="w1", **kw):
    return Worker(TestingSessionLocal, gateway, registry=REGISTRY, worker_id=wid, clock=clock, **kw)


def _job(public_id):
    s = TestingSessionLocal()
    try:
        return s.query(m.AgentJob).filter_by(public_id=public_id).one()
    finally:
        s.close()


def _events(public_id):
    s = TestingSessionLocal()
    try:
        job = s.query(m.AgentJob).filter_by(public_id=public_id).one()
        return [e.event_type for e in s.query(m.AgentJobEvent).filter_by(job_id=job.id).order_by(m.AgentJobEvent.id)]
    finally:
        s.close()


# --------------------------------------------------------------------------- lifecycle
def test_job_lifecycle_success_with_ledger_and_audit(world, clock):
    a = world["a"]
    job = _service(clock).enqueue(a["user"], "test_llm", {"topic": "synthetic"}, decision_id=a["decision"])
    assert job.status == "queued" and job.attempts == 0
    gw, provider = scripted_gateway(structured({"answer": "42"}, 30, 7))
    assert _worker(gw, clock).run_once() is True
    done = _job(job.public_id)
    assert done.status == "succeeded" and done.attempts == 1 and done.finished_at is not None
    result = json.loads(done.result_json)
    assert result["answer"] == "42" and result["citations"][0]["source_id"] == "synthetic-1"
    assert (done.input_tokens, done.output_tokens) == (30, 7)
    assert _events(job.public_id) == ["enqueued", "started", "succeeded"]
    s = TestingSessionLocal()
    calls = s.query(m.LLMCall).filter_by(job_id=done.id).all()
    s.close()
    assert [(c.provider, c.purpose, c.status, c.workspace_id) for c in calls] == [
        ("anthropic", "agent", "succeeded", a["ws"])]
    assert _worker(gw, clock).run_once() is False  # queue drained


def test_unknown_agent_and_invalid_input_rejected(world, clock):
    a, svc = world["a"], _service(clock)
    with pytest.raises(UnknownAgent):
        svc.enqueue(a["user"], "no_such_agent", {}, decision_id=a["decision"])
    with pytest.raises(InvalidAgentInput):
        svc.enqueue(a["user"], "test_llm", {"topic": "x", "extra": 1}, decision_id=a["decision"])


# --------------------------------------------------------------------------- idempotency
def test_idempotent_enqueue(world, clock):
    a, svc = world["a"], _service(clock)
    j1 = svc.enqueue(a["user"], "test_llm", {"topic": "x"}, decision_id=a["decision"], idempotency_key="k1")
    j2 = svc.enqueue(a["user"], "test_llm", {"topic": "x"}, decision_id=a["decision"], idempotency_key="k1")
    assert j1.public_id == j2.public_id
    with pytest.raises(IdempotencyConflict):
        svc.enqueue(a["user"], "test_llm", {"topic": "different"}, decision_id=a["decision"], idempotency_key="k1")
    b = world["b"]
    jb = _service(clock).enqueue(b["user"], "test_llm", {"topic": "x"}, decision_id=b["decision"],
                                 idempotency_key="k1")
    assert jb.public_id != j1.public_id  # keys are per tenant


def test_concurrent_idempotent_enqueue_creates_one_job(world, clock):
    a, ids, errors = world["a"], [], []

    def go():
        try:
            ids.append(_service(clock).enqueue(a["user"], "test_llm", {"topic": "race"},
                                               decision_id=a["decision"], idempotency_key="race").public_id)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == [] and len(set(ids)) == 1
    s = TestingSessionLocal()
    assert s.query(m.AgentJob).filter_by(idempotency_key="race").count() == 1
    s.close()


# --------------------------------------------------------------------------- retries & failures
def test_retryable_failure_is_retried_with_backoff(world, clock):
    a = world["a"]
    FlakyAgent.failures_left = 1
    job = _service(clock).enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    w = _worker(None, clock)
    assert w.run_once()
    after1 = _job(job.public_id)
    assert after1.status == "queued" and after1.attempts == 1 and after1.error_code == "AGENT_TRANSIENT"
    assert after1.run_after == clock.now + timedelta(seconds=30)
    assert w.run_once() is False  # not due yet
    clock.advance(seconds=31)
    assert w.run_once()
    assert _job(job.public_id).status == "succeeded"
    assert _events(job.public_id) == ["enqueued", "started", "retry_scheduled", "started", "succeeded"]


def test_retries_exhausted_then_failed(world, clock):
    a = world["a"]
    FlakyAgent.failures_left = 10
    job = _service(clock).enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    w = _worker(None, clock)
    for _ in range(3):
        w.run_once()
        clock.advance(hours=1)
    done = _job(job.public_id)
    assert done.status == "failed" and done.attempts == 3 and done.error_code == "AGENT_TRANSIENT"
    FlakyAgent.failures_left = 0


def test_llm_rate_limit_is_retried_at_job_level(world, clock):
    a = world["a"]
    job = _service(clock).enqueue(a["user"], "test_llm", {"topic": "x"}, decision_id=a["decision"])
    gw, _ = scripted_gateway(*[LLMRateLimited("429")] * 3, structured({"answer": "ok"}), LLM_MAX_RETRIES=2)
    w = _worker(gw, clock)
    w.run_once()
    assert _job(job.public_id).error_code == "LLM_RATE_LIMITED" and _job(job.public_id).status == "queued"
    clock.advance(minutes=5)
    w.run_once()
    assert _job(job.public_id).status == "succeeded"


@pytest.mark.parametrize("agent, gateway_script, code", [
    ("test_llm", [LLMAuthError("401")], "LLM_AUTH_FAILED"),
    ("test_llm", [text_reply("not json"), text_reply("still not json")], "LLM_INVALID_OUTPUT"),
    ("test_crash", [], "AGENT_FAILED"),
    ("test_wrong_output", [], "INVALID_OUTPUT"),
])
def test_non_retryable_failures_fail_once_and_are_sanitised(world, clock, agent, gateway_script, code):
    a = world["a"]
    job = _service(clock).enqueue(a["user"], agent, {"topic": "x"}, decision_id=a["decision"])
    gw, _ = scripted_gateway(*gateway_script)
    _worker(gw, clock).run_once()
    done = _job(job.public_id)
    assert (done.status, done.attempts, done.error_code) == ("failed", 1, code)
    assert "SSN" not in (done.error_message or "") and "000-00" not in (done.error_message or "")


# --------------------------------------------------------------------------- cancellation
def test_cancel_queued_job_never_runs(world, clock):
    a, svc = world["a"], _service(clock)
    job = svc.enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    assert svc.cancel(a["user"], job.public_id).status == "cancelled"
    assert _worker(None, clock).run_once() is False
    assert _events(job.public_id) == ["enqueued", "cancelled"]


def test_cancel_running_job_stops_at_next_checkpoint(world, clock):
    a = world["a"]
    job = _service(clock).enqueue(a["user"], "test_cancel_mid", {"topic": "x"}, decision_id=a["decision"])
    CancelMidRunAgent.on_step = lambda: _service(clock).cancel(a["user"], job.public_id)
    try:
        _worker(None, clock).run_once()
    finally:
        CancelMidRunAgent.on_step = None
    done = _job(job.public_id)
    assert done.status == "cancelled" and done.result_json is None
    assert _events(job.public_id) == ["enqueued", "started", "cancel_requested", "cancelled"]


def test_cancel_finished_job_is_a_noop(world, clock):
    a, svc = world["a"], _service(clock)
    job = svc.enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    _worker(None, clock).run_once()
    assert svc.cancel(a["user"], job.public_id).status == "succeeded"


# --------------------------------------------------------------------------- durability
def test_crashed_worker_lease_expires_and_job_is_recovered_once(world, clock):
    a = world["a"]
    job = _service(clock).enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    dead = _worker(None, clock, wid="dead", lease_seconds=60)
    s = TestingSessionLocal()
    claimed = dead.claim(s)            # claims, then "crashes" before executing
    s.close()
    assert claimed is not None
    alive = _worker(None, clock, wid="alive", lease_seconds=60)
    assert alive.run_once() is False   # lease still valid: not stolen
    clock.advance(seconds=61)
    assert alive.run_once() is True
    done = _job(job.public_id)
    assert done.status == "succeeded" and done.attempts == 2
    assert _events(job.public_id) == ["enqueued", "started", "lease_expired", "started", "succeeded"]


def test_stale_worker_cannot_overwrite_outcome(world, clock):
    """Fencing: a worker whose lease was taken over cannot finalise the job."""
    a = world["a"]
    job = _service(clock).enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    stale = _worker(None, clock, wid="stale", lease_seconds=60)
    s1 = TestingSessionLocal()
    claimed = stale.claim(s1)
    clock.advance(seconds=61)
    assert _worker(None, clock, wid="new", lease_seconds=60).run_once()
    stale._execute(s1, claimed)        # the stale worker wakes up and tries to finish
    s1.close()
    done = _job(job.public_id)
    assert done.status == "succeeded" and done.attempts == 2
    assert _events(job.public_id).count("succeeded") == 1


def test_concurrent_workers_never_share_a_job(world, clock):
    a, svc = world["a"], _service(clock)
    ids = {svc.enqueue(a["user"], "test_flaky", {"topic": str(i)}, decision_id=a["decision"]).public_id
           for i in range(6)}
    claims, lock = [], threading.Lock()

    def drain(wid):
        w = _worker(None, clock, wid=wid)
        while True:
            s = TestingSessionLocal()
            try:
                job = w.claim(s)
                if job is None:
                    return
                with lock:
                    claims.append(job.public_id)
                w._execute(s, job)
            finally:
                s.close()

    threads = [threading.Thread(target=drain, args=(f"w{i}",)) for i in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(claims) == sorted(ids)  # each job claimed exactly once
    assert all(_job(i).status == "succeeded" and _job(i).attempts == 1 for i in ids)


# --------------------------------------------------------------------------- tenant isolation
def test_tenants_cannot_see_or_control_each_others_jobs(world, clock):
    a, b = world["a"], world["b"]
    job = _service(clock).enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    svc_b = _service(clock)
    with pytest.raises(JobNotFound):
        svc_b.get(b["user"], job.public_id)
    with pytest.raises(JobNotFound):
        svc_b.cancel(b["user"], job.public_id)
    with pytest.raises(JobNotFound):
        svc_b.list_for_decision(b["user"], a["decision"])
    with pytest.raises(JobNotFound):
        svc_b.enqueue(b["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    assert _job(job.public_id).status == "queued"
    assert [j.public_id for j in _service(clock).list_for_decision(a["user"], a["decision"])] == [job.public_id]


def _document(world_t, chunks):
    s = TestingSessionLocal()
    doc = m.Document(decision_id=world_t["decision"], filename="synthetic.txt", file_type="text/plain")
    s.add(doc); s.flush()
    for i, (content, page) in enumerate(chunks):
        s.add(m.Chunk(document_id=doc.id, chunk_index=i, content=content, canonical_content=content,
                      page_number=page))
    s.commit()
    doc_id = doc.id
    s.close()
    return doc_id


def test_tool_cannot_read_another_tenants_document(world, clock):
    a, b = world["a"], world["b"]
    b_doc = _document(b, [("Synthetic ARR is 1M.", 1)])
    job = _service(clock).enqueue(a["user"], "evidence_extraction", {"document_id": b_doc},
                                  decision_id=a["decision"])
    gw, provider = scripted_gateway()
    _worker(gw, clock).run_once()
    done = _job(job.public_id)
    assert (done.status, done.error_code) == ("failed", "TOOL_ERROR")
    assert provider.calls == []  # tenant B's content never reached a model


def test_tool_outside_allow_list_is_refused_and_audited(world, clock):
    a = world["a"]
    job = _service(clock).enqueue(a["user"], "test_tool_abuse", {"topic": "x"}, decision_id=a["decision"])
    _worker(None, clock).run_once()
    assert _job(job.public_id).error_code == "TOOL_NOT_ALLOWED"
    assert "tool_refused" in _events(job.public_id)


# --------------------------------------------------------------------------- audit trail
@pytest.mark.parametrize("statement", [
    "UPDATE agent_job_events SET event_type = 'tampered'",
    "DELETE FROM agent_job_events",
    "UPDATE llm_calls SET input_tokens = 0",
    "DELETE FROM llm_calls",
])
def test_audit_logs_are_append_only_for_the_runtime_role(world, clock, statement):
    a = world["a"]
    _service(clock).enqueue(a["user"], "test_flaky", {"topic": "x"}, decision_id=a["decision"])
    s = TestingSessionLocal()
    with pytest.raises(ProgrammingError, match="permission denied"):
        s.execute(text(statement))
    s.rollback()
    s.close()


# --------------------------------------------------------------------------- the production agent
def test_evidence_extraction_cites_and_verifies_spans(world, clock):
    a = world["a"]
    doc = _document(a, [("Synthetic Co reported ARR of 2M dollars in 2025.", 3),
                        ("The team has 12 engineers.", 4)])
    job = _service(clock).enqueue(a["user"], "evidence_extraction", {"document_id": doc},
                                  decision_id=a["decision"])
    item = {"category": "Revenue", "provenance_type": "Hard Evidence", "confidence_score": 90}
    gw, provider = scripted_gateway(
        structured({"items": [{**item, "statement": "ARR 2M", "quoted_evidence_span": "reported ARR of 2M dollars"}]}),
        structured({"items": [{**item, "statement": "Team size", "category": "Team Credentials",
                               "quoted_evidence_span": "The team has 40 engineers"}]}))  # not in source
    _worker(gw, clock).run_once()
    done = _job(job.public_id)
    assert done.status == "succeeded", done.error_message
    out = json.loads(done.result_json)
    assert out["chunks_processed"] == 2 and out["unverified_claims"] == 1
    c1, c2 = out["claims"]
    assert c1["citation"] == {"source_type": "chunk", "source_id": c1["citation"]["source_id"],
                              "quote": "reported ARR of 2M dollars", "page": 3, "verified": True}
    assert c2["citation"]["verified"] is False and c2["citation"]["page"] == 4
    assert [c["verified"] for c in out["citations"]] == [True]   # only verified citations are promoted
    assert all(call.json_schema and "items" in call.json_schema["properties"] for call in provider.calls)
    assert all(call.model for call in provider.calls)
