"""Apify integration against a synthetic, loopback-only mock of the Apify API.

No Actor is started anywhere real, no credits are consumed and no external request is
made (socket guard). The token below is a synthetic value that only exists in tests.
"""
from decimal import Decimal
import logging
import pickle
import uuid
from datetime import timedelta

import pytest

import db.models as m
from consumer_intel import collection_policy as CP
from agent_runtime.common import utcnow
from consumer_intel.apify import credentials
from consumer_intel.apify.policy import ApifyPolicyError, build_input, check_input, map_item, validate_actor
from consumer_intel.runner import run_subscription
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.support.ci_mock import (BRAND_A, MockServer, check_capabilities, json_ok, make_company,
                                   make_subscription, make_workspace, socket_guard)

TOKEN = "apify_api_SYNTHETICtokenFORtests000000"
ACTOR = "apexsynthetic~youtube-comments"
YT = ["www.youtube.com", "youtube.com"]


def actor_entry(**over):
    e = {"actor_id": ACTOR, "build": "1.2.3", "title": "Synthetic YouTube comments Actor",
         "purpose": "Public comments on the company's own YouTube videos (synthetic test).",
         "collection_method": "official_api", "platforms": ["youtube"], "allowed_input_hosts": YT,
         "input_template": {"startUrls": [{"url": "https://www.youtube.com/watch?v=v1"}], "maxComments": 100},
         "overridable_input_keys": ["startUrls", "maxComments"],
         "mapping": {"platform": "youtube", "external_id_prefix": "yt:comment:",
                     "fields": {"external_id": "cid", "url": "url", "text": "text", "author": "author",
                                "published_at": "date", "item_type": "type", "parent_external_id": "replyTo",
                                "thread_external_id": "videoId"},
                     "engagement": {"likes": "votes"}},
         "capabilities": {"posts": "partial", "comments": "partial", "replies": "partial", "history": "partial"},
         "pricing_model": "free", "max_charge_usd_per_run": 0.25, "timeout_s": 300, "memory_mb": 512,
         "max_items": 500}
    e.update(over)
    return e


DATASET = [
    {"cid": "v1", "type": "post", "url": "https://www.youtube.com/watch?v=v1", "text": "Zentora Crunch unboxing",
     "author": "Zentora", "videoId": "v1", "votes": 9},
    {"cid": "t1", "type": "comment", "url": "https://www.youtube.com/watch?v=v1&lc=t1", "text": "Is it vegan?",
     "author": "viewer1", "replyTo": "v1", "videoId": "v1", "date": "2026-03-01T10:00:00Z", "votes": 2},
    {"cid": "t1.r1", "type": "reply", "url": "https://www.youtube.com/watch?v=v1&lc=t1.r1", "text": "yes",
     "author": "zentora", "replyTo": "t1", "videoId": "v1"},
    {"cid": "x9", "type": "comment", "url": "https://www.instagram.com/p/abc/", "text": "Zentora on IG",
     "author": "ig_user"},                                       # out of scope: must be dropped
]


# ------------------------------------------------------------------ unit: credentials and policy


