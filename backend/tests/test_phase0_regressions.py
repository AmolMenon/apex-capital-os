"""
Phase 0 regression tests.

Each test pins a defect verified in docs/SYSTEM_AUDIT.md (section references in
docstrings). They were written before the fixes and failed against commit
4fe8686 (tag pre-phase-0).
"""
import asyncio
import json
import os

import jwt as pyjwt
import pytest

import db.models as m
from core.config import Settings, settings
from services.llm_provider import (
    DeterministicTestProvider,
    LLMNotConfiguredError,
    LLMProviderException,
    get_llm_provider,
)
from main import app
from tests.conftest import TestingSessionLocal, assert_safe_test_database_url

PASSWORD = "pw-Phase0-123"


# --------------------------------------------------------------------------- helpers
@pytest.fixture(autouse=True)
def _auth_enabled(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)
    yield
    app.dependency_overrides.pop(get_llm_provider, None)


def _tokens(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD, "name": "T"})
    r = client.post("/api/v1/auth/login", data={"username": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()


def _h(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _deal(client, tokens, title="Phase0 Co"):
    r = client.post("/api/v1/decisions/", json={"title": title}, headers=_h(tokens))
    assert r.status_code == 200, r.text
    return r.json()


def _upload(client, tokens, deal_id, filename, content: bytes):
    return client.post(
        f"/api/v1/decisions/{deal_id}/upload",
        files={"file": (filename, content, "text/plain")},
        headers=_h(tokens),
    )


class StubProvider:
    """Echoes the first sentence of the chunk back as a verbatim-span claim."""

    def __init__(self, fail_with: Exception = None):
        self.calls = 0
        self.fail_with = fail_with

    def generate_structured(self, system_prompt, user_prompt, schema, model_name=None, **kwargs):
        self.calls += 1
        if self.fail_with:
            raise self.fail_with
        text = user_prompt.split("Text to analyze:", 1)[-1].strip()
        sentence = text.split(".")[0].strip()
        return {"items": [{
            "statement": sentence,
            "category": "Revenue",
            "provenance_type": "Hard Evidence",
            "quoted_evidence_span": sentence,
            "confidence_score": 90,
        }]}, {"input": 10, "output": 5}


# --------------------------------------------------------------------------- auth (§8 S2, S4, S10)
def test_register_ignores_client_supplied_role(client):
    r = client.post("/api/v1/auth/register", json={
        "email": "wannabe-admin@p0.io", "password": PASSWORD, "name": "X", "role": "Admin"})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == m.RoleEnum.ANALYST.value


def test_malformed_bearer_token_returns_401_not_500(client):
    for header in ("Bearer garbage", "Bearer a.b", "Bearer "):
        r = client.get("/api/v1/auth/me", headers={"Authorization": header})
        assert r.status_code == 401, (header, r.status_code, r.text)


def test_tokens_are_signed_with_configured_secret(client):
    t = _tokens(client, "secret@p0.io")
    claims = pyjwt.decode(t["access_token"], settings.JWT_SECRET_KEY, algorithms=["HS256"])
    assert claims["type"] == "access"


def test_refresh_endpoint_rotates_tokens(client):
    t = _tokens(client, "refresh@p0.io")
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/auth/me", headers=_h(r.json())).status_code == 200
    # an access token must not be accepted as a refresh token
    bad = client.post("/api/v1/auth/refresh", json={"refresh_token": t["access_token"]})
    assert bad.status_code == 401


def test_users_list_requires_admin(client):
    t = _tokens(client, "analyst-users@p0.io")
    assert client.get("/api/v1/users/", headers=_h(t)).status_code == 403


# --------------------------------------------------------------------------- deal creation (§2.6 #5-7)
def test_create_deal_keeps_title_and_seeds_no_fabricated_content(client):
    t = _tokens(client, "creator@p0.io")
    deal = _deal(client, t, title="TestCo Seed")
    assert deal["title"] == "TestCo Seed"
    did = deal["id"]
    assert client.get(f"/api/v1/decisions/{did}/evidence", headers=_h(t)).json() == []
    assert client.get(f"/api/v1/decisions/{did}/work-queue", headers=_h(t)).json()["work_queue"] == []
    db = TestingSessionLocal()
    try:
        assert db.query(m.EvidenceConflict).filter_by(decision_id=did).count() == 0
        assert db.query(m.ReviewRun).filter_by(decision_id=did).count() == 0
        assert db.query(m.DomainEvent).filter_by(decision_id=did).count() == 0
    finally:
        db.close()


def test_create_deal_from_startup_name_still_supported(client):
    t = _tokens(client, "onboard@p0.io")
    r = client.post("/api/v1/decisions/", json={"startup_name": "Acme Robotics"}, headers=_h(t))
    assert r.status_code == 200
    assert r.json()["subject"]["name"] == "Acme Robotics"


# --------------------------------------------------------------------------- upload (§8 S1)
def test_upload_does_not_use_client_filename_as_path(client):
    t = _tokens(client, "upload@p0.io")
    did = _deal(client, t)["id"]
    # Pre-fix this resolved to /nonexistent_dir_xyz/evil.txt and crashed with 500.
    r = _upload(client, t, did, "../nonexistent_dir_xyz/evil.txt", b"Revenue was 2M.\n")
    assert r.status_code == 200, r.text
    assert r.json()["filename"] == "evil.txt"


def test_upload_rejects_unsupported_type_without_orphan_document(client):
    t = _tokens(client, "upload2@p0.io")
    did = _deal(client, t)["id"]
    r = _upload(client, t, did, "payload.exe", b"MZ....")
    assert r.status_code == 415
    db = TestingSessionLocal()
    try:
        assert db.query(m.Document).filter_by(decision_id=did).count() == 0
    finally:
        db.close()


def test_upload_rejects_oversized_file(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 16)
    t = _tokens(client, "upload3@p0.io")
    did = _deal(client, t)["id"]
    r = _upload(client, t, did, "big.txt", b"x" * 1024)
    assert r.status_code == 413


def test_add_evidence_uses_path_decision_not_body(client):
    a, b = _tokens(client, "idor-a@p0.io"), _tokens(client, "idor-b@p0.io")
    da, db_ = _deal(client, a)["id"], _deal(client, b)["id"]
    r = client.post(f"/api/v1/decisions/{da}/evidence", headers=_h(a), json={
        "title": "note", "evidence_type": "note", "decision_id": db_})
    assert r.status_code == 200, r.text
    assert r.json()["decision_id"] == da


def test_null_workspace_decision_not_accessible_to_non_admin(client):
    t = _tokens(client, "nullws@p0.io")
    db = TestingSessionLocal()
    try:
        subj = m.DecisionSubject(name="Orphan")
        db.add(subj); db.commit()
        d = m.Decision(subject_id=subj.id, title="Orphan", workspace_id=None, domain_pack_id="venture_capital")
        db.add(d); db.commit()
        did = d.id
    finally:
        db.close()
    assert client.get(f"/api/v1/decisions/{did}", headers=_h(t)).status_code == 404


# --------------------------------------------------------------------------- extraction (§2.6 #9)
def test_extract_claims_succeeds_and_verifies_spans(client):
    t = _tokens(client, "extract@p0.io")
    did = _deal(client, t)["id"]
    doc = _upload(client, t, did, "deck.txt", b"ARR is 2M dollars.\n\nNRR is 140 percent.\n").json()
    stub = StubProvider()
    app.dependency_overrides[get_llm_provider] = lambda: stub
    r = client.post(f"/api/v1/decisions/{did}/documents/{doc['document_id']}/extract-claims", headers=_h(t))
    assert r.status_code == 200, r.text
    assert r.json()["extracted_claims"] == 2
    claims = client.get(f"/api/v1/decisions/{did}/claims", headers=_h(t)).json()
    assert {c["verification_status"] for c in claims} == {"Verified"}


def test_extract_claims_processes_every_chunk(client):
    t = _tokens(client, "extract-all@p0.io")
    did = _deal(client, t)["id"]
    body = "\n\n".join(f"Metric {i} is {i}." for i in range(6)).encode()
    doc = _upload(client, t, did, "long.txt", body).json()
    stub = StubProvider()
    app.dependency_overrides[get_llm_provider] = lambda: stub
    r = client.post(f"/api/v1/decisions/{did}/documents/{doc['document_id']}/extract-claims", headers=_h(t))
    assert r.status_code == 200, r.text
    assert stub.calls == 6  # previously hard-capped at 3


def test_llm_errors_are_sanitised(client):
    t = _tokens(client, "sanitise@p0.io")
    did = _deal(client, t)["id"]
    doc = _upload(client, t, did, "d.txt", b"ARR is 2M.\n").json()
    app.dependency_overrides[get_llm_provider] = lambda: StubProvider(
        fail_with=LLMProviderException("boom https://x?key=SECRETKEY123"))
    r = client.post(f"/api/v1/decisions/{did}/documents/{doc['document_id']}/extract-claims", headers=_h(t))
    assert r.status_code == 502
    assert "SECRETKEY123" not in r.text


# --------------------------------------------------------------------------- honest LLM behaviour (§4.3)
def test_investor_review_returns_503_when_llm_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    t = _tokens(client, "review@p0.io")
    did = _deal(client, t)["id"]
    r = client.post(f"/api/v1/decisions/{did}/investor_review", headers=_h(t))
    assert r.status_code == 503, r.text
    assert "AcmeCorp" not in r.text and "LLM_NOT_CONFIGURED" in r.text


def test_test_provider_cannot_be_used_outside_test_env(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(RuntimeError):
        DeterministicTestProvider()
    monkeypatch.setattr(settings, "APEX_LLM_MODE", "test")
    with pytest.raises(LLMNotConfiguredError):
        get_llm_provider()


def test_llm_api_key_sent_in_header_not_url(monkeypatch):
    from unittest.mock import MagicMock, patch
    from services.llm_provider import LLMProvider

    monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
    monkeypatch.setenv("GEMINI_API_KEY", "SECRETKEY123")
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": "{\"ok\": true}"}]}}], "usageMetadata": {}}
    with patch("services.llm_provider.requests.post", return_value=resp) as post:
        LLMProvider().generate_structured("s", "u", {"type": "object"})
    url = post.call_args.args[0]
    assert "SECRETKEY123" not in url and "key=" not in url
    assert post.call_args.kwargs["headers"]["x-goog-api-key"] == "SECRETKEY123"


