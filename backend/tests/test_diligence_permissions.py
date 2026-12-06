"""Phase 4B: who can start, cancel, resume and read diligence runs (interim role
policy, diligence/policy.py) and the append-only audit trail of every run."""
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.pool import NullPool

import db.models as m
from agent_runtime.agent import default_registry
from agent_runtime.worker import Worker
from auth.password import get_password_hash
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.support import database as testdb
from tests.support import synthetic_dataroom as DR
from tests.support.diligence_fakes import analyst_gateway

PW = "pw-Roles-12345"


@pytest.fixture
def team(client, monkeypatch, clean_db):
    """One workspace with a member of every global role."""
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)
    client.post("/api/v1/auth/register", json={"email": "lead@example.test", "password": PW, "name": "Lead"})
    h = _login(client, "lead@example.test")
    did = client.post("/api/v1/decisions/", json={"title": "Synthetic deal"}, headers=h).json()["id"]
    s = TestingSessionLocal()
    ws = s.query(m.Decision).filter_by(id=did).one().workspace_id
    heads = {"Analyst": h}
    for role in ("Admin", "Partner", "Principal", "Associate", "Viewer", "Founder"):
        u = m.User(email=f"{role.lower()}@example.test", name=role, role=role, is_active=True,
                   hashed_password=get_password_hash(PW))
        s.add(u); s.flush()
        s.add(m.WorkspaceMembership(workspace_id=ws, user_id=u.id, role="Member"))
        s.commit()
        heads[role] = _login(client, f"{role.lower()}@example.test")
    s.close()
    for name, data in DR.files()[:2]:
        assert client.post(f"/api/v2/decisions/{did}/documents", headers=h,
                           files={"file": (name, data, "application/octet-stream")}).status_code == 201
    return heads, did


def _login(client, email):
    tok = client.post("/api/v1/auth/login", data={"username": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _work():
    gw, _ = analyst_gateway()
    Worker(TestingSessionLocal, gw, registry=default_registry(), worker_id="perm").run_until_idle(5)


def test_role_matrix_for_diligence_runs(client, team):
    H, did = team
    start = lambda h: client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=h, json={})  # noqa: E731
    assert start(H["Viewer"]).status_code == 403
    assert start(H["Founder"]).status_code == 403
    r = start(H["Analyst"])
    assert r.status_code == 202
    run = r.json()["id"]
    _work()
    for role, code in (("Admin", 200), ("Partner", 200), ("Analyst", 200), ("Viewer", 200), ("Founder", 403)):
        assert client.get(f"/api/v2/diligence-runs/{run}", headers=H[role]).status_code == code, role
        assert client.get(f"/api/v2/diligence-runs/{run}/memo", headers=H[role]).status_code == code, role
        assert client.get(f"/api/v2/diligence-runs/{run}/stages/financial", headers=H[role]).status_code == code
    assert client.get(f"/api/v2/decisions/{did}/diligence-runs", headers=H["Founder"]).status_code == 403
    assert client.post(f"/api/v2/diligence-runs/{run}/resume", headers=H["Viewer"]).status_code == 403
    assert client.post(f"/api/v2/diligence-runs/{run}/cancel", headers=H["Viewer"]).status_code == 403


def test_jobs_api_cannot_bypass_the_policy(client, team):
    H, did = team
    r = client.post(f"/api/v2/decisions/{did}/jobs", headers=H["Founder"],
                    json={"agent": "diligence_market", "input": {}})
    assert r.status_code == 403
    job = client.post(f"/api/v2/decisions/{did}/jobs", headers=H["Analyst"],
                      json={"agent": "diligence_market", "input": {}}).json()
    _work()
    assert client.get(f"/api/v2/jobs/{job['id']}", headers=H["Analyst"]).json()["result"] is not None
    assert client.get(f"/api/v2/jobs/{job['id']}", headers=H["Founder"]).json()["result"] is None
    listed = client.get(f"/api/v2/decisions/{did}/jobs", headers=H["Founder"]).json()["items"]
    assert listed and all(j["result"] is None for j in listed)
    run = client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=H["Analyst"], json={}).json()
    assert client.post(f"/api/v2/jobs/{run['job_id']}/cancel", headers=H["Viewer"]).status_code == 403


def test_every_action_is_in_the_audit_trail(client, team):
    H, did = team
    run = client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=H["Analyst"], json={}).json()["id"]
    client.post(f"/api/v2/diligence-runs/{run}/cancel", headers=H["Partner"])
    client.post(f"/api/v2/diligence-runs/{run}/resume", headers=H["Admin"])
    _work()
    client.get(f"/api/v2/diligence-runs/{run}/memo", headers=H["Viewer"])
    client.get(f"/api/v2/diligence-runs/{run}/memo", headers=H["Founder"])
    ev = client.get(f"/api/v2/diligence-runs/{run}/events", headers=H["Admin"]).json()["items"]
    actions = [e["action"] for e in ev]
    for a in ("run_started", "cancel_requested", "status_changed", "run_resumed", "stage_completed",
              "memo_viewed", "access_denied"):
        assert a in actions, a
    assert actions.count("stage_completed") == 10
    assert any(e["actor"].startswith("job:") for e in ev) and any(e["actor"].startswith("user:") for e in ev)
    denied = next(e for e in ev if e["action"] == "access_denied")
    assert denied["detail"] == {"attempted": "read", "role": "Founder"}
    statuses = [(e["detail"]["from"], e["detail"]["to"]) for e in ev if e["action"] == "status_changed"]
    assert ("queued", "cancelled") in statuses and ("running", "succeeded") in statuses


@pytest.mark.parametrize("sql", ["UPDATE diligence_run_events SET action = 'x'", "DELETE FROM diligence_run_events"])
def test_audit_trail_is_append_only(client, team, sql):
    H, did = team
    client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=H["Analyst"], json={})
    eng = create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool)
    try:
        with pytest.raises(ProgrammingError, match="permission denied"):
            with eng.begin() as c:
                c.execute(text(sql))
    finally:
        eng.dispose()
    eng = create_engine(testdb.owner_url(), poolclass=NullPool)
    try:
        with pytest.raises(IntegrityError, match="append-only"):
            with eng.begin() as c:
                c.execute(text(sql))
    finally:
        eng.dispose()


def test_remaining_role_paths(client, team):
    """Review additions: Principal/Associate may start; Founder can neither resume,
    cancel nor read events; Viewer cannot start diligence through the jobs API."""
    H, did = team
    for role in ("Principal", "Associate"):
        assert client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=H[role], json={}).status_code == 202
    run = client.post(f"/api/v2/decisions/{did}/diligence-runs", headers=H["Analyst"], json={}).json()["id"]
    assert client.post(f"/api/v2/diligence-runs/{run}/cancel", headers=H["Founder"]).status_code == 403
    assert client.post(f"/api/v2/diligence-runs/{run}/resume", headers=H["Founder"]).status_code == 403
    assert client.get(f"/api/v2/diligence-runs/{run}/events", headers=H["Founder"]).status_code == 403
    assert client.get(f"/api/v2/diligence-runs/{run}/events", headers=H["Viewer"]).status_code == 200
    assert client.post(f"/api/v2/decisions/{did}/jobs", headers=H["Viewer"],
                       json={"agent": "diligence_market", "input": {}}).status_code == 403
    assert client.post(f"/api/v2/diligence-runs/{run}/cancel", headers=H["Associate"]).status_code == 202