@pytest.mark.unit
def test_token_status_and_wrapper_never_reveal_the_value(monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    assert credentials.status() == {"configured": False}
    with pytest.raises(Exception) as e:
        credentials.read_token()
    assert e.value.code == "apify_token_not_configured"
    monkeypatch.setenv("APIFY_TOKEN", TOKEN)
    assert credentials.status() == {"configured": True}
    tok = credentials.read_token()
    assert TOKEN not in repr(tok) and TOKEN not in str(tok) and TOKEN not in f"{tok}"
    with pytest.raises(TypeError):
        pickle.dumps(tok)
    assert tok.reveal() == TOKEN


@pytest.mark.unit
def test_token_is_not_a_setting_and_budget_defaults_to_zero():
    from consumer_intel.apify.ledger import total_budget
    from core.config import Settings

    assert not any("APIFY_TOKEN" == k for k in Settings.model_fields)
    s = Settings(_env_file=None)
    assert s.APIFY_TOTAL_BUDGET_USD == 0.0 and total_budget() == 0.0
    with pytest.raises(ValueError, match="APIFY_BUDGET_APPROVED_AT"):
        Settings(_env_file=None, APIFY_TOTAL_BUDGET_USD=15.0)
    with pytest.raises(ValueError):
        Settings(_env_file=None, APIFY_TOTAL_BUDGET_USD=-1.0)
    assert Settings(_env_file=None, APIFY_TOTAL_BUDGET_USD=15.0,
                    APIFY_BUDGET_APPROVED_AT="2026-12-05").APIFY_TOTAL_BUDGET_USD == 15.0


@pytest.mark.unit
def test_apify_token_pattern_is_detected_and_redacted():
    from consumer_intel.secrets_guard import find_secrets, redact_text
    assert find_secrets({"note": TOKEN})
    assert TOKEN not in redact_text(f"error calling with {TOKEN}")


@pytest.mark.unit
@pytest.mark.parametrize("over,code", [
    ({"pricing_model": "rental"}, "pricing_model_refused"),
    ({"pricing_model": "flat_monthly"}, "pricing_model_refused"),
    ({"build": "latest"}, "build_not_pinned"),
    ({"actor_id": "no-tilde"}, "invalid_actor_id"),
    ({"platforms": ["instagram"]}, "platform_not_permitted"),
    ({"platforms": ["x"]}, "platform_not_permitted"),
    ({"allowed_input_hosts": ["www.instagram.com"]}, "coverage_gap_platform"),
    ({"allowed_input_hosts": ["www.tiktok.com"]}, "coverage_gap_platform"),
    ({"allowed_input_hosts": ["forum.example.test"]}, "host_not_permitted"),
    ({"input_template": {"proxyConfiguration": {"useApifyProxy": True}}}, "forbidden_input_key"),
    ({"input_template": {"proxy": {"groups": ["RESIDENTIAL"]}}}, "forbidden_input_key"),
    ({"input_template": {"loginCookies": [{"name": "x"}]}}, "forbidden_input_key"),
    ({"input_template": {"browserFingerprint": True}}, "forbidden_input_key"),
    ({"input_template": {"customUserAgent": "Googlebot"}}, "forbidden_input_key"),
    ({"input_template": {"startUrls": [{"url": "https://www.amazon.in/dp/X"}]}}, "coverage_gap_platform"),
    ({"input_template": {"startUrls": [{"url": "https://evil.example.test/"}]}}, "input_url_not_permitted"),
    ({"input_template": {"note": "Bearer abcdefghijklmnopqrs"}}, "secret_in_input"),
    ({"capabilities": {"posts": "yes", "comments": "partial", "replies": "partial", "history": "no"}},
     "invalid_capabilities"),
    ({"max_charge_usd_per_run": 0}, "charge_cap_required"),
    ({"overridable_input_keys": ["notInTemplate"]}, "override_key_not_in_template"),
])
def test_actor_entries_violating_policy_are_refused(over, code):
    with pytest.raises(ApifyPolicyError) as e:
        validate_actor(actor_entry(**over), approved_domains=[], budget_usd=1.0)
    assert e.value.code == code


@pytest.mark.unit
@pytest.mark.parametrize("pricing", ["free", "pay_per_result", "pay_per_event"])
def test_free_and_per_run_billed_actors_are_accepted(pricing):
    validate_actor(actor_entry(pricing_model=pricing), approved_domains=[], budget_usd=15.0)


@pytest.mark.unit
def test_site_actors_need_approved_allowlist_domains():
    site = actor_entry(platforms=["forums"], collection_method="public_html",
                       allowed_input_hosts=["forum.example.test"],
                       input_template={"startUrls": [{"url": "https://forum.example.test/t/zentora"}]},
                       overridable_input_keys=["startUrls"])
    with pytest.raises(ApifyPolicyError):
        validate_actor(site, approved_domains=[], budget_usd=1.0)
    validate_actor(site, approved_domains=["forum.example.test"], budget_usd=1.0)
    with pytest.raises(ApifyPolicyError) as e:
        validate_actor(actor_entry(), approved_domains=[], budget_usd=0.1)   # cap above budget
    assert e.value.code == "charge_cap_exceeds_budget"


@pytest.mark.unit
def test_build_input_forces_proxy_off_and_limits_overrides():
    e = actor_entry()
    run_input = build_input(e, {"maxComments": 10})
    assert run_input["proxyConfiguration"] == {"useApifyProxy": False} and run_input["maxComments"] == 10
    with pytest.raises(ApifyPolicyError):
        build_input(e, {"proxyConfiguration": {"useApifyProxy": True}})
    with pytest.raises(ApifyPolicyError):
        build_input(e, {"startUrls": [{"url": "https://www.tiktok.com/@zentora"}]})
    with pytest.raises(ApifyPolicyError):
        check_input({"sessionPoolOptions": {"maxPoolSize": 1}}, YT)


@pytest.mark.unit
def test_dataset_mapping_and_out_of_scope_records():
    e = actor_entry()
    items = [map_item(e, r) for r in DATASET]
    assert items[3] is None
    assert [(i.item_type, i.external_id, i.parent_external_id) for i in items[:3]] == [
        ("post", "yt:comment:v1", None), ("comment", "yt:comment:t1", "yt:comment:v1"),
        ("reply", "yt:comment:t1.r1", "yt:comment:t1")]
    assert items[1].engagement == {"likes": 2} and items[1].platform == "youtube"


# ------------------------------------------------------------------ postgres: end-to-end through the runner
class ApifyMock:
    def __init__(self, srv, *, usage=0.0, account_max=15.0, statuses=("RUNNING", "SUCCEEDED"), dataset=DATASET,
                 start_status=200, dataset_fail=False, pricing=None, usage_total=0.05):
        self.srv, self.statuses, self.dataset = srv, list(statuses), list(dataset)
        self.dataset_fail, self.usage_total = dataset_fail, usage_total
        srv.route(f"/v2/acts/{ACTOR}", json_ok({"data": {"id": "a1", "name": "youtube-comments",
                                                         **({"pricingInfos": pricing} if pricing is not None else {})}}))
        srv.route("/v2/users/me/limits", json_ok({"data": {"current": {"monthlyUsageUsd": usage},
                                                           "limits": {"maxMonthlyUsageUsd": account_max}}}))
        self.start_status, self.started = start_status, 0
        self._lock = __import__("threading").Lock()
        srv.route(f"/v2/acts/{ACTOR}/runs", self._start, method="POST")
        self._register("run1")
        srv.route("/v2/datasets/ds1/items", self._items)

    def _register(self, rid):
        self.srv.route(f"/v2/actor-runs/{rid}", lambda req, rid=rid: self._run(req, rid))
        self.srv.route(f"/v2/actor-runs/{rid}/abort",
                       json_ok({"data": {"id": rid, "status": "ABORTED", "defaultDatasetId": "ds1",
                                         "usageTotalUsd": 0.2}}), method="POST")

    def _start(self, req):
        if self.start_status != 200:
            return self.start_status, {}, {"error": {"type": "x"}}
        with self._lock:
            self.started += 1
            rid = "run1" if self.started == 1 else f"run{self.started}"   # unique, like Apify
        self._register(rid)
        return json_ok({"data": {"id": rid, "status": "READY", "defaultDatasetId": "ds1"}})

    def _run(self, req, rid="run1"):
        st = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return json_ok({"data": {"id": rid, "status": st, "defaultDatasetId": "ds1",
                                 "usageTotalUsd": self.usage_total if st in ("SUCCEEDED", "FAILED", "TIMED-OUT")
                                 else None}})

    def _items(self, req):
        if self.dataset_fail:
            return 500, {}, {"error": "boom"}
        off, lim = int(req["query"]["offset"]), int(req["query"]["limit"])
        return json_ok(self.dataset[off:off + lim])

    def posts(self):
        return [r for r in self.srv.log if r["method"] == "POST" and r["path"].endswith("/runs")]


@pytest.fixture
def apify_env(clean_db, monkeypatch):
    monkeypatch.setenv("APIFY_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "APIFY_TOTAL_BUDGET_USD", 15.0)
    monkeypatch.setattr(settings, "APIFY_BUDGET_APPROVED_AT", "2026-12-05 (synthetic test)")
    # these tests check the ledger's own arithmetic to the cent; the real pre-ledger spend recorded in the
    # collection policy is covered by tests/test_collection_policy.py
    monkeypatch.setattr(CP, "PRIOR_UNRECORDED_SPEND_USD", Decimal("0"))
    # Starts through this connector are disabled in code (CP.LEGACY_APIFY_LIVE_STARTS, 2026-12-07). These tests
    # keep its own safeguards (budget, double start, pricing, two-person approval) under test against the
    # synthetic transport only; test_ci_apify_disabled.py proves that nothing starts with the shipped value.
    monkeypatch.setattr(CP, "LEGACY_APIFY_LIVE_STARTS", True)
    with socket_guard() as attempts, MockServer() as srv:
        s = TestingSessionLocal()
        ws = make_workspace(s)
        c = make_company(s, ws, "Zentora (synthetic)", "zentora", BRAND_A)
        yield s, srv, ws, c
        s.close()
    assert not attempts


def _user(s, ws, role):
    from auth.password import get_password_hash
    u = m.User(email=f"{role.lower()}-{uuid.uuid4().hex[:8]}@example.test", name=role, role=role, is_active=True,
               hashed_password=get_password_hash("pw-Synthetic-12345"))
    s.add(u)
    s.flush()
    s.add(m.WorkspaceMembership(workspace_id=ws, user_id=u.id, role="Member"))
    s.commit()
    return u


def approved_actor(s, ws, **over):
    now = utcnow()
    creator, approver = _user(s, ws, "Analyst"), _user(s, ws, "Partner")
    a = m.CIApifyActor(public_id=str(uuid.uuid4()), workspace_id=ws, status="approved", approved_at=now,
                       created_by=creator.id, approved_by=approver.id,
                       terms_url="https://synthetic.example.test/terms", reviewer="Synthetic Reviewer",
                       terms_reviewed_at=now, implementation_reviewed_at=now, review_notes="synthetic",
                       created_at=now, updated_at=now, **actor_entry(**over))
    s.add(a)
    s.commit()
    return a


def apify_sub(s, c, srv, a, **cfg):
    """Subscription approved under the two-person rule: requested by one user, approved by another."""
    sub = make_subscription(s, c, "apify_actor", {"actor_entry_id": a.public_id, "api_base": srv.base, **cfg})
    requester, approver = _user(s, c.workspace_id, "Analyst"), _user(s, c.workspace_id, "Admin")
    sub.approved_by = approver.id
    s.add(m.CIEvent(workspace_id=c.workspace_id, company_id=c.id, actor=f"user:{requester.id}",
                    action="activation_requested", detail={"subscription": sub.public_id}, created_at=utcnow()))
    s.commit()
    return sub


def run(sub):
    return run_subscription(TestingSessionLocal, sub.id, sleep=lambda x: None)


def items(s, c):
    s.expire_all()
    return s.query(m.CIItem).filter_by(company_id=c.id).order_by(m.CIItem.id).all()


def runs(s):
    s.expire_all()
    return s.query(m.CIApifyRun).order_by(m.CIApifyRun.id).all()


def test_full_run_ingests_through_the_common_pipeline(apify_env, caplog):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv)
    caplog.set_level(logging.DEBUG)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws), input={"maxComments": 50}))
    assert out["error"] is None and out["status"] == "succeeded", out
    got = items(s, c)
    assert [(i.item_type, i.external_id) for i in got] == [("post", "yt:comment:v1"), ("comment", "yt:comment:t1"),
                                                           ("reply", "yt:comment:t1.r1")]
    assert all(i.discovered_via == f"apify:{ACTOR}@1.2.3" and i.source_id == "apify_actor" for i in got)
    assert got[1].relevance == "thread_context" and got[1].author_key and "viewer1" not in got[1].author_key
    check_capabilities("apify_actor", {i.item_type for i in got})
    assert out["gaps"] == {"apify_out_of_scope_item_dropped": 1}        # the Instagram record never enters
    (start,) = mock.posts()
    assert start["query"] == {"build": "1.2.3", "timeout": "300", "memory": "512", "maxItems": "500",
                              "maxTotalChargeUsd": "0.2500"}
    import json as _j
    assert _j.loads(start["body"])["proxyConfiguration"] == {"useApifyProxy": False}
    assert all(r["headers"]["authorization"] == f"Bearer {TOKEN}" for r in srv.log)
    assert all(TOKEN not in str(r["query"]) for r in srv.log)            # never in a URL
    (r,) = runs(s)
    assert (r.status, r.usage_usd, r.items_read, r.apify_run_id, r.dataset_id) == ("SUCCEEDED", 0.05, 4, "run1", "ds1")
    assert r.ingested_at is not None
    blobs = [caplog.text, str(out)] + [str(h.detail) for h in s.query(m.CISourceHealth).all()]
    blobs += [str(e.detail) for e in s.query(m.CIEvent).all()] + [f"{i.url} {i.external_id}" for i in got]
    assert all(TOKEN not in b for b in blobs)


