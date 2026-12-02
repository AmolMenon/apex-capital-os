"""v2 agent job API on PostgreSQL as apex_app (synthetic data only)."""
import threading
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import db.models as m
from agent_runtime.agent import AgentRegistry
from agent_runtime.worker import Worker
from core.config import settings
from main import app
from tests.conftest import TestingSessionLocal
from tests.support.llm_fakes import scripted_gateway, structured

PW = "pw-V2-jobs-123"
PROBLEM = "application/problem+json"


@pytest.fixture(autouse=True)
def _auth(monkeypatch, clean_db):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)


def _tenant(client, name):
    email = f"{name}@example.test"
    client.post("/api/v1/auth/register", json={"email": email, "password": PW, "name": name})
    tok = client.post("/api/v1/auth/login", data={"username": email, "password": PW}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    deal = client.post("/api/v1/decisions/", json={"title": f"Synthetic deal {name}"}, headers=h).json()
    return h, deal["id"]


def _create(client, h, did, key=None, agent="evidence_extraction", inp=None):
    headers = {**h, **({"Idempotency-Key": key} if key else {})}
    return client.post(f"/api/v2/decisions/{did}/jobs", headers=headers,
                       json={"agent": agent, "input": inp or {"document_id": 1}})


def _is_problem(r, status, code):
    assert r.status_code == status, r.text
    assert r.headers["content-type"].startswith(PROBLEM)
    body = r.json()
    assert body["status"] == status and body["code"] == code and body["type"].endswith(code.lower().replace("_", "-"))
    assert body["instance"] == r.request.url.path
    return body


# --------------------------------------------------------------------------- auth & errors
def test_unauthenticated_requests_get_problem_401(client):
    _is_problem(client.get("/api/v2/jobs/anything"), 401, "UNAUTHENTICATED")
    _is_problem(client.post("/api/v2/decisions/1/jobs", json={}), 401, "UNAUTHENTICATED")
    _is_problem(client.get("/api/v2/jobs/x", headers={"Authorization": "Bearer garbage"}), 401, "UNAUTHENTICATED")


def test_validation_errors_are_problems_but_v1_bodies_are_unchanged(client):
    h, did = _tenant(client, "val")
    body = _is_problem(client.post(f"/api/v2/decisions/{did}/jobs", headers=h,
                                   json={"agent": "evidence_extraction", "input": {}, "extra": 1}),
                       422, "VALIDATION_ERROR")
    assert body["errors"]
    _is_problem(_create(client, h, did, agent="no_such_agent"), 422, "UNKNOWN_AGENT")
    _is_problem(_create(client, h, did, inp={"document_id": -1}), 422, "INVALID_INPUT")
    v1 = client.post("/api/v1/decisions/", json={}, headers=h)
    assert v1.status_code == 422 and v1.json() == {"detail": "Provide a title or startup_name."}
    assert client.get("/api/v1/decisions/999999", headers=h).json() == {"detail": "Decision not found"}


# --------------------------------------------------------------------------- lifecycle
def test_create_get_and_result_after_worker_run(client):
    h, did = _tenant(client, "life")
    s = TestingSessionLocal()
    doc = m.Document(decision_id=did, filename="synthetic.txt", file_type="text/plain")
    s.add(doc); s.flush()
    s.add(m.Chunk(document_id=doc.id, chunk_index=0, content="Synthetic ARR is 1M.",
                  canonical_content="Synthetic ARR is 1M.", page_number=1))
    s.commit(); doc_id = doc.id; s.close()

    r = _create(client, h, did, inp={"document_id": doc_id})
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["result"] is None
    job_id = r.json()["id"]
    gw, _ = scripted_gateway(structured({"items": [{"statement": "ARR 1M", "category": "Revenue",
                                                    "provenance_type": "Hard Evidence", "confidence_score": 80,
                                                    "quoted_evidence_span": "Synthetic ARR is 1M"}]}, 40, 9))
    Worker(TestingSessionLocal, gw, worker_id="api-test").run_once()
    got = client.get(f"/api/v2/jobs/{job_id}", headers=h).json()
    assert got["status"] == "succeeded" and got["result"]["claims"][0]["citation"]["verified"] is True
    assert got["usage"] == {"input_tokens": 40, "output_tokens": 9, "cost_usd": None, "cost_known": False}


def test_idempotency_replay_and_conflict(client):
    h, did = _tenant(client, "idem")
    first = _create(client, h, did, key="k-1")
    again = _create(client, h, did, key="k-1")
    assert (first.status_code, again.status_code) == (202, 200) and first.json()["id"] == again.json()["id"]
    _is_problem(_create(client, h, did, key="k-1", inp={"document_id": 2}), 409, "IDEMPOTENCY_CONFLICT")


def test_concurrent_submissions_with_one_key_create_one_job(client):
    h, did = _tenant(client, "race")
    results = []

    def go():
        with TestClient(app) as c:
            results.append(_create(c, h, did, key="race-key"))

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert {r.status_code for r in results} <= {200, 202} and len({r.json()["id"] for r in results}) == 1
    assert sum(r.status_code == 202 for r in results) >= 1
    s = TestingSessionLocal()
    assert s.query(m.AgentJob).filter_by(idempotency_key="race-key").count() == 1
    s.close()


def test_cursor_pagination(client):
    h, did = _tenant(client, "page")
    ids = [_create(client, h, did, inp={"document_id": i}).json()["id"] for i in range(1, 6)]
    seen, cursor, pages = [], None, 0
    while True:
        r = client.get(f"/api/v2/decisions/{did}/jobs", headers=h,
                       params={"limit": 2, **({"cursor": cursor} if cursor else {})}).json()
        seen += [j["id"] for j in r["items"]]
        pages += 1
        cursor = r["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and seen == list(reversed(ids))
    _is_problem(client.get(f"/api/v2/decisions/{did}/jobs", headers=h, params={"cursor": "not-a-cursor"}),
                400, "INVALID_CURSOR")
    _is_problem(client.get(f"/api/v2/decisions/{did}/jobs", headers=h, params={"limit": 500}),
                422, "VALIDATION_ERROR")


def test_cancel(client):
    h, did = _tenant(client, "cancel")
    job_id = _create(client, h, did).json()["id"]
    r = client.post(f"/api/v2/jobs/{job_id}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.post(f"/api/v2/jobs/{job_id}/cancel", headers=h).json()["status"] == "cancelled"  # idempotent


# --------------------------------------------------------------------------- tenant isolation
def test_other_tenant_gets_404_everywhere(client):
    ha, da = _tenant(client, "tenant-a")
    hb, db_ = _tenant(client, "tenant-b")
    job_id = _create(client, ha, da).json()["id"]
    _is_problem(client.get(f"/api/v2/jobs/{job_id}", headers=hb), 404, "NOT_FOUND")
    _is_problem(client.post(f"/api/v2/jobs/{job_id}/cancel", headers=hb), 404, "NOT_FOUND")
    _is_problem(client.get(f"/api/v2/decisions/{da}/jobs", headers=hb), 404, "NOT_FOUND")
    _is_problem(_create(client, hb, da), 404, "NOT_FOUND")
    assert client.get(f"/api/v2/decisions/{db_}/jobs", headers=hb).json()["items"] == []
    assert client.get(f"/api/v2/jobs/{job_id}", headers=ha).json()["status"] == "queued"
    _is_problem(client.get("/api/v2/jobs/does-not-exist", headers=ha), 404, "NOT_FOUND")


# --------------------------------------------------------------------------- budgets at the API
def test_exhausted_budget_rejects_new_jobs_with_429(client, owner_engine):
    h, did = _tenant(client, "budget")
    s = TestingSessionLocal()
    ws = s.query(m.Decision).get(did).workspace_id
    s.close()
    with owner_engine.begin() as c:  # limits are operator-set (apex_app has SELECT only)
        c.execute(text("INSERT INTO workspace_budgets (workspace_id, monthly_token_limit, updated_at) "
                       "VALUES (:w, 0, :t)"), {"w": ws, "t": datetime(2026, 12, 1)})
    body = _is_problem(_create(client, h, did), 429, "BUDGET_EXHAUSTED")
    assert "budget" in body["detail"]
