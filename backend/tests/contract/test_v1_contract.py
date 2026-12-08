"""Golden v1 API contract tests (Phase 1 plan, Stage 1.0a).

Two goldens, both **recorded against unmodified main @ e19d756** (the Phase 0
merge) and replayed on every later commit:

* ``golden/openapi_v1.json``: the full OpenAPI document of the v1 API (every
  path, method, parameter, request/response schema).
* ``golden/v1_walkthrough.json``: a scripted end-to-end walkthrough touching
  every mounted v1 endpoint family (auth, users, decisions, evidence, extraction,
  reasoning, execution, investor review, events). For each call it records the
  HTTP status and the response body, with only volatile values normalised:
  identifiers, timestamps, tokens and hashes.

Any difference fails. Intentional v1 changes need the goldens re-recorded
(``APEX_WRITE_GOLDEN=1``) in a reviewed commit that explains the change.

Only synthetic data is used.
"""
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.openapi.utils import get_openapi

from core.config import settings
from main import app
from services.llm_provider import get_llm_provider

GOLDEN_DIR = Path(__file__).parent / "golden"
WRITE = os.environ.get("APEX_WRITE_GOLDEN") == "1"
PASSWORD = "pw-Contract-123"

_ISO_DT = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$")
_VOLATILE_KEYS = {"access_token", "refresh_token", "content_hash", "run_key", "evaluation_run_id",
                  "trigger_fingerprint", "generated_at", "timestamp"}
_JSON_STRING_KEYS = {"approvers_json"}


def _is_id_key(key):
    # `actor` holds the acting user's id as a string in domain events.
    return key in ("id", "actor") or key.endswith("_id") or key.endswith("_ids")


