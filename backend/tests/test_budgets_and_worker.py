"""Tenant budgets (atomic reservations) and the worker process (PostgreSQL as apex_app)."""
import json
import signal
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

import db.models as m
from agent_runtime.agent import Agent, AgentRegistry
from agent_runtime.budget import BudgetExhausted, BudgetPricingUnknown, BudgetService, period_start
from agent_runtime.schemas import AgentInput, AgentOutput
from agent_runtime.service import JobService
from agent_runtime.worker import Worker, WorkerProcess
from llm_gateway import LLMRequest
from tests.conftest import TestingSessionLocal
from tests.support.llm_fakes import scripted_gateway, structured

PRICES = '{"anthropic:claude-sonnet-5-5": {"input_per_mtok": 3, "output_per_mtok": 15}}'


class In(AgentInput):
    topic: str


class Out(AgentOutput):
    answer: str


class _A(__import__("pydantic").BaseModel):
    answer: str


class LLMAgent(Agent):
    name, version, input_model, output_model = "budget_llm", "1", In, Out

    def run(self, ctx, inp):
        r = ctx.llm(LLMRequest(system="s", prompt="synthetic", output_model=_A, max_tokens=100))
        return Out(answer=r.output.answer)


class StopDuringRunAgent(Agent):
    name, version, input_model, output_model = "stop_mid", "1", In, Out
    process = None

    def run(self, ctx, inp):
        StopDuringRunAgent.process.request_stop()   # e.g. SIGTERM arrives mid-job
        ctx.check_cancelled()
        return Out(answer="finished despite stop request")


class QuickAgent(Agent):
    name, version, input_model, output_model = "quick", "1", In, Out

    def run(self, ctx, inp):
        return Out(answer=inp.topic)


REGISTRY = AgentRegistry([LLMAgent(), StopDuringRunAgent(), QuickAgent()])


@pytest.fixture
def ws(clean_db):
    s = TestingSessionLocal()
    w = m.Workspace(name="Synthetic Fund")
    u = m.User(email="budget@example.test", name="b", hashed_password="x", role="Analyst", is_active=True)
    subj = m.DecisionSubject(name="Synthetic Co")
    s.add_all([w, u, subj]); s.flush()
    s.add(m.WorkspaceMembership(workspace_id=w.id, user_id=u.id, role="Admin"))
    d = m.Decision(workspace_id=w.id, subject_id=subj.id, title="Deal")
    s.add(d); s.commit()
    out = SimpleNamespace(id=w.id, user=SimpleNamespace(id=u.id), decision=d.id)
    s.close()
    return out


def _set_budget(owner_engine, workspace_id, tokens=None, cost=None):
    with owner_engine.begin() as c:
        c.execute(text("INSERT INTO workspace_budgets (workspace_id, monthly_token_limit, monthly_cost_limit_usd, "
                       "updated_at) VALUES (:w, :t, :c, now()) ON CONFLICT (workspace_id) DO UPDATE SET "
                       "monthly_token_limit = :t, monthly_cost_limit_usd = :c"), {"w": workspace_id, "t": tokens, "c": cost})


def _usage(workspace_id):
    s = TestingSessionLocal()
    try:
        return s.query(m.WorkspaceUsage).filter_by(workspace_id=workspace_id, period_start=period_start()).first()
    finally:
        s.close()


def _svc():
    return BudgetService(TestingSessionLocal())


