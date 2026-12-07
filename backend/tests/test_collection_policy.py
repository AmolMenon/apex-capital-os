"""The consumer collection policy: one authority for planning and execution, cost responsibility,
collection-specific approvals, pilot scale before platform terms are verified, and the hard spend ceiling.

Every Apify call here goes to FakeApifyTransport. Nothing reaches Apify and nothing is spent.
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
from datetime import date
from decimal import Decimal

import pytest

import db.models as m
from consumer_intel import collection_policy as CP
from consumer_intel.apify import policy as GENERIC
from consumer_intel.discovery import adapters as AD
from consumer_intel.discovery import discover as DS
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery import report as RP
from consumer_intel.discovery.apify_api import ApifyApi
from consumer_intel.discovery.config import HARD, Limits, load_registry
from consumer_intel.discovery.mock_apify import SYNTHETIC_REVIEWED_PRICING, FakeApifyTransport, synthetic_scenario
from tests.test_consumer_discovery import INPUTS, TOKEN, _close_sessions, _session, jobs_all, tenant  # noqa: F401
from tests.test_diligence_workflow import make_tenant

REG, UNSUPPORTED = load_registry()
REDDIT = REG["reddit"]
DOC = pathlib.Path(__file__).resolve().parents[2] / "docs" / "CONSUMER_COLLECTION_POLICY.md"
BRAND = INPUTS["brand"]
BRAND_QUERY = f'"{BRAND}"'


def approval(**kw) -> dict:
    a = {"ref": "TEST-APPROVAL-1", "approved_on": "2026-12-07", "brand": BRAND, "source_kind": "reddit",
         "actor_id": REDDIT.actor_id, "scope": [BRAND_QUERY], "max_records": 10, "max_spend_usd": "0.05",
         "cost_responsibility": CP.COST_DEVELOPER}
    a.update(kw)
    return a


def ppe(prices: dict, user_pays=None) -> dict:
    info = {"pricingModel": "PAY_PER_EVENT",
            "pricingPerEvent": {"actorChargeEvents": {k: {"eventPriceUsd": v} for k, v in prices.items()}}}
    if user_pays is not None:
        info["isPPEPlatformUsagePaidByUser"] = user_pays
    return info


REVIEWED = CP.pricing_from_actor({"pricingInfos": [SYNTHETIC_REVIEWED_PRICING]})


def authorise(**kw):
    args = dict(brand=BRAND, source_kind="reddit", platform="reddit", actor_id=REDDIT.actor_id, scope=BRAND_QUERY,
                requested_items=50, requested_charge_usd=Decimal("0.50"), declared=REDDIT.pricing, actual=REVIEWED,
                approvals=CP.parse_approvals([approval()]), spent_total_usd=Decimal("0"))
    args.update(kw)
    return CP.authorise_run(**args)


# =========================================================================== one authority (unit)
@pytest.mark.unit
def test_every_registry_actor_is_classified_by_the_policy():
    for key, spec in REG.items():
        src = CP.source_for_platform(spec.platform)
        assert src is not None or spec.platform in CP.NOT_IN_POLICY, key
        if spec.enabled:
            assert CP.planning_refusal(key, spec.platform) is None, key       # nothing enabled is outside the policy
    assert CP.planning_refusal("google_maps_reviews", "google_maps").startswith("outside the collection policy")
    assert CP.planning_refusal("instagram_ads", "instagram") == CP.SOURCE_LIMITATIONS["instagram_ads"]
    assert {s.key for s in CP.SOURCES} == {"reddit", "youtube", "instagram", "marketplace", "brand_website", "open_web"}


@pytest.mark.unit
def test_the_generic_connector_reads_the_same_policy_and_stays_narrower():
    assert GENERIC.FORBIDDEN_INPUT_FRAGMENTS is CP.FORBIDDEN_INPUT_FRAGMENTS
    assert GENERIC.GAP_HOST_SUFFIXES is CP.GENERIC_CONNECTOR_REFUSED_HOSTS
    assert set(CP.NOT_IN_POLICY_HOSTS) <= set(GENERIC.GAP_HOST_SUFFIXES)
    allowed = {p for k in CP.GENERIC_CONNECTOR_SOURCES for p in CP.SOURCE_BY_KEY[k].platforms}
    assert GENERIC.PERMITTED_PLATFORMS <= allowed            # every platform the connector accepts is in the policy


@pytest.mark.unit
def test_the_planner_applies_the_policy_to_every_job(monkeypatch):
    d = DS.Discovered(brand="Moon Brew", aliases=["Moon Brew"], official_site=None, official_site_basis="none")
    d.review_sites = [{"site": "google_maps", "url": "https://maps.google.com/?cid=1"}]
    reg = dict(REG)
    reg["google_maps_reviews"] = dataclasses.replace(REG["google_maps_reviews"], enabled=True)  # enabled by config...
    jobs = {j.source_kind: j for j in DS.plan(d, {"category": "restaurant"}, reg, UNSUPPORTED, Limits())}
    assert jobs["google_maps_reviews"].unavailable_reason.startswith("outside the collection policy")  # ...still out
    assert jobs["instagram_ads"].unavailable_reason == CP.SOURCE_LIMITATIONS["instagram_ads"]
    assert jobs["reddit"].unavailable_reason is None
    # the planner asks the policy module itself: a change there changes the plan
    monkeypatch.setattr(CP, "planning_refusal", lambda k, p: "test refusal" if p == "reddit" else None)
    jobs = {j.source_kind: j for j in DS.plan(d, {}, REG, UNSUPPORTED, Limits())}
    assert jobs["reddit"].unavailable_reason == "test refusal"


@pytest.mark.unit
def test_run_inputs_never_carry_logins_proxies_or_platforms_outside_the_policy():
    for bad, code in (({"proxyConfiguration": {"useApifyProxy": True}}, "forbidden_input_key"),
                      ({"loginCookies": "x"}, "forbidden_input_key"),
                      ({"startUrls": [{"url": "https://www.facebook.com/brand"}]}, "platform_outside_policy")):
        with pytest.raises(CP.PolicyRefusal) as e:
            CP.check_run_input(bad)
        assert e.value.code == code
    params = {"queries": ["a"], "url": "https://x.example", "query": "q", "urls": ["https://y.example"], "max_items": 10}
    for b in AD.INPUT_BUILDERS.values():
        CP.check_run_input({k: v for k, v in b(params).items() if v is not None})


# =========================================================================== the Reddit Actor (unit)
@pytest.mark.unit
def test_reddit_uses_the_reviewed_clearpath_actor_with_its_own_input_fields():
    assert REDDIT.actor_id == "clearpath/reddit-search-scraper" and REDDIT.input_builder == "reddit_clearpath"
    raw = json.loads((pathlib.Path(DS.__file__).with_name("actors.json")).read_text())
    assert "trudax" not in json.dumps(raw["actors"])                      # the rejected Actor is gone
    inp = AD.INPUT_BUILDERS["reddit_clearpath"]({"query": BRAND_QUERY, "max_items": 10})
    assert inp == {"query": BRAND_QUERY, "contentType": "both", "maxResults": 5, "sort": "relevance", "timeFilter": "",
                   "requireQueryTerms": True, "exactQuotedWords": True, "autoDiscoverSubreddits": True,
                   "maxSubreddits": 5}
    assert 2 * inp["maxResults"] <= 10                                     # posts + comments within the record limit
    assert (REDDIT.max_items, REDDIT.timeout_s, REDDIT.memory_mb, REDDIT.max_charge_usd) == (10, 180, 1024, Decimal("0.05"))
    p = REDDIT.pricing
    assert p.reviewed and p.model == "PAY_PER_EVENT" and p.cost_responsibility == CP.COST_DEVELOPER
    assert set(p.event_price_ceilings_usd) == {"apify-actor-start", "result-scraped", "apify-default-dataset-item"}


@pytest.mark.unit
def test_only_reviewed_actors_can_run_live_and_an_overridden_actor_is_unreviewed(monkeypatch):
    assert {k for k, s in REG.items() if s.pricing.reviewed} == {"reddit"}
    for k, s in REG.items():
        if k != "reddit":
            assert s.pricing.cost_responsibility is None, k               # cost responsibility not established
    monkeypatch.setenv("APEX_APIFY_ACTOR_REDDIT", "someone/other-reddit")
    assert not load_registry()[0]["reddit"].pricing.reviewed


# =========================================================================== pricing and cost responsibility (unit)
@pytest.mark.unit
def test_cost_responsibility_is_read_from_apify_pricing():
    assert CP.pricing_from_actor({"pricingInfos": [ppe({"result": 0.001})]}).cost_responsibility == CP.COST_DEVELOPER
    assert CP.pricing_from_actor({"pricingInfos": [ppe({"result": 0.001}, False)]}).cost_responsibility == CP.COST_DEVELOPER
    assert CP.pricing_from_actor({"pricingInfos": [ppe({"result": 0.001}, True)]}).cost_responsibility == CP.COST_USER
    assert CP.pricing_from_actor({"pricingInfos": [{"pricingModel": "FREE"}]}).cost_responsibility == CP.COST_USER
    ppr = CP.pricing_from_actor({"pricingInfos": [{"pricingModel": "PRICE_PER_DATASET_ITEM", "pricePerUnitUsd": 0.002}]})
    assert (ppr.cost_responsibility, ppr.price_per_result_usd) == (CP.COST_DEVELOPER, Decimal("0.002"))
    # the highest tier price is the one compared (conservative)
    assert REVIEWED.event_prices_usd["result-scraped"] == Decimal("0.0012")
    for meta, code in (({}, "pricing_unavailable"), ({"pricingInfos": [{"pricingModel": "FLAT_PRICE_PER_MONTH"}]},
                                                     "rental_refused"),
                       ({"pricingInfos": [{"pricingModel": "SOMETHING_NEW"}]}, "pricing_unknown_model"),
                       ({"pricingInfos": [{"pricingModel": "PAY_PER_EVENT"}]}, "pricing_events_missing"),
                       ({"pricingInfos": [ppe({"result": 0.001}, "yes")]}, "pricing_cost_responsibility_unreadable")):
        with pytest.raises(CP.PolicyRefusal) as e:
            CP.pricing_from_actor(meta)
        assert e.value.code == code


@pytest.mark.unit
def test_pricing_must_still_match_the_reviewed_declaration():
    CP.check_pricing(REDDIT.pricing, REVIEWED)
    cases = [
        (CP.pricing_from_actor({"pricingInfos": [{"pricingModel": "PRICE_PER_DATASET_ITEM", "pricePerUnitUsd": 0.001}]}),
         "pricing_model_changed"),
        (CP.pricing_from_actor({"pricingInfos": [ppe({"result-scraped": 0.001}, True)]}), "cost_responsibility_changed"),
        (CP.pricing_from_actor({"pricingInfos": [ppe({"result-scraped": 0.01})]}), "pricing_event_above_reviewed_ceiling"),
        (CP.pricing_from_actor({"pricingInfos": [ppe({"new-premium-event": 0.0001})]}), "pricing_event_not_reviewed"),
    ]
    for actual, code in cases:
        with pytest.raises(CP.PolicyRefusal) as e:
            CP.check_pricing(REDDIT.pricing, actual)
        assert e.value.code == code
    with pytest.raises(CP.PolicyRefusal) as e:
        CP.check_pricing(REG["amazon_reviews"].pricing, REVIEWED)
    assert e.value.code == "pricing_not_reviewed"


# =========================================================================== approvals (unit)
@pytest.mark.unit
def test_approvals_are_complete_exact_and_bounded():
    a = CP.parse_approval(approval(), today=date(2026, 12, 7))
    assert (a.max_records, a.max_spend_usd, a.scope) == (10, Decimal("0.05"), (BRAND_QUERY,))
    bad = [({"ref": ""}, "approval_incomplete"), ({"scope": []}, "approval_incomplete"),
           ({"scope": "one string"}, "approval_invalid"), ({"scope": ["brand*"]}, "approval_invalid"),
           ({"approved_on": "2026-12-08"}, "approval_invalid"), ({"approved_on": "yesterday"}, "approval_invalid"),
           ({"max_records": 0}, "approval_invalid"), ({"max_spend_usd": "-1"}, "approval_invalid"),
           ({"max_spend_usd": "15.01"}, "approval_above_ceiling"), ({"cost_responsibility": "someone"}, "approval_invalid")]
    for change, code in bad:
        with pytest.raises(CP.PolicyRefusal) as e:
            CP.parse_approval(approval(**change), today=date(2026, 12, 7))
        assert e.value.code == code, change
    with pytest.raises(CP.PolicyRefusal) as e:
        CP.parse_approvals([approval(), approval()])
    assert e.value.code == "approval_duplicate_ref"


@pytest.mark.unit
def test_a_run_is_authorised_only_within_its_approval():
    auth = authorise()
    assert (auth.approval_ref, auth.max_items, auth.max_charge_usd, auth.cost_responsibility) == \
        ("TEST-APPROVAL-1", 10, Decimal("0.05"), CP.COST_DEVELOPER)          # never above the approval
    assert authorise(requested_items=3, requested_charge_usd=Decimal("0.01")).max_items == 3
    refusals = [
        (dict(approvals=[]), "no_collection_approval"),
        (dict(scope='"Brightleaf Oat Co" Oat Milk'), "no_collection_approval"),          # exact scope only
        (dict(scope=None), "no_collection_approval"),
        (dict(brand="Another Brand"), "no_collection_approval"),
        (dict(actor_id="someone/else"), "no_collection_approval"),
        (dict(source_kind="instagram_ads", platform="instagram"), "source_outside_policy"),
        (dict(source_kind="google_maps_reviews", platform="google_maps"), "source_outside_policy"),
        (dict(actual=None), "pricing_unverified"),
        (dict(spent_total_usd=Decimal("14.99")), "hard_spend_ceiling"),
        (dict(approvals=CP.parse_approvals([approval(max_records=26)])), "scale_requires_terms_verification"),
        (dict(approvals=CP.parse_approvals([approval(max_spend_usd="0.26")])), "scale_requires_terms_verification"),
    ]
    for change, code in refusals:
        with pytest.raises(CP.PolicyRefusal) as e:
            authorise(**change)
        assert e.value.code == code, change


@pytest.mark.unit
def test_user_paid_platform_usage_needs_its_own_explicit_approval():
    user_paid = CP.DeclaredPricing.parse({"model": "PAY_PER_EVENT", "cost_responsibility": CP.COST_USER,
                                          "verified_on": "2026-12-07",
                                          "event_price_ceilings_usd": {"result": 0.002}})
    actual = CP.pricing_from_actor({"pricingInfos": [ppe({"result": 0.001}, True)]})
    with pytest.raises(CP.PolicyRefusal) as e:                               # approved as developer-paid: refused
        authorise(declared=user_paid, actual=actual)
    assert e.value.code == "approval_cost_responsibility_mismatch"
    auth = authorise(declared=user_paid, actual=actual,
                     approvals=CP.parse_approvals([approval(cost_responsibility=CP.COST_USER)]))
    assert auth.cost_responsibility == CP.COST_USER


@pytest.mark.unit
def test_reddit_stays_at_pilot_scale_until_its_terms_are_verified(monkeypatch):
    assert not CP.terms_verified(CP.SOURCE_BY_KEY["reddit"])
    big = CP.parse_approvals([approval(max_records=100, max_spend_usd="1.00")])
    with pytest.raises(CP.PolicyRefusal):
        authorise(approvals=big)
    verified = CP.Source(**{**CP.SOURCE_BY_KEY["reddit"].__dict__, "terms_verified": "reviewed record 2027-01-01"})
    monkeypatch.setitem(CP.SOURCE_BY_KEY, "reddit", verified)
    assert authorise(approvals=big, requested_items=100).max_items == 100


@pytest.mark.unit
def test_billing_reported_after_a_run_must_match_the_approval():
    assert CP.check_run_billing("DEVELOPER", CP.COST_DEVELOPER) is None
    assert CP.check_run_billing(None, CP.COST_DEVELOPER) is None
    assert "approved as developer_pays_platform" in CP.check_run_billing("USER", CP.COST_DEVELOPER)
    assert CP.check_run_billing("USER", CP.COST_USER) is None


# =========================================================================== spend ceiling (unit)
@pytest.mark.unit
def test_the_hard_ceiling_bounds_every_spend_setting(monkeypatch):
    from consumer_intel.apify import ledger
    from core.config import settings

    assert CP.HARD_SPEND_CEILING_USD == Decimal("15.00")
    assert HARD.max_spend_per_company_usd <= CP.HARD_SPEND_CEILING_USD
    assert HARD.max_spend_per_collection_usd <= CP.HARD_SPEND_CEILING_USD
    monkeypatch.setattr(settings, "APIFY_BUDGET_APPROVED_AT", "2026-12-05")
    monkeypatch.setattr(settings, "APIFY_TOTAL_BUDGET_USD", 100.0)
    assert ledger.total_budget() == 15.0                                     # configuration cannot raise it
    assert CP.PRIOR_UNRECORDED_SPEND_USD == Decimal("0.00799")


@pytest.mark.unit
def test_the_policy_document_matches_the_code():
    text = DOC.read_text()
    assert CP.POLICY_VERSION in text and f"USD {CP.HARD_SPEND_CEILING_USD}" in text
    assert str(CP.PILOT_MAX_RECORDS_PER_RUN) in text and f"USD {CP.PILOT_MAX_SPEND_PER_RUN_USD}" in text
    for s in CP.SOURCES:
        assert s.label in text, s.key
    for c in CP.COST_RESPONSIBILITIES:
        assert c in text


# =========================================================================== execution (Postgres)
def live_scripts(**reddit_changes):
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    for k, v in reddit_changes.items():
        setattr(sc[REDDIT.actor_id], k, v)
    return sc


def live_run(tenant, approvals, scripts=None, confirm="2.00"):
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, confirm,
                        approvals=approvals)
    t = FakeApifyTransport(scripts or live_scripts(), token=TOKEN)
    out = OR.execute(s, run.public_id, lambda r: ApifyApi(TOKEN, transport=t, sleep=lambda x: None), poll_s=0)
    return s, out, t


def started(t) -> list[str]:
    return [u.rsplit("/v2/acts/", 1)[1].rsplit("/runs", 1)[0] for meth, u, _p in t.log if meth == "POST"
            and u.endswith("/runs")]


@pytest.fixture
def live_env(monkeypatch):
    monkeypatch.delenv("APIFY_AUTH_MODE", raising=False)      # token mode, whatever the host uses
    monkeypatch.setenv("APIFY_API_TOKEN", TOKEN)


def test_live_collection_needs_approvals_and_records_them(tenant, live_env):
    s = _session()
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00")
    assert e.value.code == "APPROVAL_REQUIRED"
    s.rollback()
    for bad, code in (([approval(brand="Another Brand")], "APPROVAL_BRAND_MISMATCH"),
                      ([approval(scope=["x*"])], "APPROVAL_INVALID")):
        with pytest.raises(OR.StartError) as e:
            OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                          approvals=bad)
        assert e.value.code == code
        s.rollback()
    assert s.query(m.CIDiscoveryRun).count() == 0


def test_only_the_approved_reviewed_actor_runs_within_its_approval(tenant, live_env):
    s, run, t = live_run(tenant, [approval()])
    assert started(t) == [REDDIT.actor_id.replace("/", "~")]                 # nothing else was started
    # unreviewed Actors were refused before any request (not even a pricing read)
    acts_read = {u.rsplit("/v2/acts/", 1)[1] for meth, u, _p in t.log if meth == "GET" and "/v2/acts/" in u}
    assert acts_read == {REDDIT.actor_id.replace("/", "~")}
    post = next(p for meth, u, p in t.log if meth == "POST" and u.endswith("/runs"))
    assert post["maxItems"] == 10 and Decimal(post["maxTotalChargeUsd"]) <= Decimal("0.05")
    jobs = s.query(m.CICollectionJob).filter_by(run_id=run.id).all()
    approved = [j for j in jobs if j.actor_run_id]
    assert len(approved) == 1 and approved[0].query == BRAND_QUERY and approved[0].records_retrieved > 0
    blocked = [j for j in jobs if (j.failure_reason or "").startswith("blocked by the collection policy")]
    assert blocked and all(j.status == "blocked_policy" and not j.actor_run_id for j in blocked)
    assert all(RP._job_view(j)["coverage"] == "blocked_by_policy" for j in blocked)   # never a technical failure
    assert any("pricing_not_reviewed" in j.failure_reason for j in blocked)
    assert any("no_collection_approval" in j.failure_reason for j in blocked)     # the product query is not approved
    pol = run.summary["policy"]
    assert pol["version"] == CP.POLICY_VERSION and pol["blocked_by_policy"] == len(blocked)
    assert [a["approval_ref"] for a in pol["authorisations"]] == ["TEST-APPROVAL-1"]
    assert run.inputs["approvals"][0]["ref"] == "TEST-APPROVAL-1"
    metas = s.query(m.CIReviewMeta).filter_by(run_id=run.id).all()
    assert metas and {x.platform for x in metas} == {"reddit"} and {x.collection_method for x in metas} == {"apify_live"}


def test_an_approval_is_used_for_one_collection_only(tenant, live_env):
    live_run(tenant, [approval()])
    s = _session()
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                      approvals=[approval()])
    assert e.value.code == "APPROVAL_ALREADY_USED"


@pytest.mark.parametrize("pricing,code", [
    (ppe({"apify-actor-start": 0.001, "result-scraped": 0.05}), "pricing_event_above_reviewed_ceiling"),
    (ppe({"apify-actor-start": 0.001, "result-scraped": 0.001}, True), "cost_responsibility_changed"),
    ({"pricingModel": "FLAT_PRICE_PER_MONTH"}, "rental_refused"),
    (None, "pricing_unavailable"),
])
def test_a_pricing_change_refuses_the_run_before_it_starts(tenant, live_env, pricing, code):
    s, run, t = live_run(tenant, [approval()], live_scripts(pricing_info=pricing))
    assert started(t) == []
    rd = jobs_all(s, run, "reddit")[0]
    assert rd.status == "blocked_policy" and code in rd.failure_reason and Decimal(run.spend_usd) == 0


def test_billing_that_differs_from_the_approval_stops_the_collection(tenant, live_env):
    s, run, t = live_run(tenant, [approval()], live_scripts(billing_model="USER"))
    assert run.status == "failed" and "billed differently" in run.error
    assert "billed platform usage to USER" in jobs_all(s, run, "reddit")[0].failure_reason


def test_the_hard_ceiling_counts_spend_from_every_live_path(tenant, live_env):
    from consumer_intel.apify.ledger import all_live_spend

    s = _session()
    assert Decimal(str(all_live_spend(s))) == CP.PRIOR_UNRECORDED_SPEND_USD
    other = make_tenant(s, "cd-other")                         # another workspace and company: the ceiling is global
    s.commit()
    earlier = OR.create_run(s, other.user.id, other.ws, other.decision, dict(INPUTS), "live", None, "2.00",
                            approvals=[approval(ref="EARLIER-APPROVAL")])
    earlier.spend_usd, earlier.status = Decimal("14.98"), "succeeded"
    s.commit()
    assert Decimal(str(all_live_spend(s))) == Decimal("14.98") + CP.PRIOR_UNRECORDED_SPEND_USD
    s2, run, t = live_run(tenant, [approval()])
    assert started(t) == []
    assert "hard_spend_ceiling" in jobs_all(s2, run, "reddit")[0].failure_reason


def test_mock_collection_needs_no_approval_and_reads_no_pricing(tenant):
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "mock")
    t = FakeApifyTransport(live_scripts(), token=TOKEN)
    out = OR.execute(s, run.public_id, lambda r: ApifyApi(TOKEN, transport=t, sleep=lambda x: None), poll_s=0)
    assert out.status == "succeeded" and "approvals" not in out.inputs
    assert not any(meth == "GET" and "/v2/acts/" in u for meth, u, _p in t.log)
    # the policy still decides what is planned in mock mode
    assert jobs_all(s, out, "instagram_ads")[0].failure_reason == CP.SOURCE_LIMITATIONS["instagram_ads"]
