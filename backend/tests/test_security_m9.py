"""M9 security fixes: regression tests (docs/SECURITY_ASSESSMENT.md). Synthetic data; no network."""
from __future__ import annotations

import json
import uuid

import pytest

from core.config import Settings, settings
from tests.test_ci_api import team  # noqa: F401  (fixture)

PROD = dict(_env_file=None, APP_ENV="production", ENABLE_AUTH=True, ENABLE_WORKSPACES=True,
            CORS_ORIGINS="https://app.example.test", JWT_SECRET_KEY="x" * 40, APEX_LLM_MODE="live",
            REGISTRATION_MODE="closed", BUDGET_DEFAULT_MONTHLY_COST_USD=50.0)


# ------------------------------------------------------------------------------------------------ configuration
def test_production_requires_closed_or_domain_registration_and_a_default_budget():
    Settings(**PROD)
    with pytest.raises(ValueError, match="REGISTRATION_MODE=open"):
        Settings(**{**PROD, "REGISTRATION_MODE": "open"})
    with pytest.raises(ValueError, match="REGISTRATION_ALLOWED_DOMAINS"):
        Settings(**{**PROD, "REGISTRATION_MODE": "domain"})
    Settings(**{**PROD, "REGISTRATION_MODE": "domain", "REGISTRATION_ALLOWED_DOMAINS": "fund.example"})
    with pytest.raises(ValueError, match="BUDGET_DEFAULT_MONTHLY_COST_USD"):
        Settings(**{**PROD, "BUDGET_DEFAULT_MONTHLY_COST_USD": None})


def test_auth_cannot_be_disabled_outside_development_and_jwt_algorithm_is_pinned():
    with pytest.raises(ValueError, match="APP_ENV must be"):
        Settings(_env_file=None, APP_ENV="prod")                        # a typo no longer means "development"
    with pytest.raises(ValueError, match="JWT_ALGORITHM"):
        Settings(_env_file=None, JWT_ALGORITHM="none")
    with pytest.raises(ValueError, match="ENABLE_AUTH=False"):
        Settings(**{**PROD, "ENABLE_AUTH": False})


# ------------------------------------------------------------------------------------------------ registration
def test_registration_modes_and_password_policy(client, monkeypatch):
    def reg(email, pw="Synthetic-pass-123"):
        return client.post("/api/v1/auth/register", json={"email": email, "password": pw, "name": "S"})

    assert reg(f"short-{uuid.uuid4().hex[:6]}@example.test", "short").status_code == 422
    assert reg(f"long-{uuid.uuid4().hex[:6]}@example.test", "é" * 40).status_code == 422   # 80 bytes > 72
    monkeypatch.setattr(settings, "REGISTRATION_MODE", "closed")
    assert reg(f"c-{uuid.uuid4().hex[:6]}@example.test").status_code == 403
    monkeypatch.setattr(settings, "REGISTRATION_MODE", "domain")
    monkeypatch.setattr(settings, "REGISTRATION_ALLOWED_DOMAINS", "fund.example, @partners.example")
    assert reg(f"d-{uuid.uuid4().hex[:6]}@example.test").status_code == 403
    assert reg(f"d-{uuid.uuid4().hex[:6]}@Fund.Example").status_code == 200
    assert reg(f"d-{uuid.uuid4().hex[:6]}@partners.example").status_code == 200


