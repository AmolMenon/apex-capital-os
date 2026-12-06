"""Consumer intelligence v2 API: portfolio-wide configuration, the approval workflow,
the website allowlist review, manual import and alert-email ingestion, coverage, the
monthly report and processing hand-off, role policy, tenant isolation and audit."""
import json
import uuid

import pytest
from sqlalchemy import text

import db.models as m
from auth.password import get_password_hash
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.support.ci_mock import socket_guard
from tests.test_ci_units import _eml

PW = "pw-Consumer-12345"
ROLES = ("Admin", "Partner", "Principal", "Associate", "Analyst", "Viewer", "Founder")


def _login(client, email):
    tok = client.post("/api/v1/auth/login", data={"username": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def team(client, monkeypatch, clean_db):
    """Workspace 1 with one member per role (two Partners), and an outsider in workspace 2."""
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)
    s = TestingSessionLocal()
    ws1, ws2 = m.Workspace(name="Synthetic Fund"), m.Workspace(name="Other Fund")
    s.add_all([ws1, ws2])
    s.flush()
    H = {}
    for name, role, ws in [*[(r, r, ws1) for r in ROLES], ("Partner2", "Partner", ws1), ("Outsider", "Admin", ws2)]:
        email = f"{name.lower()}-{uuid.uuid4().hex[:6]}@example.test"
        u = m.User(email=email, name=name, role=role, is_active=True, hashed_password=get_password_hash(PW))
        s.add(u)
        s.flush()
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Member"))
        s.commit()
        H[name] = _login(client, email)
    ids = (ws1.id, ws2.id)
    s.close()
    with socket_guard() as attempts:
        yield H, ids
    assert not attempts


def _company(client, h, ws, slug="zentora", name="Zentora (synthetic)"):
    r = client.post("/api/v2/consumer-intel/companies", headers=h, json={"workspace_id": ws, "name": name, "slug": slug})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _terms(client, h, cid, **kinds):
    terms = [{"kind": k, "value": v} for k, vs in kinds.items() for v in vs]
    r = client.post(f"/api/v2/consumer-intel/companies/{cid}/terms", headers=h, json={"terms": terms})
    assert r.status_code == 201, r.text


def test_portfolio_companies_each_have_their_own_configuration(client, team):
    H, (ws, _) = team
    a = _company(client, H["Analyst"], ws)
    b = _company(client, H["Analyst"], ws, "plumora", "Plumora (synthetic)")
    _terms(client, H["Analyst"], a, brand=["Zentora"], alias=["Zentora Foods"], product=["Zentora Crunch"],
           competitor=["Kalvex"], keyword=["millet snack"], misspelling=["Zentorra"], campaign=["Crunch Week"],
           hashtag=["#ZentoraCrunch"])
    _terms(client, H["Analyst"], b, brand=["Plumora"], hashtag=["#PlumoraGlow"])
    got = client.get(f"/api/v2/consumer-intel/companies/{a}", headers=H["Viewer"]).json()
    assert {t["kind"] for t in got["terms"]} == {"brand", "alias", "product", "competitor", "keyword",
                                                 "misspelling", "campaign", "hashtag"}
    assert len(client.get(f"/api/v2/consumer-intel/companies/{b}", headers=H["Viewer"]).json()["terms"]) == 2
    assert len(client.get("/api/v2/consumer-intel/companies", headers=H["Viewer"]).json()["items"]) == 2
    # dedupe on normalised value, and deactivation instead of deletion
    _terms(client, H["Analyst"], a, brand=["ZENTORA"])
    tid = got["terms"][0]["id"]
    assert client.post(f"/api/v2/consumer-intel/companies/{a}/terms/{tid}/deactivate",
                       headers=H["Analyst"]).json()["active"] is False


def test_role_policy(client, team):
    H, (ws, _) = team
    cid = _company(client, H["Principal"], ws)
    assert client.get(f"/api/v2/consumer-intel/companies/{cid}", headers=H["Viewer"]).status_code == 200
    assert client.get(f"/api/v2/consumer-intel/companies/{cid}", headers=H["Founder"]).status_code == 403
    assert client.get("/api/v2/consumer-intel/sources", headers=H["Founder"]).status_code == 403
    assert client.post(f"/api/v2/consumer-intel/companies/{cid}/terms", headers=H["Viewer"],
                       json={"terms": [{"kind": "brand", "value": "X"}]}).status_code == 403
    sub = client.post(f"/api/v2/consumer-intel/companies/{cid}/subscriptions", headers=H["Analyst"],
                      json={"source_id": "hackernews_api", "label": "HN", "config": {"queries": ["zentora"]}}).json()
    client.post(f"/api/v2/consumer-intel/subscriptions/{sub['id']}/request-activation", headers=H["Analyst"])
    body = {"confirmations": ["legal_basis_review"], "legal_basis": "Public HN content under the Algolia API terms."}
    for role in ("Principal", "Associate", "Analyst", "Viewer", "Founder"):
        assert client.post(f"/api/v2/consumer-intel/subscriptions/{sub['id']}/approve", headers=H[role],
                           json=body).status_code == 403, role
    s = TestingSessionLocal()
    denied = s.query(m.CIEvent).filter_by(action="access_denied").count()
    s.close()
    assert denied >= 5


def test_tenant_isolation(client, team):
    H, (ws, ws2) = team
    cid = _company(client, H["Analyst"], ws)
    for path in (f"companies/{cid}", f"companies/{cid}/items", f"companies/{cid}/coverage",
                 f"companies/{cid}/reports/monthly?month=2026-03", f"companies/{cid}/batches"):
        assert client.get(f"/api/v2/consumer-intel/{path}", headers=H["Outsider"]).status_code == 404, path
    assert client.post("/api/v2/consumer-intel/companies", headers=H["Outsider"],
                       json={"workspace_id": ws, "name": "X", "slug": "x"}).status_code == 404
    assert client.get(f"/api/v2/consumer-intel/allowlist?workspace_id={ws}", headers=H["Outsider"]).status_code == 404
    assert client.get(f"/api/v2/consumer-intel/processing/pending?workspace_id={ws}",
                      headers=H["Outsider"]).status_code == 404
    assert client.get("/api/v2/consumer-intel/companies", headers=H["Outsider"]).json()["items"] == []


def test_subscription_validation_and_two_person_approval(client, team, monkeypatch):
    H, (ws, _) = team
    cid = _company(client, H["Analyst"], ws)
    url = f"/api/v2/consumer-intel/companies/{cid}/subscriptions"
    bad = [({"source_id": "nope", "label": "x"}, "UNKNOWN_SOURCE"),
           ({"source_id": "social_searcher", "label": "x"}, "MANUAL_ONLY_SOURCE"),
           ({"source_id": "youtube_data_api", "label": "x", "config": {"api_key": "AIza-synthetic"}},
            "SECRET_IN_CONFIG"),
           ({"source_id": "youtube_data_api", "label": "x", "secret_ref": "DATABASE_URL"}, "INVALID_SECRET_REF")]
    for body, code in bad:
        r = client.post(url, headers=H["Analyst"], json=body)
        assert r.status_code == 422 and r.json()["code"] == code, (body, r.text)
    manual = client.post(url, headers=H["Analyst"], json={"source_id": "social_searcher", "label": "SS exports",
                                                           "mode": "manual"})
    assert manual.status_code == 201
    sub = client.post(url, headers=H["Analyst"], json={"source_id": "reddit_data_api", "label": "Reddit",
                                                        "config": {"query": "zentora"},
                                                        "secret_ref": "CI_SECRET_REDDIT"}).json()
    assert sub["status"] == "inactive" and sub["secret_configured"] is True and "CI_SECRET" not in json.dumps(sub)
    sid = sub["id"]
    req = lambda h: client.post(f"/api/v2/consumer-intel/subscriptions/{sid}/request-activation", headers=h)  # noqa
    approve = lambda h, body: client.post(f"/api/v2/consumer-intel/subscriptions/{sid}/approve", headers=h,  # noqa
                                          json=body)
    assert req(H["Partner"]).json()["status"] == "pending_approval"
    full = {"confirmations": ["reddit_commercial_or_research_approval", "oauth_app", "legal_basis_review"],
            "legal_basis": "Reddit Data API approval reference SYNTHETIC-0001; public posts only."}
    assert approve(H["Partner"], full).json()["code"] == "SELF_APPROVAL"
    r = approve(H["Partner2"], {**full, "confirmations": ["oauth_app"]})
    assert r.status_code == 422 and set(r.json()["missing"]) == {"reddit_commercial_or_research_approval",
                                                                  "legal_basis_review"}
    assert approve(H["Partner2"], {**full, "legal_basis": "ok"}).json()["code"] == "LEGAL_BASIS_REQUIRED"
    assert approve(H["Partner2"], full).json()["status"] == "approved"
    r = client.post(f"/api/v2/consumer-intel/subscriptions/{sid}/activate", headers=H["Admin"])
    assert r.status_code == 409 and r.json()["code"] == "LIVE_COLLECTION_DISABLED"
    s = TestingSessionLocal()
    actions = [e.action for e in s.query(m.CIEvent).order_by(m.CIEvent.id)]
    assert actions[-1] == "activation_refused" and "subscription_approved" in actions
    assert s.query(m.CISubscription).filter_by(public_id=sid).one().status == "approved"
    s.close()
    assert client.post(f"/api/v2/consumer-intel/subscriptions/{sid}/pause", headers=H["Analyst"]).json()[
        "status"] == "paused"


def test_allowlist_requires_terms_and_robots_review_by_a_second_person(client, team):
    H, (ws, _) = team
    ext = {"start_urls": ["https://forum.example.test/t/zentora"], "item_selector": "article",
           "fields": {"text": ".body::text"}}
    r = client.post("/api/v2/consumer-intel/allowlist", headers=H["Analyst"],
                    json={"workspace_id": ws, "domain": "forum.example.test",
                          "extraction": {**ext, "start_urls": ["https://other.example.test/"]}})
    assert r.json()["code"] == "START_URL_OUTSIDE_DOMAIN"
    assert client.post("/api/v2/consumer-intel/allowlist", headers=H["Analyst"],
                       json={"workspace_id": ws, "domain": "https://forum.example.test/x",
                             "extraction": ext}).json()["code"] == "INVALID_DOMAIN"
    entry = client.post("/api/v2/consumer-intel/allowlist", headers=H["Partner"],
                        json={"workspace_id": ws, "domain": "forum.example.test", "extraction": ext}).json()
    assert entry["status"] == "pending"
    url = f"/api/v2/consumer-intel/allowlist/{entry['id']}/approve"
    review = {"terms_url": "https://forum.example.test/terms", "terms_reviewed_at": "2026-11-01T10:00:00",
              "terms_reviewer": "Synthetic Counsel", "robots_reviewed_at": "2026-11-01T10:05:00",
              "review_notes": "Terms permit non-commercial indexing; robots allows /t/."}
    assert client.post(url, headers=H["Partner"], json=review).json()["code"] == "SELF_APPROVAL"
    missing = {k: v for k, v in review.items() if k != "robots_reviewed_at"}
    assert client.post(url, headers=H["Partner2"], json=missing).status_code == 422
    assert client.post(url, headers=H["Principal"], json=review).status_code == 403
    assert client.post(url, headers=H["Partner2"], json={**review, "terms_reviewed_at": "2099-01-01T00:00:00"}
                       ).json()["code"] == "REVIEW_IN_FUTURE"
    ok = client.post(url, headers=H["Partner2"], json=review).json()
    assert ok["status"] == "approved" and ok["terms_reviewer"] == "Synthetic Counsel"
    assert client.post(f"/api/v2/consumer-intel/allowlist/{entry['id']}/revoke",
                       headers=H["Admin"]).json()["status"] == "revoked"


def test_manual_import_email_upload_coverage_report_and_handoff(client, team):
    H, (ws, _) = team
    a = _company(client, H["Analyst"], ws)
    b = _company(client, H["Analyst"], ws, "plumora", "Plumora (synthetic)")
    _terms(client, H["Analyst"], a, brand=["Zentora"], competitor=["Kalvex"])
    _terms(client, H["Analyst"], b, brand=["Plumora"])
    csv_data = ("external_id,url,text,author,published_at,platform,item_type\n"
                "1,https://forum.example.test/t/1,Zentora crunch is great,u1,2026-03-01T00:00:00Z,forum,post\n"
                "2,https://forum.example.test/t/2,unrelated chatter,u2,2026-03-01T00:00:00Z,forum,post\n"
                "3,https://forum.example.test/t/1?utm_source=x,Zentora crunch is great,u3,,forum,post\n").encode()
    r = client.post(f"/api/v2/consumer-intel/companies/{a}/imports", headers=H["Analyst"],
                    files={"file": ("export.csv", csv_data, "text/csv")}, data={"format": "csv"})
    assert r.status_code == 201, r.text
    batch = r.json()
    assert (batch["collected"], batch["unmatched"], batch["duplicates"]) == (2, 1, 1)
    assert len(batch["source_sha256"]) == 64
    assert client.post(f"/api/v2/consumer-intel/companies/{a}/imports", headers=H["Viewer"],
                       files={"file": ("x.csv", csv_data, "text/csv")}, data={"format": "csv"}).status_code == 403
    assert client.post(f"/api/v2/consumer-intel/companies/{a}/imports", headers=H["Analyst"],
                       files={"file": ("x.json", b"not json", "application/json")},
                       data={"format": "json"}).json()["code"] == "IMPORT_UNPARSEABLE"

    f5 = _eml("admin@f5bot.com", text="https://www.reddit.com/r/snacks/comments/abc/t/def/\n"
                                      "Zentora beats Kalvex\n", msgid="<f5-1@test>")
    ga = _eml("googlealerts-noreply@google.com", msgid="<ga-1@test>",
              html='<a href="https://www.google.com/url?url=https://news.example.test/z">Zentora award</a>')
    junk = _eml("someone@unknown.test", text="https://x.test")
    r = client.post(f"/api/v2/consumer-intel/companies/{a}/emails", headers=H["Analyst"],
                    files=[("files", ("a.eml", f5, "message/rfc822")), ("files", ("b.eml", ga, "message/rfc822")),
                           ("files", ("c.eml", junk, "message/rfc822"))])
    assert r.status_code == 201, r.text
    assert r.json()["rejected"] == {"unknown_sender": 1}
    assert sorted(b["source_id"] for b in r.json()["batches"]) == ["f5bot", "google_alerts"]

    listed = client.get(f"/api/v2/consumer-intel/companies/{a}/items", headers=H["Viewer"]).json()["items"]
    assert len(listed) == 3 and all("u1" != i["author_key"] for i in listed)
    assert client.get(f"/api/v2/consumer-intel/companies/{b}/items", headers=H["Viewer"]).json()["items"] == []
    with_dups = client.get(f"/api/v2/consumer-intel/companies/{a}/items?include_duplicates=true",
                           headers=H["Viewer"]).json()["items"]
    assert len(with_dups) == 4 and sum(1 for i in with_dups if i["duplicate_of_id"]) == 1

    cov = client.get(f"/api/v2/consumer-intel/companies/{a}/coverage", headers=H["Viewer"]).json()
    assert cov["collection"]["unique_items"] == 3 and cov["collection"]["duplicate_copies_linked"] == 1
    assert cov["discovery"]["unmatched_or_excluded"] == 1 and cov["processing"]["pending"] == 3
    assert cov["completeness"]["measured"] is False
    assert {"x_twitter", "instagram_third_party"} <= {g["platform"] for g in cov["gaps"]["platforms_not_covered"]}
    assert "reddit" in cov["gaps"]["discovered_but_not_collected_platforms"]

    from agent_runtime.common import utcnow
    month = utcnow().strftime("%Y-%m")
    rep = client.get(f"/api/v2/consumer-intel/companies/{a}/reports/monthly?month={month}", headers=H["Viewer"]).json()
    assert rep["downstream_intelligence"]["computed"] == "rule_based_v1"   # labelled method, not a model
    assert rep["ingestion"]["unique_items"] == 3 and rep["ingestion"]["by_source"]["manual_import"] == 2
    assert "sentiment" not in json.dumps(rep["ingestion"]).lower()

    pending = client.get(f"/api/v2/consumer-intel/processing/pending?workspace_id={ws}",
                         headers=H["Analyst"]).json()["items"]
    assert len(pending) == 3
    assert client.get(f"/api/v2/consumer-intel/processing/pending?workspace_id={ws}",
                      headers=H["Viewer"]).status_code == 403
    done = client.post("/api/v2/consumer-intel/processing/results", headers=H["Analyst"],
                       json={"workspace_id": ws, "results": [{"item_id": pending[0]["id"], "status": "processed"}]})
    assert done.json() == {"updated": 1}
    _, ws2 = team[1]
    assert client.post("/api/v2/consumer-intel/processing/results", headers=H["Outsider"],
                       json={"workspace_id": ws2, "results": [{"item_id": pending[1]["id"],
                                                               "status": "processed"}]}).status_code == 404


def test_source_catalog_endpoint_reports_gaps_and_live_status(client, team):
    H, _ = team
    m_ = client.get("/api/v2/consumer-intel/sources", headers=H["Viewer"]).json()
    assert m_["live_collection"] is False
    assert m_["import_presets"]["social_searcher"] == "unverified"
    assert any(g["platform"] == "tiktok" for g in m_["gaps"])


def test_items_and_audit_cannot_be_deleted_or_rewritten_by_the_app_role(client, team):
    H, (ws, _) = team
    cid = _company(client, H["Analyst"], ws)
    s = TestingSessionLocal()
    for stmt in ("DELETE FROM ci_items", "DELETE FROM ci_companies", "UPDATE ci_events SET action = 'x'",
                 "DELETE FROM ci_events", "UPDATE ci_source_health SET status = 'healthy'"):
        with pytest.raises(Exception) as e:
            s.execute(text(stmt))
        assert "permission denied" in str(e.value) or "append-only" in str(e.value), stmt
        s.rollback()
    s.close()
    assert cid


@pytest.mark.parametrize("config", [
    {"access_token": "x"}, {"Refresh_Token": "x"}, {"apiKey": "x"}, {"X-API-KEY": "x"}, {"Authorization": "x"},
    {"headers": {"authorization": "Bearer abcdefghijkl"}}, {"opts": [{"clientSecret": "x"}]},
    {"api_base": "https://user:pw@api.example.test"}, {"feed_url": "https://f.example.test/rss?token=abc"},
    {"note": "EAAGsyntheticPageToken0000000000000"}, {"v": "AIzaSyA1234567890abcdefghijklmnopqrstuv"}])
def test_subscription_config_with_credentials_rejected_without_echoing_them(client, team, config):
    H, (ws, _) = team
    cid = _company(client, H["Analyst"], ws)
    r = client.post(f"/api/v2/consumer-intel/companies/{cid}/subscriptions", headers=H["Analyst"],
                    json={"source_id": "hackernews_api", "label": "HN", "config": config})
    assert r.status_code == 422 and r.json()["code"] == "SECRET_IN_CONFIG"
    for v in ("abcdefghijkl", "EAAGsynthetic", "AIzaSy", "pw@", "token=abc"):
        assert v not in r.text
    s = TestingSessionLocal()
    assert s.query(m.CISubscription).count() == 0
    s.close()


def test_allowlist_rejects_internal_destinations_outside_dev_and_credentials(client, team, monkeypatch):
    H, (ws, _) = team
    ext = {"start_urls": ["http://127.0.0.1:8000/t"], "item_selector": "article", "fields": {"text": "p::text"}}
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    for domain, e in (("127.0.0.1:8000", ext), ("localhost", {**ext, "start_urls": ["http://localhost/t"]}),
                      ("10.0.0.1", {**ext, "start_urls": ["http://10.0.0.1/t"]})):
        r = client.post("/api/v2/consumer-intel/allowlist", headers=H["Analyst"],
                        json={"workspace_id": ws, "domain": domain, "extraction": e})
        assert r.json()["code"] == "INVALID_DOMAIN", domain
    monkeypatch.setattr(settings, "APP_ENV", "test")
    r = client.post("/api/v2/consumer-intel/allowlist", headers=H["Analyst"],
                    json={"workspace_id": ws, "domain": "forum.example.test", "extraction": {
                        **ext, "start_urls": ["https://forum.example.test/t?access_token=abc"]}})
    assert r.json()["code"] == "SECRET_IN_CONFIG"


def test_f5bot_email_ingestion_end_to_end(client, team):
    """Synthetic F5Bot alert email (plain text, the free tier's only delivery) uploaded
    through the API: posts and comments become items for the right company only, with
    provenance, pseudonymity, coverage accounting and the processing hand-off."""
    from tests.support.ci_mock import check_capabilities

    H, (ws, _) = team
    a = _company(client, H["Analyst"], ws)
    b = _company(client, H["Analyst"], ws, "plumora", "Plumora (synthetic)")
    _terms(client, H["Analyst"], a, brand=["Zentora"], competitor=["Kalvex"])
    _terms(client, H["Analyst"], b, brand=["Plumora"])
    body = ("F5Bot found new matches for your keywords.\n\n"
            "Reddit Posts (/r/IndianFood/): 'Anyone tried Zentora millet crunch?'\n"
            "https://www.reddit.com/r/IndianFood/comments/zz11aa/anyone_tried_zentora/\n"
            "Zentora crunch at my local store, worth it?\n\n"
            "Reddit Comments (/r/snacks/): 'zentora'\n"
            "https://www.reddit.com/r/snacks/comments/yy22bb/snack_thread/cc33dd/\n"
            "...honestly Zentora beats Kalvex on taste...\n\n"
            "Hacker News Comments: 'zentora'\n"
            "https://news.ycombinator.com/item?id=4242\n"
            "Zentora is hiring backend engineers\n\n"
            "Unsubscribe: https://f5bot.com/unsubscribe?code=SYNTHETIC\n"
            "Manage keywords: https://f5bot.com/keywords\n")
    eml = _eml("admin@f5bot.com", text=body, subject="F5Bot found something!", msgid="<f5-e2e@test>")
    r = client.post(f"/api/v2/consumer-intel/companies/{a}/emails", headers=H["Analyst"],
                    files=[("files", ("f5.eml", eml, "message/rfc822"))], data={"source_id": "f5bot"})
    assert r.status_code == 201, r.text
    (batch,) = r.json()["batches"]
    assert (batch["source_id"], batch["method"], batch["status"]) == ("f5bot", "email", "succeeded")
    assert (batch["discovered"], batch["collected"], batch["rejected"]) == (3, 3, 0)
    assert len(batch["source_sha256"]) == 64
    got = client.get(f"/api/v2/consumer-intel/companies/{a}/items", headers=H["Viewer"]).json()["items"]
    by_url = {i["url"]: i for i in got}
    post = by_url["https://www.reddit.com/r/IndianFood/comments/zz11aa/anyone_tried_zentora/"]
    comment = by_url["https://www.reddit.com/r/snacks/comments/yy22bb/snack_thread/cc33dd/"]
    hn = by_url["https://news.ycombinator.com/item?id=4242"]
    assert (post["platform"], post["item_type"]) == ("reddit", "alert_hit")
    assert (comment["platform"], comment["item_type"]) == ("reddit", "comment")
    assert hn["platform"] == "hackernews"
    assert "Kalvex" in comment["text"] and {"kind": "competitor", "value": "Kalvex"} in comment["matched_terms"]
    assert all(i["discovered_via"] == "email:f5bot" and i["source_id"] == "f5bot" for i in got)
    assert all(i["author_key"] is None for i in got)                      # emails carry no author handles
    assert not any("f5bot.com" in (i["url"] or "") for i in got)          # service links filtered out
    check_capabilities("f5bot", {i["item_type"] for i in got})
    assert client.get(f"/api/v2/consumer-intel/companies/{b}/items", headers=H["Viewer"]).json()["items"] == []
    # re-uploading the same email is idempotent
    again = client.post(f"/api/v2/consumer-intel/companies/{a}/emails", headers=H["Analyst"],
                        files=[("files", ("f5.eml", eml, "message/rfc822"))]).json()["batches"][0]
    assert (again["collected"], again["duplicates"]) == (0, 3)
    cov = client.get(f"/api/v2/consumer-intel/companies/{a}/coverage", headers=H["Viewer"]).json()
    assert cov["collection"]["by_platform"]["reddit"] == {"alert_hit": 1, "comment": 1}
    assert cov["processing"]["pending"] == 3
    assert "reddit" in cov["gaps"]["discovered_but_not_collected_platforms"]
    pending = client.get(f"/api/v2/consumer-intel/processing/pending?workspace_id={ws}",
                         headers=H["Analyst"]).json()["items"]
    assert {p["source_id"] for p in pending} == {"f5bot"}
    # a mismatched sender is rejected when the source is forced
    other = _eml("googlealerts-noreply@google.com", html='<a href="https://x.example.test">Zentora</a>')
    r = client.post(f"/api/v2/consumer-intel/companies/{a}/emails", headers=H["Analyst"],
                    files=[("files", ("g.eml", other, "message/rfc822"))], data={"source_id": "f5bot"})
    assert r.json()["rejected"] == {"sender_mismatch": 1} and r.json()["batches"] == []


def test_manual_import_threads_comments_and_replies(client, team):
    from tests.support.ci_mock import check_capabilities

    H, (ws, _) = team
    a = _company(client, H["Analyst"], ws)
    _terms(client, H["Analyst"], a, brand=["Zentora"])
    rows = [{"external_id": "p1", "text": "Zentora review thread", "item_type": "post", "platform": "forum",
             "thread_external_id": "p1"},
            {"external_id": "c1", "text": "I agree", "item_type": "comment", "platform": "forum",
             "parent_external_id": "p1", "thread_external_id": "p1"},
            {"external_id": "r1", "text": "me too", "item_type": "reply", "platform": "forum",
             "parent_external_id": "c1", "thread_external_id": "p1"}]
    r = client.post(f"/api/v2/consumer-intel/companies/{a}/imports", headers=H["Analyst"],
                    files={"file": ("x.json", json.dumps(rows).encode(), "application/json")}, data={"format": "json"})
    assert r.json()["collected"] == 3, r.text
    got = client.get(f"/api/v2/consumer-intel/companies/{a}/items", headers=H["Viewer"]).json()["items"]
    assert [(i["item_type"], i["parent_external_id"], i["relevance"]) for i in got] == [
        ("post", None, "matched"), ("comment", "p1", "thread_context"), ("reply", "c1", "thread_context")]
    check_capabilities("manual_import", {i["item_type"] for i in got})


def test_analyser_version_change_reanalyses_processed_items(client, team, monkeypatch):
    """Phase 0: complaint polarity shipped as a new analyser version; items analysed by the
    old version are re-analysed (not silently hidden) and insights use the new rules."""
    import consumer_intel.analysis as A

    H, (ws, _) = team
    a = _company(client, H["Analyst"], ws)
    _terms(client, H["Analyst"], a, brand=["Zentora"])
    csv_data = ("external_id,url,text,author,published_at,platform,item_type\n"
                "1,https://forum.example.test/t/1,Zentora tastes great but the jar leaks,u1,,forum,post\n"
                "2,https://forum.example.test/t/2,Zentora is lovely,u2,,forum,post\n").encode()
    assert client.post(f"/api/v2/consumer-intel/companies/{a}/imports", headers=H["Analyst"],
                       files={"file": ("e.csv", csv_data, "text/csv")}, data={"format": "csv"}).status_code == 201
    current = A.ANALYZER_VERSION
    monkeypatch.setattr(A, "ANALYZER_VERSION", "ci-rules-old")
    analyse = lambda: client.post(f"/api/v2/consumer-intel/companies/{a}/analyse", headers=H["Analyst"]).json()
    assert analyse()["analysed"] == 2
    monkeypatch.setattr(A, "ANALYZER_VERSION", current)
    assert analyse() == {"analysed": 2, "skipped_duplicates": 0, "analyzer_version": current}
    assert analyse()["analysed"] == 0
    ins = client.get(f"/api/v2/consumer-intel/companies/{a}/insights", headers=H["Analyst"]).json()
    assert ins["analyzer_version"] == current
    assert set(ins["complaints"]) == {"packaging"} and ins["complaints"]["packaging"]["items"] == 1