def test_default_zero_budget_blocks_before_any_request(apify_env, monkeypatch):
    s, srv, ws, c = apify_env
    ApifyMock(srv)
    monkeypatch.setattr(settings, "APIFY_TOTAL_BUDGET_USD", 0.0)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws)))
    assert out["error"] == "apify_budget_not_configured" and srv.log == [] and runs(s) == []


def test_unapproved_budget_counts_as_zero(apify_env, monkeypatch):
    s, srv, ws, c = apify_env
    ApifyMock(srv)
    monkeypatch.setattr(settings, "APIFY_BUDGET_APPROVED_AT", None)
    assert run(apify_sub(s, c, srv, approved_actor(s, ws)))["error"] == "apify_budget_not_configured"
    assert srv.log == []


def test_missing_token_blocks_without_requests(apify_env, monkeypatch):
    s, srv, ws, c = apify_env
    ApifyMock(srv)
    monkeypatch.delenv("APIFY_TOKEN")
    assert run(apify_sub(s, c, srv, approved_actor(s, ws)))["error"] == "apify_token_not_configured"
    assert srv.log == []


def _spent(s, ws, sub, a, usage, days_ago=0):
    s.add(m.CIApifyRun(workspace_id=ws, subscription_id=sub.id, actor_entry_id=a.id, actor_id=ACTOR, build="1.2.3",
                       mode="run", status="SUCCEEDED", apify_run_id=f"old-{uuid.uuid4().hex[:6]}",
                       charge_cap_usd=usage, usage_usd=usage, items_read=0,
                       started_at=utcnow() - timedelta(days=days_ago), ingested_at=utcnow()))
    s.commit()