# --------------------------------------------------------------------------- reasoning runs (§2.6 #11-12)
def test_evaluate_adaptive_without_domain_pack_is_a_clean_4xx(client):
    t = _tokens(client, "adaptive@p0.io")
    did = _deal(client, t)["id"]
    app.dependency_overrides[get_llm_provider] = lambda: StubProvider()
    r = client.post(f"/api/v1/decisions/{did}/evaluate_adaptive", headers=_h(t))
    assert r.status_code == 409, r.text
    db = TestingSessionLocal()
    try:
        assert db.query(m.ReasoningRun).filter_by(decision_id=did, status="Running").count() == 0
    finally:
        db.close()


def test_failed_adaptive_run_is_marked_failed_and_does_not_block_retry(client):
    t = _tokens(client, "adaptive-fail@p0.io")
    did = _deal(client, t)["id"]
    db = TestingSessionLocal()
    try:
        # The pack is reference data seeded by migration d2b1e3f4a5c6; the agent is
        # test configuration. Ensure each independently.
        if not db.query(m.DomainPack).filter_by(id="venture_capital").first():
            db.add(m.DomainPack(id="venture_capital", name="VC", description="test", config_json="{}"))
            db.flush()
        if not db.query(m.ReasoningAgent).filter_by(id="p0_analyst").first():
            db.add(m.ReasoningAgent(id="p0_analyst", domain_pack_id="venture_capital", name="Analyst", system_prompt="x", capabilities_json="{}"))
        db.commit()
    finally:
        db.close()
    app.dependency_overrides[get_llm_provider] = lambda: StubProvider(fail_with=LLMProviderException("down"))
    first = client.post(f"/api/v1/decisions/{did}/evaluate_adaptive", headers=_h(t))
    second = client.post(f"/api/v1/decisions/{did}/evaluate_adaptive", headers=_h(t))
    assert first.status_code == 502, first.text
    assert second.status_code == 502, second.text  # not "already running"
    db = TestingSessionLocal()
    try:
        statuses = [r.status for r in db.query(m.ReasoningRun).filter_by(decision_id=did)]
        assert statuses and set(statuses) == {"Failed"}
    finally:
        db.close()


