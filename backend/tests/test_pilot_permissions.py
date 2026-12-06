"""Pilot: investment-team role policy on every endpoint that exposes deal material.
Founder accounts never read deal documents, search, segments, agent results or consumer
intelligence; Viewers are read-only; non-members get 404."""
import uuid

import pytest

import db.models as m
from auth.password import get_password_hash
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.support import synthetic_dataroom as DR

PW = "pw-Pilot-Roles-123"


def _login(client, email):
    return {"Authorization": "Bearer " + client.post("/api/v1/auth/login",
                                                      data={"username": email, "password": PW}).json()["access_token"]}


@pytest.fixture
def deal(client, monkeypatch, clean_db):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)
    s = TestingSessionLocal()
    ws, other = m.Workspace(name="Synthetic Fund"), m.Workspace(name="Other")
    s.add_all([ws, other])
    s.flush()
    H = {}
    for role, w in [("Analyst", ws), ("Viewer", ws), ("Founder", ws), ("Partner", ws), ("Outsider", other)]:
        email = f"{role.lower()}-{uuid.uuid4().hex[:6]}@example.test"
        u = m.User(email=email, name=role, role="Admin" if role == "Outsider" else role, is_active=True,
                   hashed_password=get_password_hash(PW))
        s.add(u)
        s.flush()
        s.add(m.WorkspaceMembership(workspace_id=w.id, user_id=u.id, role="Member"))
        s.commit()
        H[role] = _login(client, email)
    subj = m.DecisionSubject(name=DR.COMPANY)
    s.add(subj)
    s.flush()
    d = m.Decision(workspace_id=ws.id, subject_id=subj.id, title="Synthetic deal")
    s.add(d)
    s.commit()
    did = d.id
    s.close()
    name, data = DR.files()[0]
    up = client.post(f"/api/v2/decisions/{did}/documents", headers=H["Analyst"],
                     files={"file": (name, data, "application/octet-stream")}, data={"provenance": "record"})
    assert up.status_code in (200, 201, 202), up.text
    return H, did, up.json()


def test_founder_and_viewer_restrictions_on_documents(client, deal):
    H, did, v = deal
    name, data = DR.files()[1]
    files = {"file": (name, data, "application/octet-stream")}
    assert client.post(f"/api/v2/decisions/{did}/documents", headers=H["Viewer"], files=files).status_code == 403
    assert client.post(f"/api/v2/decisions/{did}/documents", headers=H["Founder"], files=files).status_code == 403
    for role, code in (("Founder", 403), ("Viewer", 200), ("Analyst", 200), ("Outsider", 404)):
        r = client.post(f"/api/v2/decisions/{did}/search", headers=H[role], json={"query": "revenue"})
        assert r.status_code == code, (role, r.text)
        r = client.get(f"/api/v2/documents/versions/{v['id']}/segments", headers=H[role])
        assert r.status_code == code, (role, r.text)
        r = client.get(f"/api/v2/documents/{v['document_id']}", headers=H[role])
        assert r.status_code == code, (role, r.text)


def test_upload_provenance_is_validated_and_public_consumer_is_reserved(client, deal):
    H, did, v = deal
    name, data = DR.files()[1]
    r = client.post(f"/api/v2/decisions/{did}/documents", headers=H["Analyst"],
                    files={"file": (name, data, "application/octet-stream")}, data={"provenance": "public_consumer"})
    assert r.status_code == 422 and r.json()["code"] == "INVALID_PROVENANCE"
    s = TestingSessionLocal()
    assert s.query(m.DocDocument).one().provenance == "record"
    s.close()


def test_agent_jobs_need_an_investment_team_role(client, deal):
    H, did, _ = deal
    for role in ("Viewer", "Founder"):
        r = client.post(f"/api/v2/decisions/{did}/jobs", headers=H[role],
                        json={"agent": "evidence_extraction", "input": {}})
        assert r.status_code == 403, (role, r.text)


def test_deal_document_list_and_consumer_feed_follow_the_role_policy(client, deal):
    H, did, v = deal
    for role, code in (("Analyst", 200), ("Viewer", 200), ("Founder", 403), ("Outsider", 404)):
        r = client.get(f"/api/v2/decisions/{did}/documents", headers=H[role])
        assert r.status_code == code, (role, r.text)
        r2 = client.get(f"/api/v2/consumer-intel/deals/{did}", headers=H[role])
        assert r2.status_code == code, (role, r2.text)
    items = client.get(f"/api/v2/decisions/{did}/documents", headers=H["Analyst"]).json()["items"]
    assert items[0]["provenance"] == "record" and items[0]["latest"]["status"] in ("ready", "queued")
    assert client.get(f"/api/v2/consumer-intel/deals/{did}", headers=H["Analyst"]).json() == {"company": None}