def test_total_budget_of_15_usd_is_a_hard_lifetime_cap(apify_env):
    """USD 15 in total: spend from any month and any workspace counts; a run starts only if
    its per-run cap still fits (here 14.75 spent + 0.25 cap = 15.00 fits; 14.80 + 0.25 does not)."""
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv)
    a = approved_actor(s, ws)
    sub = apify_sub(s, c, srv, a)
    _spent(s, ws, sub, a, 10.0, days_ago=60)                     # earlier months count too
    _spent(s, ws, sub, a, 4.80)
    assert run(sub)["error"] == "apify_budget_exhausted" and mock.posts() == []
    s.query(m.CIApifyRun).filter_by(usage_usd=4.80).update({"usage_usd": 4.75, "charge_cap_usd": 4.75})
    s.commit()
    assert run(sub)["error"] is None and len(mock.posts()) == 1


def test_reserved_caps_count_until_usage_is_known(apify_env):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv)
    a = approved_actor(s, ws, max_charge_usd_per_run=5.0)
    other = apify_sub(s, c, srv, a)
    for _ in range(3):                                            # three in-flight runs reserve 3 x 5.00
        s.add(m.CIApifyRun(workspace_id=ws, subscription_id=other.id, actor_entry_id=a.id, actor_id=ACTOR,
                           build="1.2.3", mode="run", status="RUNNING", apify_run_id=uuid.uuid4().hex,
                           charge_cap_usd=5.0, usage_usd=None, items_read=0, started_at=utcnow()))
    s.commit()
    assert run(apify_sub(s, c, srv, a))["error"] == "apify_budget_exhausted" and mock.posts() == []