def test_human_decision_can_be_revised(client):
    t = _tokens(client, "ic@p0.io")
    did = _deal(client, t)["id"]
    # M9: a self-registered analyst may not record the deal decision; a partner may, and may revise it.
    r = client.post(f"/api/v1/decisions/{did}/human_decision", headers=_h(t),
                    json={"human_final_decision": "PASS", "human_rationale": "because"})
    assert r.status_code == 403, r.text
    from tests.conftest import TestingSessionLocal
    import db.models as m
    s = TestingSessionLocal()
    s.query(m.User).filter_by(email="ic@p0.io").update({"role": "Partner"})
    s.commit()
    s.close()
    for verdict in ("PASS", "INVEST"):
        r = client.post(f"/api/v1/decisions/{did}/human_decision", headers=_h(t),
                        json={"human_final_decision": verdict, "human_rationale": "because"})
        assert r.status_code == 200, r.text
    latest = client.get(f"/api/v1/decisions/{did}/human_decision", headers=_h(t)).json()
    assert latest["human_final_decision"] == "INVEST"


# --------------------------------------------------------------------------- simulated endpoints (§4.3)
def test_simulated_endpoints_no_longer_fabricate(client):
    t = _tokens(client, "sim@p0.io")
    did = _deal(client, t)["id"]
    assert client.get(f"/api/v1/decisions/{did}/compare?v1=1&v2=2", headers=_h(t)).status_code == 501
    r = client.post(f"/api/v1/decisions/{did}/action-plans", headers=_h(t), json={"milestones": []})
    assert r.status_code == 200 and json.loads(r.json()["milestones_json"]) == []
    home = client.get(f"/api/v1/decisions/{did}/founder-home", headers=_h(t)).json()
    assert home.get("progress_since_last_upload") is None


