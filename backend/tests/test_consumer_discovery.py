"""Autonomous consumer discovery: Apify client, adapters, discovery, orchestration, report and API.

All Apify traffic goes through FakeApifyTransport (an in-memory implementation of the Apify API v2 HTTP
surface), so the production ApifyApi client, orchestrator, adapters and ingestion pipeline are what is
tested. These are MOCK tests: they do not prove the live Apify service behaves the same (see
scripts/apify_live_test.py for the guarded live verification).
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

import db.models as m
from consumer_intel.discovery import adapters as AD
from consumer_intel.discovery import discover as DS
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery import report as RP
from consumer_intel.discovery.apify_api import (ApifyApi, ApifyConfigError, ApifyContractError, ApifyHTTPError)
from consumer_intel.discovery.config import HARD, Limits, limits, load_registry
from consumer_intel.discovery.mock_apify import ActorScript, FakeApifyTransport, synthetic_scenario
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.test_diligence_workflow import api, make_tenant  # noqa: F401 (fixture)

TOKEN = "t-123"
REG, _ = load_registry()
A = {k: v.actor_id for k, v in REG.items()}


@pytest.fixture(autouse=True)
def _token_auth_mode(monkeypatch):
    # these tests exercise token mode; a host that runs in proxy mode must not change them
    monkeypatch.delenv("APIFY_AUTH_MODE", raising=False)


def client(scripts, **kw):
    t = FakeApifyTransport(scripts, token=TOKEN)
    return ApifyApi(TOKEN, transport=t, sleep=lambda s: None, **kw), t


# =========================================================================== client (unit)
@pytest.mark.unit
def test_client_requires_a_token(monkeypatch):
    monkeypatch.delenv("APIFY_API_TOKEN", raising=False)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with pytest.raises(ApifyConfigError):
        ApifyApi()
    monkeypatch.setenv("APIFY_API_TOKEN", "x")
    assert "x" not in repr(ApifyApi())


@pytest.mark.unit
def test_auth_header_start_poll_and_paginated_dataset():
    items = [{"id": i, "text": f"r{i}"} for i in range(620)]
    api_, t = client({A["reddit"]: ActorScript(items=items, polls_until_done=3, usage_usd=0.12)})
    run = api_.start_run(A["reddit"], {"searches": ["x"]}, max_items=600, timeout_s=60, memory_mb=512, max_charge_usd=0.5)
    assert run.status == "READY" and run.dataset_id
    method, url, params = t.log[-1]
    assert method == "POST" and url.endswith("/v2/acts/clearpath~reddit-search-scraper/runs")
    assert params["maxItems"] == 600 and params["maxTotalChargeUsd"] == "0.5000" and params["timeout"] == 60
    fin = api_.wait_for_run(run.run_id, deadline_s=600, poll_s=1)
    assert (fin.status, fin.usage_usd) == ("SUCCEEDED", 0.12)
    got = list(api_.dataset_items(fin.dataset_id, max_items=1000, page_size=250))
    assert len(got) == 600                         # maxItems cap enforced by the run, pages of 250 followed
    assert sum(1 for x in t.log if "/datasets/" in x[1]) == 3


@pytest.mark.unit
def test_transient_errors_are_retried_with_backoff_and_auth_errors_are_not():
    sleeps = []
    t = FakeApifyTransport({A["reddit"]: ActorScript(items=[{"x": 1}], dataset_http_failures=[503, 429, 502])},
                           token=TOKEN)
    api_ = ApifyApi(TOKEN, transport=t, sleep=sleeps.append, backoff_s=1.0, max_retries=3)
    run = api_.start_run(A["reddit"], {}, max_items=1, timeout_s=10, memory_mb=256, max_charge_usd=0.1)
    assert list(api_.dataset_items(run.dataset_id, max_items=1)) == [{"x": 1}]      # reads are retried
    assert sleeps == [1.0, 2.0, 4.0]
    bad = ApifyApi("wrong", transport=t, sleep=sleeps.append)
    with pytest.raises(ApifyHTTPError) as e:
        bad.me()
    assert e.value.status == 401 and e.value.code == "authentication_failed" and not e.value.retryable


@pytest.mark.unit
@pytest.mark.parametrize("failure", [503, 429, 0])
def test_starting_a_run_is_never_retried(failure):
    """A timeout, connection error or 5xx may mean Apify started the run: sending the start again could start
    a second paid run under one spend reservation. Each start is sent once; the caller decides what it means."""
    sleeps = []
    t = FakeApifyTransport({A["reddit"]: ActorScript(start_http_failures=[failure])}, token=TOKEN)
    with pytest.raises(ApifyHTTPError) as e:
        ApifyApi(TOKEN, transport=t, sleep=sleeps.append, max_retries=3).start_run(
            A["reddit"], {}, max_items=1, timeout_s=10, memory_mb=256, max_charge_usd=0.1)
    assert e.value.status == failure and sleeps == []
    assert sum(1 for meth, u, _p in t.log if meth == "POST" and u.endswith("/runs")) == 1


@pytest.mark.unit
def test_malformed_responses_raise_contract_errors_and_runaway_runs_are_aborted():
    api_, _ = client({A["reddit"]: ActorScript(items=[{"x": 1}], malformed_dataset=True),
                      A["amazon_reviews"]: ActorScript(never_finishes=True)})
    run = api_.start_run(A["reddit"], {}, max_items=5, timeout_s=10, memory_mb=256, max_charge_usd=0.1)
    with pytest.raises(ApifyContractError):
        list(api_.dataset_items(run.dataset_id, max_items=5))
    clock = iter(range(0, 10000, 50))
    api2 = ApifyApi(TOKEN, transport=api_.t, sleep=lambda s: None, monotonic=lambda: next(clock))
    r2 = api2.start_run(A["amazon_reviews"], {}, max_items=5, timeout_s=10, memory_mb=256, max_charge_usd=0.1)
    fin = api2.wait_for_run(r2.run_id, deadline_s=120, poll_s=5)
    assert fin.status == "ABORTED" and "local runtime limit" in fin.status_message


# =========================================================================== adapters (unit)
@pytest.mark.unit
def test_adapters_read_candidate_fields_and_never_invent_missing_ones():
    r = AD.amazon_reviews({"reviewId": "R1", "reviewDescription": "Great taste", "ratingScore": "4.0 out of 5 stars",
                           "date": "Reviewed in India on 3 May 2024", "userName": "alice", "reviewUrl": "https://a/r1"}, {})[0]
    assert (r.source_review_id, r.text, r.rating, r.rating_scale, r.review_date, r.review_url) == \
        ("R1", "Great taste", Decimal("4.0"), Decimal("5"), datetime(2024, 5, 3), "https://a/r1")
    bare = AD.amazon_reviews({"text": "ok"}, {"source_url": "https://amazon.in/dp/X"})[0]
    assert (bare.rating, bare.rating_scale, bare.review_date, bare.source_review_id, bare.author, bare.review_url) == \
        (None, None, None, None, None, None)
    assert bare.source_url == "https://amazon.in/dp/X"
    yt = AD.youtube_comments({"cid": "c1", "comment": "nice", "publishedTimeText": "2 years ago"}, {})[0]
    assert yt.review_date is None                      # relative dates are not converted into invented dates
    rd = AD.reddit({"dataType": "comment", "id": "k1", "body": "meh", "parentId": "t3_x", "createdAt": "2025-01-02T10:00:00Z"}, {})[0]
    assert (rd.item_type, rd.review_date, rd.parent_id) == ("comment", datetime(2025, 1, 2, 10, 0), "t3_x")
    with pytest.raises(AD.Rejected):
        AD.instagram_comments({"id": "1", "text": "  "}, {})
    raw = AD.redact_raw({"ownerUsername": "bob", "nested": {"author": "c"}, "text": "t"}, lambda v: "anon")
    assert raw == {"ownerUsername": "anon", "nested": {"author": "anon"}, "text": "t"}


@pytest.mark.unit
def test_input_builders_never_send_proxy_cookie_or_login_settings():
    from consumer_intel.apify.policy import FORBIDDEN_INPUT_FRAGMENTS, _norm, _walk

    params = {"queries": ["a"], "url": "https://x", "query": "q", "urls": ["https://y"], "max_items": 5}
    for name, b in AD.INPUT_BUILDERS.items():
        for path, k, _ in _walk(b(params)):
            assert not any(f in _norm(k) for f in FORBIDDEN_INPUT_FRAGMENTS), (name, path)


@pytest.mark.unit
def test_limits_are_conservative_and_clamped(monkeypatch):
    d = limits()
    assert d.max_records_per_actor == 50 and d.max_spend_per_collection_usd == Decimal("2.00")
    assert limits({"max_records_per_actor": 10_000}).max_records_per_actor == HARD.max_records_per_actor
    monkeypatch.setenv("APEX_APIFY_MAX_SPEND_PER_COMPANY_USD", "999")
    assert limits().max_spend_per_company_usd == HARD.max_spend_per_company_usd
    with pytest.raises(ValueError):
        limits({"max_concurrent_runs": -1})


@pytest.mark.unit
def test_actor_ids_are_configuration(monkeypatch):
    monkeypatch.setenv("APEX_APIFY_ACTOR_REDDIT", "someone/other-reddit")
    assert load_registry()[0]["reddit"].actor_id == "someone/other-reddit"


# =========================================================================== discovery and planning (unit)
@pytest.mark.unit
def test_discovery_classifies_sources_and_plans_with_visible_gaps():
    hits = [AD.Hit("search_result", "https://www.moonbrew.example/", "Moon Brew official", query="x"),
            AD.Hit("search_result", "https://www.amazon.in/Moon-Brew-Cold-Coffee/dp/B0ABCDEF12?ref=x", "Moon Brew Cold Coffee",
                   query="Moon Brew amazon.in"),
            AD.Hit("search_result", "https://www.amazon.in/x/dp/B0ZZZZZZ99", "Rival Co coffee", query="Rival Co amazon.in"),
            AD.Hit("search_result", "https://www.flipkart.com/moon-brew/p/itm123", "Moon Brew on Flipkart", query="x"),
            AD.Hit("search_result", "https://www.instagram.com/moonbrew/", "Moon Brew (@moonbrew)", query="x"),
            AD.Hit("search_result", "https://www.instagram.com/p/ABC/", "a post", query="x"),
            AD.Hit("search_result", "https://www.reddit.com/r/coffee/comments/1/moon_brew/", "Moon Brew?", query="x"),
            AD.Hit("search_result", "https://www.youtube.com/watch?v=V1", "Moon Brew review", query="x"),
            AD.Hit("search_result", "https://blog.example/a", "Moon Brew vs Sleepy Owl", query="x"),
            AD.Hit("page", "https://www.moonbrew.example/products/cold-brew-cans", "Moon Brew Cold Brew Cans | Moon Brew")]
    d = DS.discover({"brand": "Moon Brew", "website": None, "products": ["Cold Coffee"], "competitors": ["Rival Co"]}, hits)
    assert d.official_site == "https://www.moonbrew.example" and d.official_site_basis == "search_result"
    assert [x["asin"] for x in d.marketplace_listings if x["marketplace"] == "amazon"] == ["B0ABCDEF12", "B0ZZZZZZ99"]
    assert {x["owner"] for x in d.marketplace_listings} == {"brand", "competitor"}
    assert [p["handle"] for p in d.social_profiles] == ["moonbrew"]            # post URLs are not profiles
    assert any(c["name"] == "Sleepy Owl" and c["status"] == "suggested" for c in d.competitors)
    assert any(p["name"] == "Cold Brew Cans" and p["status"] == "suggested" for p in d.products)
    reg, uns = load_registry()
    jobs = DS.plan(d, {"category": "beverages"}, reg, uns, Limits())
    kinds = [(j.source_kind, j.unavailable_reason is None) for j in jobs]
    assert ("reddit", True) in kinds and ("amazon_reviews", True) in kinds and ("instagram_comments", True) in kinds
    assert ("flipkart", False) in kinds and ("instagram_ads", False) in kinds and ("brand_website_reviews", False) in kinds
    assert any(j.competitor == "Rival Co" and j.unavailable_reason is None for j in jobs)
    capped = DS.plan(d, {}, reg, uns, Limits(max_collection_jobs=1))
    assert sum(1 for j in capped if not j.unavailable_reason) == 1 and any(
        (j.unavailable_reason or "").startswith("skipped") for j in capped)


# =========================================================================== orchestration (Postgres)
_SESSIONS: list = []


def _session():
    s = TestingSessionLocal()
    _SESSIONS.append(s)
    return s


@pytest.fixture(autouse=True)
def _close_sessions():
    yield
    while _SESSIONS:
        _SESSIONS.pop().close()     # never leave a transaction open (it would block the next test's TRUNCATE)


@pytest.fixture
def tenant(clean_db):
    s = TestingSessionLocal()
    t = make_tenant(s, "cd")
    s.commit()
    s.close()
    return t


INPUTS = {"brand": "Brightleaf Oat Co", "website": "https://www.brightleafoats.example", "products": ["Oat Milk"],
          "category": "food", "competitors": ["Competitor Alpha Oats"], "geography": "IN"}


# A collection-specific approval for the brand query on the reviewed Reddit Actor (live-path tests).
LIVE_APPROVAL = {"ref": "TEST-LIVE-1", "approved_on": "2026-12-07", "brand": INPUTS["brand"], "source_kind": "reddit",
                 "actor_id": REG["reddit"].actor_id, "scope": [f'"{INPUTS["brand"]}"'], "max_records": 10,
                 "max_spend_usd": "0.05", "cost_responsibility": "developer_pays_platform"}


def run_with(t, scripts, *, mode="mock", lim=None, inputs=None, token=TOKEN):
    s = _session()
    run = OR.create_run(s, t.user.id, t.ws, t.decision, dict(inputs or INPUTS), mode, lim)
    transport = FakeApifyTransport(scripts, token=TOKEN)
    api_ = ApifyApi(token, transport=transport, sleep=lambda x: None)
    out = OR.execute(s, run.public_id, lambda r: api_, poll_s=0)
    return s, out, transport


def jobs_of(s, run):
    """First job per (source, competitor); all jobs per source are in jobs_all()."""
    out = {}
    for j in s.query(m.CICollectionJob).filter_by(run_id=run.id).order_by(m.CICollectionJob.id):
        out.setdefault((j.source_kind, j.competitor), j)
    return out


def jobs_all(s, run, kind):
    return s.query(m.CICollectionJob).filter_by(run_id=run.id, source_kind=kind).order_by(m.CICollectionJob.id).all()


def test_full_mock_collection_discovers_collects_dedups_and_analyses(tenant):
    scripts = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    s, run, t = run_with(tenant, scripts)
    assert run.status == "succeeded", (run.error, run.summary)
    d = run.discovered
    assert d["official_site"] == "https://www.brightleafoats.example"
    assert [x["asin"] for x in d["marketplace_listings"]] == ["B0SYNTH001", "B0SYNTH002"]
    jobs = jobs_of(s, run)
    for key in (("reddit", None), ("amazon_reviews", None), ("amazon_reviews", "Competitor Alpha Oats"),
                ("instagram_comments", None), ("youtube_comments", None)):
        j = jobs[key]
        assert (j.status, j.collection_mode) == ("succeeded", "mock") and j.actor_run_id and j.dataset_id, key
        assert j.records_retrieved > 0 and j.records_accepted > 0
    assert jobs[("instagram_ads", None)].status == "inaccessible"         # a source limitation, not a failure
    metas = s.query(m.CIReviewMeta).filter_by(run_id=run.id).all()
    assert metas and {x.verification_status for x in metas} == {"synthetic"} and \
        {x.collection_method for x in metas} == {"apify_mock"}
    az = [x for x in metas if x.platform == "amazon" and x.competitor is None]
    assert az and all(x.rating is not None and x.actor_run_id and x.dataset_id for x in az)
    assert all("synthetic_user" not in str(x.raw) for x in metas)           # author handles pseudonymised in raw
    comp = [x for x in metas if x.competitor == "Competitor Alpha Oats"]
    assert comp and all(x.brand is None for x in comp)
    items = s.query(m.CIItem).filter(m.CIItem.company_id == run.company_id).all()
    assert all(i.processing_status in ("processed", "skipped") for i in items)
    assert sum(1 for i in items if i.duplicate_of_id) > 0                    # identical texts across platforms linked
    assert run.summary["records_accepted"] == sum(j.records_accepted for j in s.query(m.CICollectionJob).filter_by(
        run_id=run.id, phase="collection"))
    second_reddit = jobs_all(s, run, "reddit")[1]          # same records returned for the product query: all linked
    assert (second_reddit.records_retrieved, second_reddit.records_accepted, second_reddit.duplicates) == (10, 0, 10)
    assert Decimal(run.spend_usd) > 0
    # a second run collects nothing new: same source ids are recognised (incremental, no duplicates stored)
    before = s.query(m.CIItem).filter(m.CIItem.company_id == run.company_id).count()
    s2, run2, _ = run_with(tenant, scripts)
    assert run2.status in ("succeeded", "partial")
    assert s2.query(m.CIItem).filter(m.CIItem.company_id == run2.company_id).count() == before
    assert sum(j.duplicates for j in jobs_of(s2, run2).values()) > 0


def test_partial_failed_retried_and_malformed_sources_are_each_recorded(tenant):
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    sc[A["reddit"]].final_status, sc[A["reddit"]].status_message = "FAILED", "Actor crashed after 10 items"  # partial
    sc[A["youtube_comments"]] = ActorScript(start_http_error=404)                                          # failed
    sc[A["instagram_comments"]].fail_times = 1                                                            # retried
    sc[A["amazon_reviews"]].malformed_dataset = True                                                      # contract error
    s, run, t = run_with(tenant, sc)
    jobs = jobs_of(s, run)
    assert jobs[("reddit", None)].status == "partial" and "Actor crashed" in jobs[("reddit", None)].failure_reason
    assert jobs[("reddit", None)].records_accepted > 0
    assert jobs[("youtube_comments", None)].status == "failed" and "404" in jobs[("youtube_comments", None)].failure_reason
    ig = jobs[("instagram_comments", None)]
    assert (ig.status, ig.attempts) == ("succeeded", 2)
    az = jobs[("amazon_reviews", None)]
    assert az.status == "failed" and "dataset retrieval failed" in az.failure_reason and az.records_accepted == 0
    assert run.status == "partial" and run.summary["jobs"]["failed"] >= 2


def test_spend_cap_blocks_further_runs(tenant):
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    for a in sc.values():
        a.usage_usd = None                           # unknown cost: the reserved maximum counts
    s, run, _ = run_with(tenant, sc, lim={"max_spend_per_collection_usd": "1.0"})
    blocked = [j for j in s.query(m.CICollectionJob).filter_by(run_id=run.id) if j.status == "blocked_budget"]
    assert blocked and all("spend cap" in j.failure_reason for j in blocked)
    assert Decimal(run.spend_usd) <= Decimal("1.0")


def test_runtime_limit_aborts_runs_and_keeps_partial_items(tenant):
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    sc[A["reddit"]].never_finishes = True
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "mock",
                        {"max_runtime_s_per_run": 30})
    tick = iter(range(0, 100000, 20))
    api_ = ApifyApi(TOKEN, transport=FakeApifyTransport(sc, token=TOKEN), sleep=lambda x: None)
    out = OR.execute(s, run.public_id, lambda r: api_, poll_s=0, monotonic=lambda: next(tick))
    rd = jobs_of(s, out)[("reddit", None)]
    assert rd.status == "partial" and "ABORTED" in rd.failure_reason and rd.records_accepted > 0


def test_live_run_without_token_is_blocked_before_any_network_call(tenant, monkeypatch):
    monkeypatch.delenv("APIFY_API_TOKEN", raising=False)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live")
    assert run.status == "blocked_config" and "APIFY_API_TOKEN" in run.error
    assert s.query(m.CICollectionJob).filter_by(run_id=run.id).count() == 0


def test_live_run_requires_explicit_spend_confirmation_and_company_cap(tenant, monkeypatch):
    monkeypatch.setenv("APIFY_API_TOKEN", TOKEN)
    s = _session()
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live")
    assert e.value.code == "SPEND_NOT_CONFIRMED"
    s.rollback()
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00")
    assert e.value.code == "APPROVAL_REQUIRED"                 # collection-specific approval (collection policy)
    s.rollback()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                        approvals=[LIVE_APPROVAL])
    assert run.status == "queued" and Decimal(run.spend_cap_usd) == Decimal("2.00")
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    api_ = ApifyApi(TOKEN, transport=FakeApifyTransport(sc, token=TOKEN), sleep=lambda x: None)
    out = OR.execute(s, run.public_id, lambda r: api_, poll_s=0)
    # this is the live code path against the fake transport: records are marked live/unverified, as a real run would be
    assert out.mode == "live" and {x.collection_method for x in s.query(m.CIReviewMeta).filter_by(run_id=out.id)} == {"apify_live"}


def test_authentication_failure_stops_the_run(tenant):
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    s, run, _ = run_with(tenant, sc, token="wrong-token")
    assert run.status == "failed" and "authentication" in (run.error or "")


def test_report_has_every_section_with_counts_links_and_labels(tenant):
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    s, run, _ = run_with(tenant, sc)
    co = s.get(m.CICompany, run.company_id)
    rep = RP.build(s, co, run)
    keys = list(rep["sections"])
    assert len([k for k in keys if k[0].isdigit()]) >= 25 and rep["data_status"] == "synthetic"
    assert rep["sections"]["25_limitations"][0].startswith("SYNTHETIC DATA")
    neg = rep["sections"]["12_negative_themes"]
    assert neg and all(t["records"] == t["positive"] + t["negative"] + t["neutral"] for t in neg)
    ex = neg[0]["examples_negative"][0]
    assert ex["platform"] and (ex["url"] or ex["source_url"]) and ex["text"]
    assert rep["sections"]["20_verbatims"]["label"].startswith("Customer statement")
    assert rep["sections"]["10_sentiment"]["label"].startswith("Rule-based")
    md = RP.to_markdown(rep)
    assert "SYNTHETIC DATA" in md and "## 24. Investment implications" in md


def test_low_volume_and_empty_datasets(tenant):
    sc = {k: ActorScript(items=[]) for k in synthetic_scenario("x", [], [], None)}
    s, run, _ = run_with(tenant, sc)
    assert run.status == "partial" and run.summary["records_accepted"] == 0
    rep = RP.build(s, s.get(m.CICompany, run.company_id), run)
    assert rep["sections"]["6_total_reviews"]["unique_records"] == 0
    assert any("anecdotal" in x for x in rep["sections"]["25_limitations"])


# =========================================================================== API
def test_api_mock_run_reviews_report_and_exports(client, api, monkeypatch):
    monkeypatch.delenv("APIFY_API_TOKEN", raising=False)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    h, did = api("cd-api-a")
    hb, _ = api("cd-api-b")
    st = client.get("/api/v2/consumer-discovery/status", headers=h).json()
    assert st["apify_token_configured"] is False and st["live_collection_verified"] is False and st["mock_available"]
    assert st["actors"]["reddit"]["actor_id"] == "clearpath/reddit-search-scraper"
    assert st["actors"]["reddit"]["pricing"]["cost_responsibility"] == "developer_pays_platform"
    assert st["actors"]["amazon_reviews"]["pricing"]["reviewed"] is False
    assert st["collection_policy"]["hard_spend_ceiling_usd"] == "15.00"
    live = client.post(f"/api/v2/decisions/{did}/consumer-discovery/runs", headers=h,
                       json={"brand": "Brightleaf Oat Co", "mode": "live"})
    assert live.status_code == 202 and live.json()["status"] == "blocked_config"
    r = client.post(f"/api/v2/decisions/{did}/consumer-discovery/runs", headers=h, json={**INPUTS, "mode": "mock"})
    assert r.status_code == 202, r.text
    run = r.json()
    assert run["status"] == "succeeded" and run["mode"] == "mock" and run["live_verified"] is False
    ads = next(j for j in run["jobs"] if j["source"] == "instagram_ads")
    assert (ads["status"], ads["coverage"]) == ("inaccessible", "inaccessible")
    assert run["coverage"]["inaccessible"] >= 1 and run["coverage"]["collected"] >= 1
    assert run["coverage"]["collection_failed"] == 0 and "blocked_by_policy" in run["coverage_labels"]
    rv = client.get(f"/api/v2/decisions/{did}/consumer-discovery/reviews?platform=amazon&limit=5", headers=h).json()
    assert rv["total"] > 0 and rv["items"][0]["verification_status"] == "synthetic" and \
        rv["items"][0]["collection_method"] == "apify_mock" and rv["items"][0]["actor_run_id"]
    assert client.get(f"/api/v2/decisions/{did}/consumer-discovery/reviews?q=refund", headers=h).json()["total"] > 0
    md = client.get(f"/api/v2/decisions/{did}/consumer-discovery/report?format=markdown", headers=h)
    assert md.status_code == 200 and "SYNTHETIC DATA" in md.text
    docx = client.get(f"/api/v2/decisions/{did}/consumer-discovery/report?format=docx", headers=h)
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    pdf = client.get(f"/api/v2/decisions/{did}/consumer-discovery/report?format=pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    assert client.get(f"/api/v2/consumer-discovery/runs/{run['id']}", headers=hb).status_code == 404
    assert client.get(f"/api/v2/decisions/{did}/consumer-discovery/reviews", headers=hb).status_code == 404
    rr = client.post(f"/api/v2/consumer-discovery/runs/{run['id']}/rerun", headers=h, json={})
    assert rr.status_code == 202 and rr.json()["id"] != run["id"]
    assert settings.ENABLE_AUTH