def test_apify_account_limit_blocks_new_runs(apify_env):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv, usage=0.0, account_max=0.1)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws)))
    assert out["error"] == "apify_account_limit_reached" and mock.posts() == [] and runs(s) == []


def test_interrupted_ingestion_resumes_without_a_second_start(apify_env):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv, dataset_fail=True)
    sub = apify_sub(s, c, srv, approved_actor(s, ws))
    first = run(sub)
    assert first["error"] == "http_error" and len(mock.posts()) == 1
    mock.dataset_fail = False
    second = run(sub)
    assert second["error"] is None and len(mock.posts()) == 1           # resumed, not restarted
    assert len(items(s, c)) == 3 and len(runs(s)) == 1


def test_unknown_start_outcome_blocks_until_reviewed(apify_env):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv, start_status=503)
    sub = apify_sub(s, c, srv, approved_actor(s, ws))
    assert run(sub)["error"] == "http_error"
    assert len(mock.posts()) == 1                                         # a start is never retried
    assert runs(s)[0].status == "start_unknown"
    again = run(sub)
    assert again["error"] == "apify_start_outcome_unknown" and len(mock.posts()) == 1


def test_payment_required_is_refused_and_releases_the_reservation(apify_env):
    s, srv, ws, c = apify_env
    ApifyMock(srv, start_status=402)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws)))
    assert out["error"] == "payment_required"
    (r,) = runs(s)
    assert (r.status, r.usage_usd, r.charge_cap_usd) == ("start_refused", 0.0, 0.0)   # nothing was started