def test_similarity_is_scoped_to_workspace_and_not_scored(client):
    from services.similarity_service import SimilarityService
    a, b = _tokens(client, "sim-a@p0.io"), _tokens(client, "sim-b@p0.io")
    da, db_id = _deal(client, a)["id"], _deal(client, b, title="Other fund deal")["id"]
    s = TestingSessionLocal()
    try:
        s.query(m.Decision).filter_by(id=db_id).update({"status": "Completed"}); s.commit()
        results = SimilarityService.get_similar_decisions(s, da)
    finally:
        s.close()
    assert all(r["decision_id"] != db_id for r in results)
    assert all("similarity_score" not in r for r in results)


def test_escalation_treats_resolved_conflicts_case_insensitively():
    from services.escalation_policy_service import EscalationPolicyService

    class C:  # minimal conflict stand-in
        id, resolution_status, claim_a_id, claim_b_id = 1, "RESOLVED", 1, 2

    assert not EscalationPolicyService.is_unresolved(C())


# --------------------------------------------------------------------------- streaming & dev server (§2.5, §3.2)
def test_event_stream_requires_auth(client):
    assert client.get("/api/v1/events/stream").status_code == 401


def test_sse_payload_is_json_encoded():
    from routes.events import format_sse_event
    msg = format_sse_event({"id": 1, "metadata": {"a": "b"}})
    assert json.loads(msg["data"]) == {"id": 1, "metadata": {"a": "b"}}


def test_demo_connectors_disabled_by_default():
    assert Settings(_env_file=None).ENABLE_DEMO_CONNECTORS is False


def test_connector_loop_yields_even_when_connectors_fail(monkeypatch):
    from core.connectors import runner

    class Broken:
        connector_name = "broken"

        async def execute(self):
            raise RuntimeError("boom")

    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(runner.asyncio, "sleep", fake_sleep)
    asyncio.run(runner.connector_loop([Broken()], max_cycles=3))
    assert len(sleeps) >= 3  # the loop always awaits, so it cannot starve the event loop


# --------------------------------------------------------------------------- configuration guards
def test_production_rejects_test_llm_mode_and_demo_connectors():
    base = dict(_env_file=None, APP_ENV="production", ENABLE_AUTH=True, ENABLE_WORKSPACES=True,
                CORS_ORIGINS="https://app.example", JWT_SECRET_KEY="x" * 40, APEX_LLM_MODE="live",
                REGISTRATION_MODE="closed", BUDGET_DEFAULT_MONTHLY_COST_USD=50.0)   # M9: both required
    Settings(**base)  # valid
    with pytest.raises(ValueError):
        Settings(**{**base, "APEX_LLM_MODE": "test"})
    with pytest.raises(ValueError):
        Settings(**{**base, "ENABLE_DEMO_CONNECTORS": True})


def test_test_database_guard_refuses_non_test_urls():
    assert_safe_test_database_url("sqlite:///./test_apex_capital.db")
    with pytest.raises(RuntimeError):
        assert_safe_test_database_url("postgresql://u:p@prod-host/apex_staging")