# --------------------------------------------------------------------------- reservations
def test_concurrent_reservations_never_exceed_the_limit(ws, owner_engine):
    _set_budget(owner_engine, ws.id, tokens=1000)
    ok, refused, lock = [], [], threading.Lock()

    def reserve():
        svc = _svc()
        try:
            svc.reserve(ws.id, 100, None)
            with lock:
                ok.append(1)
        except BudgetExhausted:
            with lock:
                refused.append(1)
        finally:
            svc.db.close()

    threads = [threading.Thread(target=reserve) for _ in range(25)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert (len(ok), len(refused)) == (10, 15)
    assert _usage(ws.id).tokens_reserved == 1000


def test_settle_and_release(ws):
    svc = _svc()
    r1 = svc.reserve(ws.id, 500, 0.5)
    r2 = svc.reserve(ws.id, 300, None)
    svc.settle(r1, 120, 0.12)
    svc.settle(r2, 80, None)       # unpriced: cost stays unknown, tokens tracked separately
    r3 = svc.reserve(ws.id, 50, None)
    svc.release(r3)
    svc.db.close()
    u = _usage(ws.id)
    assert (u.tokens_reserved, u.cost_reserved_usd) == (0, 0.0)
    assert (u.tokens_used, u.unpriced_tokens_used) == (200, 80)
    assert u.cost_used_usd == pytest.approx(0.12)   # only the priced call contributes cost


def test_cost_limit_refuses_unpriced_models(ws, owner_engine):
    _set_budget(owner_engine, ws.id, cost=10.0)
    with pytest.raises(BudgetPricingUnknown):
        _svc().reserve(ws.id, 10, None)
    svc = _svc()
    svc.reserve(ws.id, 10, 9.0)
    with pytest.raises(BudgetExhausted):
        svc.reserve(ws.id, 10, 2.0)


def test_runtime_role_cannot_change_limits_or_delete_usage(ws):
    s = TestingSessionLocal()
    for stmt in (f"INSERT INTO workspace_budgets (workspace_id, updated_at) VALUES ({ws.id}, now())",
                 "UPDATE workspace_budgets SET monthly_token_limit = NULL", "DELETE FROM workspace_usage"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            s.execute(text(stmt))
        s.rollback()
    s.close()


# --------------------------------------------------------------------------- budgets in jobs
def _run_job(ws, gateway, agent="budget_llm"):
    svc = JobService(TestingSessionLocal(), registry=REGISTRY)
    public_id = svc.enqueue(ws.user, agent, {"topic": "x"}, decision_id=ws.decision).public_id
    svc.db.close()
    Worker(TestingSessionLocal, gateway, registry=REGISTRY, worker_id="bw").run_once()
    s = TestingSessionLocal()
    try:
        return s.query(m.AgentJob).filter_by(public_id=public_id).one()
    finally:
        s.close()


def test_job_fails_gracefully_when_budget_would_be_exceeded(ws, owner_engine):
    _set_budget(owner_engine, ws.id, tokens=50)          # below the reservation estimate
    gw, provider = scripted_gateway(structured({"answer": "never"}))
    job = _run_job(ws, gw)
    assert (job.status, job.error_code) == ("failed", "LLM_BUDGET_EXCEEDED")
    assert provider.calls == []                           # nothing was sent to the provider
    u = _usage(ws.id)                                     # the refused reservation left nothing behind
    assert u is None or (u.tokens_reserved, u.tokens_used) == (0, 0)


def test_priced_job_tracks_cost_and_unpriced_job_keeps_cost_unknown(ws):
    gw, _ = scripted_gateway(structured({"answer": "a"}, 1000, 100), LLM_PRICES_JSON=PRICES)
    priced = _run_job(ws, gw)
    assert priced.status == "succeeded" and priced.cost_usd == pytest.approx(0.0045)
    gw2, _ = scripted_gateway(structured({"answer": "b"}, 500, 50))
    unpriced = _run_job(ws, gw2)
    assert unpriced.status == "succeeded" and unpriced.cost_usd is None
    u = _usage(ws.id)
    assert (u.tokens_used, u.unpriced_tokens_used, u.tokens_reserved) == (1650, 550, 0)
    assert u.cost_used_usd == pytest.approx(0.0045)


def test_failed_provider_call_releases_its_reservation(ws):
    from llm_gateway.errors import LLMAuthError

    gw, _ = scripted_gateway(LLMAuthError("401"))
    assert _run_job(ws, gw).error_code == "LLM_AUTH_FAILED"
    u = _usage(ws.id)
    assert (u.tokens_reserved, u.tokens_used) == (0, 0)


# --------------------------------------------------------------------------- worker process
def _enqueue(ws, agent="quick", n=1):
    svc = JobService(TestingSessionLocal(), registry=REGISTRY)
    ids = [svc.enqueue(ws.user, agent, {"topic": str(i)}, decision_id=ws.decision).public_id for i in range(n)]
    svc.db.close()
    return ids


def _status(public_id):
    s = TestingSessionLocal()
    try:
        return s.query(m.AgentJob).filter_by(public_id=public_id).one().status
    finally:
        s.close()


def test_process_drains_queue_and_exits_when_idle(ws):
    ids = _enqueue(ws, n=3)
    proc = WorkerProcess(Worker(TestingSessionLocal, None, registry=REGISTRY, worker_id="p1"), poll_seconds=0)
    assert proc.run(max_idle_polls=1) == 0
    assert {_status(i) for i in ids} == {"succeeded"}


def test_graceful_stop_finishes_the_current_job_then_exits(ws):
    ids = _enqueue(ws, agent="stop_mid") + _enqueue(ws, n=1)
    proc = WorkerProcess(Worker(TestingSessionLocal, None, registry=REGISTRY, worker_id="p2"), poll_seconds=0)
    StopDuringRunAgent.process = proc
    try:
        assert proc.run() == 0
    finally:
        StopDuringRunAgent.process = None
    assert _status(ids[0]) == "succeeded"   # in-flight job completed
    assert _status(ids[1]) == "queued"      # nothing new started after the stop request


def test_sigterm_requests_graceful_stop():
    proc = WorkerProcess(Worker(TestingSessionLocal, None, registry=REGISTRY, worker_id="p3"), poll_seconds=0)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        proc.install_signal_handlers()
        signal.raise_signal(signal.SIGTERM)
        assert proc._stop.is_set()
    finally:
        signal.signal(signal.SIGTERM, previous)
        signal.signal(signal.SIGINT, signal.default_int_handler)


def test_restarted_process_recovers_a_crashed_workers_job(ws):
    (job_id,) = _enqueue(ws)
    from datetime import timedelta

    from agent_runtime.common import utcnow

    clock = SimpleNamespace(now=utcnow() + timedelta(seconds=1))
    crashed = Worker(TestingSessionLocal, None, registry=REGISTRY, worker_id="crashed", lease_seconds=30,
                     clock=lambda: clock.now)
    s = TestingSessionLocal(); crashed.claim(s); s.close()      # killed before finishing
    restarted = WorkerProcess(Worker(TestingSessionLocal, None, registry=REGISTRY, worker_id="restarted",
                                     lease_seconds=30, clock=lambda: clock.now), poll_seconds=0)
    restarted.run(max_idle_polls=1)
    assert _status(job_id) == "running"                         # lease still valid
    clock.now += timedelta(seconds=31)
    restarted.run(max_idle_polls=1)
    assert _status(job_id) == "succeeded"


def test_poll_errors_do_not_kill_the_process(ws):
    class Flaky(Worker):
        calls = 0

        def run_once(self):
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise RuntimeError("transient database error")
            return super().run_once()

    (job_id,) = _enqueue(ws)
    WorkerProcess(Flaky(TestingSessionLocal, None, registry=REGISTRY, worker_id="p4"), poll_seconds=0).run(
        max_idle_polls=2)
    assert _status(job_id) == "succeeded"