@pytest.mark.parametrize("final", ["FAILED", "TIMED-OUT"])
def test_unsuccessful_runs_are_reported_and_partial_data_kept(apify_env, final):
    s, srv, ws, c = apify_env
    ApifyMock(srv, statuses=("RUNNING", final), dataset=DATASET[:1])
    out = run(apify_sub(s, c, srv, approved_actor(s, ws)))
    assert out["gaps"].get(f"apify_run_{final.lower().replace('-', '_')}") == 1
    assert len(items(s, c)) == 1 and runs(s)[0].status == final


def test_overrunning_run_is_aborted(apify_env):
    s, srv, ws, c = apify_env
    ApifyMock(srv, statuses=("RUNNING",), dataset=[])
    out = run(apify_sub(s, c, srv, approved_actor(s, ws, timeout_s=60)))
    assert out["gaps"].get("apify_run_aborted_by_apex") == 1
    assert [r for r in srv.log if r["path"].endswith("/abort")] and runs(s)[0].status == "ABORTED"


def test_existing_dataset_mode_never_starts_an_actor(apify_env):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws), dataset_id="ds1"))
    assert out["error"] is None and mock.posts() == [] and len(items(s, c)) == 3
    assert runs(s)[0].mode == "dataset" and runs(s)[0].charge_cap_usd == 0.0