# ------------------------------------------------------------------------------------------------ login throttle
def test_failed_logins_are_throttled_per_account_and_success_clears_the_count(client, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_MAX_FAILURES", 3)
    email, pw = f"t-{uuid.uuid4().hex[:6]}@example.test", "Synthetic-pass-123"
    assert client.post("/api/v1/auth/register", json={"email": email, "password": pw, "name": "T"}).status_code == 200

    def login(p):
        return client.post("/api/v1/auth/login", data={"username": email, "password": p})

    assert login("wrong-1").status_code == 401
    assert login(pw).status_code == 200                                     # success clears the account count
    for i in range(3):
        assert login(f"wrong-{i}").status_code == 401
    r = login(pw)                                                           # even the right password waits now
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    # an unknown account is throttled the same way (no hint that it does not exist)
    ghost = f"ghost-{uuid.uuid4().hex[:6]}@example.test"
    codes = [client.post("/api/v1/auth/login", data={"username": ghost, "password": "x"}).status_code
             for _ in range(4)]
    assert codes == [401, 401, 401, 429]


# ------------------------------------------------------------------------------------------------ v1 decision
def test_only_partners_record_the_deal_decision_and_approvers_come_from_the_server(client, team):  # noqa: F811
    H, _ = team
    did = client.post("/api/v1/decisions/", headers=H["Analyst"], json={"title": "Synthetic Co"}).json()["id"]
    body = {"human_final_decision": "INVEST", "human_rationale": "synthetic",
            "approvers_json": json.dumps([{"name": "Someone Else"}])}
    assert client.post(f"/api/v1/decisions/{did}/human_decision", headers=H["Analyst"], json=body).status_code == 403
    assert client.post(f"/api/v1/decisions/{did}/human_decision", headers=H["Partner"],
                       json={**body, "human_final_decision": "APPROVED"}).status_code == 422
    r = client.post(f"/api/v1/decisions/{did}/human_decision", headers=H["Partner"], json=body)
    assert r.status_code == 200, r.text
    rec = client.get(f"/api/v1/decisions/{did}/human_decision", headers=H["Analyst"]).json()
    approvers = json.loads(rec["approvers_json"])
    assert [a["role"] for a in approvers] == ["Partner"] and approvers[0]["name"] != "Someone Else"


def test_legacy_status_is_validated_and_audited(client, team):  # noqa: F811
    from tests.conftest import TestingSessionLocal
    import db.models as m

    H, _ = team
    did = client.post("/api/v1/decisions/", headers=H["Analyst"], json={"title": "Synthetic Co"}).json()["id"]
    for bad in ("", "x" * 41, "<script>", "Closed; DROP"):
        assert client.patch(f"/api/v1/decisions/{did}/status", headers=H["Analyst"],
                            params={"status": bad}).status_code == 422
    assert client.patch(f"/api/v1/decisions/{did}/status", headers=H["Analyst"],
                        params={"status": "Diligence"}).status_code == 200
    s = TestingSessionLocal()
    ev = s.query(m.DomainEvent).filter_by(decision_id=did, event_type="DecisionStatusChanged").all()
    s.close()
    assert len(ev) == 1 and json.loads(ev[0].metadata_json)["to"] == "Diligence"


# ------------------------------------------------------------------------------------------------ v1 model calls
def test_v1_gateway_calls_are_budgeted_and_recorded():
    from llm_gateway.gateway import GatewayLLMProvider
    from types import SimpleNamespace

    seen = {}

    class Gw:
        def generate(self, req, *, recorder=None, budget=None):
            seen.update(recorder=recorder, budget=budget)
            return SimpleNamespace(data={"ok": 1}, usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                                   latency_ms=1, provider="p", model="m", cost_usd=0.0)

    p = GatewayLLMProvider(Gw())
    p.generate_structured("s", "u", {})
    assert seen == {"recorder": None, "budget": None}                       # unbound: as before
    p.bind_workspace(7, session_factory=lambda: None)
    p.generate_structured("s", "u", {})
    assert seen["budget"] is not None and seen["budget"].workspace_id == 7 and callable(seen["recorder"])


def test_a_deal_without_a_workspace_cannot_make_a_live_v1_call():
    from fastapi import HTTPException
    from llm_gateway.gateway import GatewayLLMProvider
    from routes._llm import decision_llm_provider
    from types import SimpleNamespace

    with pytest.raises(HTTPException) as e:
        decision_llm_provider(SimpleNamespace(workspace_id=None), GatewayLLMProvider(object()))
    assert e.value.status_code == 409
    stub = object()                                                         # a non-gateway (test) provider passes
    assert decision_llm_provider(SimpleNamespace(workspace_id=None), stub) is stub


# ------------------------------------------------------------------------------------------------ headers
def test_security_headers_on_api_responses(client):
    r = client.get("/api/v1/health/liveness")
    if r.status_code == 404:
        r = client.get("/api/v1/health/readiness")
    for k, v in (("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer")):
        assert r.headers.get(k) == v