def normalise(value, key=None):
    if isinstance(value, dict):
        return {k: normalise(v, k) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [normalise(v, key) for v in value]
    if key in _VOLATILE_KEYS:
        return f"<{key}>" if value is not None else None
    if key in _JSON_STRING_KEYS and isinstance(value, str):
        # server-written JSON text (M9: approvers are set by the server); normalise the ids inside it
        return json.dumps(normalise(json.loads(value)), sort_keys=True)
    if key is not None and _is_id_key(key) and isinstance(value, int) and not isinstance(value, bool):
        return "<id>"
    if isinstance(value, str) and _ISO_DT.match(value):
        return "<datetime>"
    if isinstance(value, str) and key is not None and _is_id_key(key) and value.isdigit():
        return "<id>"
    return value


def _compare_or_write(name, actual):
    path = GOLDEN_DIR / name
    if WRITE:
        GOLDEN_DIR.mkdir(exist_ok=True)
        path.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n")
        pytest.skip(f"wrote golden {path.name}")
    expected = json.loads(path.read_text())
    assert actual == expected, f"v1 contract changed vs {path.name}; see diff above"


def _set_role(email, role):
    from db.models import User
    from tests.conftest import TestingSessionLocal

    s = TestingSessionLocal()
    s.query(User).filter_by(email=email).one().role = role
    s.commit()
    s.close()


# --------------------------------------------------------------------------- OpenAPI
def test_v1_openapi_document_is_unchanged():
    doc = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    # The v1 contract: every non-v2 path, exactly. Phase 2b adds /api/v2 alongside it,
    # so v2 paths and v2-only component schemas are excluded; every v1 path and every
    # schema in the golden must still match exactly.
    doc["paths"] = {p: v for p, v in doc["paths"].items()
                    if p != "/api/v1/route_admin_only" and not p.startswith("/api/v2/")}
    if not WRITE:
        golden = json.loads((GOLDEN_DIR / "openapi_v1.json").read_text())
        schemas = doc.get("components", {}).get("schemas", {})
        doc["components"]["schemas"] = {k: v for k, v in schemas.items()
                                         if k in golden["components"]["schemas"]}
    _compare_or_write("openapi_v1.json", json.loads(json.dumps(doc, sort_keys=True)))


# --------------------------------------------------------------------------- walkthrough
class _StubExtraction:
    """Echoes each chunk's first sentence as a verbatim-span claim (no network)."""

    def generate_structured(self, system_prompt, user_prompt, schema, model_name=None, **kwargs):
        text = user_prompt.split("Text to analyze:", 1)[-1].strip()
        sentence = text.split(".")[0].strip()
        return {"items": [{
            "statement": sentence, "category": "Revenue", "provenance_type": "Hard Evidence",
            "quoted_evidence_span": sentence, "confidence_score": 90,
        }]}, {"input": 10, "output": 5}


def test_v1_walkthrough_responses_are_unchanged(client, monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)
    log = []

    def call(label, method, url, **kw):
        r = client.request(method, url, **kw)
        try:
            body = r.json()
        except ValueError:
            body = {"<non-json>": r.text[:200]}
        log.append({"step": label, "status": r.status_code, "body": normalise(body)})
        return r

    try:
        # --- auth
        call("register", "POST", "/api/v1/auth/register",
             json={"email": "contract.analyst@example.test", "password": PASSWORD, "name": "Contract Analyst",
                   "role": "Admin"})
        call("register_duplicate", "POST", "/api/v1/auth/register",
             json={"email": "contract.analyst@example.test", "password": PASSWORD, "name": "Dup"})
        call("login_bad_password", "POST", "/api/v1/auth/login",
             data={"username": "contract.analyst@example.test", "password": "wrong"})
        tok = call("login", "POST", "/api/v1/auth/login",
                   data={"username": "contract.analyst@example.test", "password": PASSWORD}).json()
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        call("me", "GET", "/api/v1/auth/me", headers=h)
        call("me_unauthenticated", "GET", "/api/v1/auth/me")
        call("me_malformed_token", "GET", "/api/v1/auth/me", headers={"Authorization": "Bearer garbage"})
        call("refresh", "POST", "/api/v1/auth/refresh", json={"refresh_token": tok["refresh_token"]})
        call("refresh_with_access_token", "POST", "/api/v1/auth/refresh", json={"refresh_token": tok["access_token"]})

        # --- users (platform admin only)
        call("users_list_as_analyst", "GET", "/api/v1/users/", headers=h)

        # --- decisions
        call("create_missing_title", "POST", "/api/v1/decisions/", json={}, headers=h)
        deal = call("create", "POST", "/api/v1/decisions/", json={"title": "Contract Robotics Seed"}, headers=h).json()
        call("create_from_startup_name", "POST", "/api/v1/decisions/", json={"startup_name": "Contract Bio"}, headers=h)
        did = deal["id"]
        call("list", "GET", "/api/v1/decisions/", headers=h)
        call("get", "GET", f"/api/v1/decisions/{did}", headers=h)
        call("get_missing", "GET", "/api/v1/decisions/999999", headers=h)
        call("patch_status", "PATCH", f"/api/v1/decisions/{did}/status?status=Diligence", headers=h)
        call("timeline_empty", "GET", f"/api/v1/decisions/{did}/timeline", headers=h)
        call("compare", "GET", f"/api/v1/decisions/{did}/compare?v1=1&v2=2", headers=h)
        call("executive_summary", "GET", f"/api/v1/decisions/{did}/executive-summary", headers=h)
        call("work_queue", "GET", f"/api/v1/decisions/{did}/work-queue", headers=h)
        call("founder_home_empty", "GET", f"/api/v1/decisions/{did}/founder-home", headers=h)

        # --- evidence & documents
        call("evidence_empty", "GET", f"/api/v1/decisions/{did}/evidence", headers=h)
        call("add_evidence", "POST", f"/api/v1/decisions/{did}/evidence", headers=h,
             json={"title": "Synthetic note", "evidence_type": "note", "decision_id": 999999})
        call("upload_unsupported", "POST", f"/api/v1/decisions/{did}/upload", headers=h,
             files={"file": ("payload.exe", b"MZ..", "application/octet-stream")})
        doc = call("upload", "POST", f"/api/v1/decisions/{did}/upload", headers=h,
                   files={"file": ("../deck.txt", b"ARR is 2M dollars.\n\nNRR is 140 percent.\n", "text/plain")}).json()
        call("slide_review", "GET", f"/api/v1/decisions/{did}/slide-review", headers=h)
        app.dependency_overrides[get_llm_provider] = lambda: _StubExtraction()
        call("extract_claims", "POST",
             f"/api/v1/decisions/{did}/documents/{doc['document_id']}/extract-claims", headers=h)
        app.dependency_overrides.pop(get_llm_provider, None)
        call("claims", "GET", f"/api/v1/decisions/{did}/claims", headers=h)
        call("evidence_after_upload", "GET", f"/api/v1/decisions/{did}/evidence", headers=h)
        call("founder_home", "GET", f"/api/v1/decisions/{did}/founder-home", headers=h)

        # --- IC decision (record, revise)
        call("human_decision_missing", "GET", f"/api/v1/decisions/{did}/human_decision", headers=h)
        # M9: only a Partner or Admin records the deal decision. The analyst is refused; the same account is then
        # promoted (the role is re-read on every request) and records and revises it, with server-set approvers.
        call("human_decision_as_analyst", "POST", f"/api/v1/decisions/{did}/human_decision", headers=h,
             json={"human_final_decision": "PASS", "human_rationale": "Synthetic rationale"})
        _set_role("contract.analyst@example.test", "Partner")
        call("human_decision_pass", "POST", f"/api/v1/decisions/{did}/human_decision", headers=h,
             json={"human_final_decision": "PASS", "human_rationale": "Synthetic rationale"})
        call("human_decision_invest", "POST", f"/api/v1/decisions/{did}/human_decision", headers=h,
             json={"human_final_decision": "INVEST", "human_rationale": "Revised synthetic rationale"})
        call("human_decision_latest", "GET", f"/api/v1/decisions/{did}/human_decision", headers=h)
        call("timeline", "GET", f"/api/v1/decisions/{did}/timeline", headers=h)

        # --- reasoning (no agents configured)
        call("run_status", "GET", f"/api/v1/decisions/{did}/status", headers=h)
        call("evaluation_get", "GET", f"/api/v1/decisions/{did}/evaluate", headers=h)
        call("adaptive_trace", "GET", f"/api/v1/decisions/{did}/adaptive-trace/claim/1", headers=h)

        # --- execution
        call("action_plans", "POST", f"/api/v1/decisions/{did}/action-plans", headers=h, json={"milestones": []})

        # --- LLM-backed endpoints without an LLM configured
        monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
        monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        call("investor_review_without_llm", "POST", f"/api/v1/decisions/{did}/investor_review", headers=h)
        call("evaluate_adaptive_without_llm", "POST", f"/api/v1/decisions/{did}/evaluate_adaptive", headers=h)

        # --- archive last (changes status)
        call("archive_missing_outcome", "POST", f"/api/v1/decisions/{did}/archive", headers=h)
        call("archive", "POST", f"/api/v1/decisions/{did}/archive?actual_outcome=Passed", headers=h)

        # --- cross-workspace isolation and unauthenticated access
        call("register_other", "POST", "/api/v1/auth/register",
             json={"email": "contract.other@example.test", "password": PASSWORD, "name": "Other Fund"})
        other = call("login_other", "POST", "/api/v1/auth/login",
                     data={"username": "contract.other@example.test", "password": PASSWORD}).json()
        ho = {"Authorization": f"Bearer {other['access_token']}"}
        call("other_workspace_get", "GET", f"/api/v1/decisions/{did}", headers=ho)
        call("other_workspace_claims", "GET", f"/api/v1/decisions/{did}/claims", headers=ho)
        call("other_workspace_list", "GET", "/api/v1/decisions/", headers=ho)
        call("decision_unauthenticated", "GET", f"/api/v1/decisions/{did}")
        call("events_unauthenticated", "GET", "/api/v1/events/stream")
    finally:
        app.dependency_overrides.pop(get_llm_provider, None)

    _compare_or_write("v1_walkthrough.json", log)