def test_duplicates_with_the_official_youtube_connector_are_linked(apify_env, monkeypatch):
    s, srv, ws, c = apify_env
    ApifyMock(srv)
    srv.route("/videos", json_ok({"items": [{"id": "v1", "snippet": {"title": "Zentora Crunch unboxing",
                                                                     "description": ""}}]}))
    srv.route("/commentThreads", json_ok({"items": [{"snippet": {"totalReplyCount": 0, "topLevelComment": {
        "id": "t1", "snippet": {"textOriginal": "Is it vegan?"}}}}]}))
    monkeypatch.setenv("CI_SECRET_YT", "k")
    run(make_subscription(s, c, "youtube_data_api", {"api_base": srv.base, "video_ids": ["v1"]},
                          secret_ref="CI_SECRET_YT"))
    run(apify_sub(s, c, srv, approved_actor(s, ws)))
    got = items(s, c)
    official = {i.url: i.id for i in got if i.source_id == "youtube_data_api"}
    linked = [i for i in got if i.source_id == "apify_actor" and i.duplicate_of_id]
    assert {i.duplicate_of_id for i in linked} == set(official.values())   # linked, not deleted


def test_unapproved_revoked_or_foreign_actor_entries_are_refused(apify_env):
    s, srv, ws, c = apify_env
    ApifyMock(srv)
    other_ws = make_workspace(s, "Other Fund")
    foreign = approved_actor(s, other_ws)
    assert run(apify_sub(s, c, srv, foreign))["error"] == "apify_actor_not_approved"
    revoked = approved_actor(s, ws, build="1.2.4")
    revoked.status = "revoked"
    s.commit()
    assert run(apify_sub(s, c, srv, revoked))["error"] == "apify_actor_not_approved"
    assert srv.log == []


def test_policy_is_rechecked_at_run_time(apify_env):
    s, srv, ws, c = apify_env
    ApifyMock(srv)
    a = approved_actor(s, ws)
    a.input_template = {"startUrls": [{"url": "https://www.instagram.com/zentora/"}]}   # tampered after approval
    s.commit()
    out = run(apify_sub(s, c, srv, a))
    assert out["error"].startswith("apify_actor_no_longer_valid") and srv.log == []


def test_input_override_cannot_add_proxies_or_gap_urls(apify_env):
    s, srv, ws, c = apify_env
    mock = ApifyMock(srv)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws),
                        input={"startUrls": [{"url": "https://www.tiktok.com/@zentora"}]}))
    assert out["error"] == "coverage_gap_platform" and mock.posts() == [] and runs(s) == []


# ------------------------------------------------------------------ API: registry, approval, status
import tests.test_ci_api as _api  # noqa: E402

_company = _api._company
team = _api.team            # fixture reuse (pytest discovers it by name in this module)

REVIEW = {"terms_url": "https://synthetic.example.test/actor-terms", "source_code_url": "https://synthetic.example.test/src",
          "terms_reviewed_at": "2026-11-01T10:00:00", "implementation_reviewed_at": "2026-11-01T11:00:00",
          "reviewer": "Synthetic Reviewer", "review_notes": "Uses the official YouTube Data API; free; no proxy.",
          "confirmations": ["pricing_verified", "no_proxy", "no_login_or_cookies",
                            "no_fingerprinting_or_stealth", "terms_permit_collection", "implementation_reviewed"]}


def test_actor_registry_api_review_and_status(client, team, monkeypatch):
    H, (ws, ws2) = team
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    st = client.get("/api/v2/consumer-intel/apify/status", headers=H["Viewer"]).json()
    assert st["token"] == {"configured": False} and st["total_budget_usd"] == 0.0 and st["runs_blocked"] is True
    monkeypatch.setenv("APIFY_TOKEN", TOKEN)
    st = client.get("/api/v2/consumer-intel/apify/status", headers=H["Viewer"])
    assert st.json()["token"] == {"configured": True} and TOKEN not in st.text
    assert client.get("/api/v2/consumer-intel/sources", headers=H["Viewer"]).json()["apify"]["runs_blocked"] is True

    url = "/api/v2/consumer-intel/apify/actors"
    body = {"workspace_id": ws, **actor_entry()}
    assert client.post(url, headers=H["Viewer"], json=body).status_code == 403
    assert client.post(url, headers=H["Outsider"], json=body).status_code == 404
    r = client.post(url, headers=H["Analyst"], json={**body, "pricing_model": "rental"})
    assert r.status_code == 422                                           # rentals rejected at the schema
    r = client.post(url, headers=H["Analyst"], json={**body, "allowed_input_hosts": ["www.instagram.com"]})
    assert r.json()["detail"] == "coverage_gap_platform"
    r = client.post(url, headers=H["Analyst"], json={**body, "input_template": {"apiToken": TOKEN}})
    assert r.json()["code"] == "SECRET_IN_CONFIG" and TOKEN not in r.text
    entry = client.post(url, headers=H["Analyst"], json=body).json()
    assert entry["status"] == "pending"
    approve = f"{url}/{entry['id']}/approve"
    assert client.post(approve, headers=H["Analyst"], json=REVIEW).status_code == 403          # role
    assert client.post(approve, headers=H["Outsider"], json=REVIEW).status_code == 404         # tenant
    r = client.post(approve, headers=H["Partner"], json={**REVIEW, "confirmations": ["no_proxy"]})
    assert r.status_code == 422 and "pricing_verified" in r.json()["missing"]
    ok = client.post(approve, headers=H["Partner"], json=REVIEW).json()
    assert ok["status"] == "approved" and ok["reviewer"] == "Synthetic Reviewer"
    assert [a["id"] for a in client.get(f"{url}?workspace_id={ws}", headers=H["Viewer"]).json()["items"]] == [entry["id"]]
    assert client.get(f"{url}?workspace_id={ws}", headers=H["Outsider"]).status_code == 404

    cid = _company(client, H["Analyst"], ws)
    subs = f"/api/v2/consumer-intel/companies/{cid}/subscriptions"
    base = {"source_id": "apify_actor", "label": "Apify YouTube comments"}
    r = client.post(subs, headers=H["Analyst"], json={**base, "config": {"actor_entry_id": entry["id"]},
                                                       "secret_ref": "CI_SECRET_APIFY"})
    assert r.json()["code"] == "INVALID_SECRET_REF"
    r = client.post(subs, headers=H["Analyst"], json={**base, "config": {"actor_entry_id": entry["id"],
                                                                        "input": {"proxyConfiguration": {}}}})
    assert r.json()["code"] == "APIFY_INPUT_REFUSED"
    r = client.post(subs, headers=H["Analyst"], json={**base, "config": {"actor_entry_id": entry["id"],
                                                                        "input": {"maxComments": 20}}})
    assert r.status_code == 201 and r.json()["status"] == "inactive"
    assert client.post(f"{url}/{entry['id']}/revoke", headers=H["Admin"]).json()["status"] == "revoked"
    assert client.get(f"/api/v2/consumer-intel/apify/runs?workspace_id={ws}", headers=H["Viewer"]).json()["items"] == []


def test_database_accepts_per_run_billed_actors_and_rejects_rentals(apify_env):
    from sqlalchemy.exc import IntegrityError

    s, srv, ws, c = apify_env
    mock = ApifyMock(srv, pricing=[{"pricingModel": "PAY_PER_EVENT"}])
    a = approved_actor(s, ws, pricing_model="pay_per_event")
    assert run(apify_sub(s, c, srv, a))["error"] is None and len(mock.posts()) == 1
    with pytest.raises(IntegrityError):
        approved_actor(s, ws, build="9.9.9", pricing_model="rental")
    s.rollback()
