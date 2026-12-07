"""Hardening of live consumer collection: single-use approvals under concurrency, a single execution per run,
spend reservation under the budget lock, the internal pilot cap at create time, and distinct coverage outcomes.

No test here contacts Apify: every Actor is the in-process FakeApifyTransport.
"""
from __future__ import annotations

import threading
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import db.models as m
from consumer_intel import collection_policy as CP
from consumer_intel.discovery import coverage as CV
from consumer_intel.discovery import discover as DS
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery import report as RP
from consumer_intel.discovery.apify_api import ApifyApi
from consumer_intel.discovery.config import Limits
from consumer_intel.discovery.mock_apify import FakeApifyTransport
from tests.test_collection_policy import (REG, UNSUPPORTED, approval, live_env, live_run,  # noqa: F401
                                          live_scripts, started)
from tests.test_consumer_discovery import INPUTS, TOKEN, _close_sessions, _session, jobs_all, tenant  # noqa: F401
from tests.test_diligence_workflow import make_tenant


# =========================================================================== outcomes (unit)
@pytest.mark.unit
def test_every_job_status_has_exactly_one_coverage_outcome():
    assert set(CV.JOB_STATUSES) == set(m.CI_JOB_STATUS)            # the database and the vocabulary agree
    assert set(CV.COVERAGE_OF_STATUS.values()) <= set(CV.COVERAGE_OUTCOMES) == set(CV.COVERAGE_LABELS)
    assert CV.coverage("blocked_policy") == CV.coverage("blocked_budget") == "blocked_by_policy"
    assert CV.coverage("failed") == "collection_failed"
    # a policy decision is never a technical failure, and a missing or inaccessible source is neither
    distinct = {CV.coverage(s) for s in ("blocked_policy", "not_found", "inaccessible", "unsupported", "failed",
                                         "succeeded")}
    assert len(distinct) == 6
    assert CV.coverage("unavailable") == "unclassified"            # legacy rows are not guessed at
    assert CV.counts(["succeeded", "partial", "blocked_policy", "failed"]) == {
        **{o: 0 for o in CV.COVERAGE_OUTCOMES}, "collected": 2, "blocked_by_policy": 1, "collection_failed": 1}


@pytest.mark.unit
def test_the_planner_records_why_a_source_is_not_collected(monkeypatch):
    d = DS.Discovered(brand="Moon Brew", aliases=["Moon Brew"], official_site=None, official_site_basis="none")
    d.competitors = [{"name": "Rival Co", "status": "confirmed"}]
    d.review_sites = [{"site": "google_maps", "url": "https://maps.google.com/?cid=1"}]
    jobs = DS.plan(d, {"category": "restaurant"}, REG, UNSUPPORTED, Limits())
    by = {(j.source_kind, j.competitor): j for j in jobs}
    assert by[("instagram_ads", None)].blocked_status == "inaccessible"         # a source limitation
    assert by[("instagram_comments", None)].blocked_status == "not_found"       # no public profile discovered
    assert by[("amazon_reviews", "Rival Co")].blocked_status == "not_found"     # no listing discovered
    assert by[("google_maps_reviews", None)].blocked_status == "blocked_policy"  # outside the policy
    assert by[("brand_website_reviews", None)].blocked_status == "unsupported"  # Apex has no collector
    assert by[("reddit", None)].blocked_status is None                          # will run


# =========================================================================== approvals under concurrency (Postgres)
def test_two_simultaneous_requests_cannot_reserve_the_same_approval(tenant, live_env, monkeypatch):
    """Both requests pass the courtesy pre-check together (the barrier guarantees it); the unique reservation
    lets exactly one of them create a collection with the approval."""
    s0 = _session()
    other = make_tenant(s0, "cd-race")                # a different company, so only the approval is shared
    s0.commit()
    barrier = threading.Barrier(2, timeout=30)
    real = OR.approvals_already_used

    def precheck_then_wait(db, refs):
        out = real(db, refs)
        barrier.wait()
        return out

    monkeypatch.setattr(OR, "approvals_already_used", precheck_then_wait)
    results: dict[str, object] = {}

    def request(name, t):
        s = _session()
        try:
            results[name] = OR.create_run(s, t.user.id, t.ws, t.decision, dict(INPUTS), "live", None, "2.00",
                                          approvals=[approval(ref="RACE-APPROVAL-1")]).public_id
        except OR.StartError as e:
            s.rollback()
            results[name] = e.code
        except Exception as e:  # pragma: no cover - reported by the assertion below
            s.rollback()
            results[name] = repr(e)

    threads = [threading.Thread(target=request, args=(n, t)) for n, t in (("a", tenant), ("b", other))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(60)
    assert sorted(results) == ["a", "b"], results
    codes = sorted(v for v in results.values() if v == "APPROVAL_ALREADY_USED")
    winners = [v for v in results.values() if v != "APPROVAL_ALREADY_USED"]
    assert codes == ["APPROVAL_ALREADY_USED"] and len(winners) == 1, results
    s = _session()
    res = s.query(m.CIApprovalReservation).filter_by(approval_ref="RACE-APPROVAL-1").all()
    assert len(res) == 1
    assert s.query(m.CIDiscoveryRun).filter_by(mode="live").count() == 1       # the loser left no collection behind
    assert s.query(m.CIDiscoveryRun).filter_by(id=res[0].run_id).one().public_id == winners[0]


def test_a_collection_is_executed_by_one_caller_only(tenant, live_env):
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                        approvals=[approval()])
    barrier = threading.Barrier(2, timeout=30)
    claimed: list[bool] = []

    def worker():
        db = _session()
        barrier.wait()
        claimed.append(OR.claim(db, run.public_id))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(60)
    assert sorted(claimed) == [False, True]
    # a run that was already claimed is not executed again: nothing is started
    tr = FakeApifyTransport(live_scripts(), token=TOKEN)
    out = OR.execute(_session(), run.public_id, lambda r: ApifyApi(TOKEN, transport=tr, sleep=lambda x: None),
                     poll_s=0)
    assert out.status == "discovering" and tr.log == []


def test_a_reservation_cannot_be_changed_or_removed(tenant, live_env):
    live_run(tenant, [approval()])
    s = _session()
    for stmt in ("UPDATE ci_approval_reservations SET approval_ref = 'X'", "DELETE FROM ci_approval_reservations"):
        with pytest.raises(DBAPIError):
            s.execute(text(stmt))
            s.flush()
        s.rollback()
    assert s.query(m.CIApprovalReservation).count() == 1


# =========================================================================== pilot cap and spend (Postgres)
@pytest.mark.parametrize("change", [{"max_records": CP.PILOT_MAX_RECORDS_PER_RUN + 1},
                                    {"max_spend_usd": str(CP.PILOT_MAX_SPEND_PER_RUN_USD + Decimal("0.01"))}])
def test_the_internal_pilot_cap_refuses_the_collection_before_it_is_created(tenant, live_env, change):
    s = _session()
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                      approvals=[approval(**change)])
    assert e.value.code == "APPROVAL_INVALID" and "scale_requires_terms_verification" in str(e.value)
    s.rollback()
    assert s.query(m.CIDiscoveryRun).count() == 0 and s.query(m.CIApprovalReservation).count() == 0


def test_the_company_cap_is_checked_under_the_lock_before_an_actor_starts(tenant, live_env):
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                        approvals=[approval()])
    # another live collection for the same company spends almost all of the company's cap meanwhile
    other = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                          approvals=[approval(ref="TEST-APPROVAL-2")])
    lim = Limits()
    other.spend_usd, other.status = lim.max_spend_per_company_usd - Decimal("0.001"), "succeeded"
    s.commit()
    t = FakeApifyTransport(live_scripts(), token=TOKEN)
    out = OR.execute(s, run.public_id, lambda r: ApifyApi(TOKEN, transport=t, sleep=lambda x: None), poll_s=0)
    assert started(t) == []
    rd = jobs_all(s, out, "reddit")[0]
    assert rd.status == "blocked_budget" and "company_spend_cap" in rd.failure_reason
    assert CV.coverage(rd.status) == "blocked_by_policy" and Decimal(out.spend_usd) == 0


def test_a_refused_start_releases_the_reservation_and_is_a_technical_failure(tenant, live_env):
    s, run, t = live_run(tenant, [approval()], live_scripts(start_http_error=404))
    rd = jobs_all(s, run, "reddit")[0]
    assert rd.status == "failed" and "could not start the Actor" in rd.failure_reason
    assert rd.usage_usd is None and Decimal(run.spend_usd) == 0
    assert RP._job_view(rd)["coverage"] == "collection_failed"
    assert run.summary["coverage"]["collection_failed"] >= 1


# =========================================================================== reports (Postgres)
def test_reports_separate_policy_blocks_from_missing_sources_and_failures(tenant, live_env):
    s, run, t = live_run(tenant, [approval()])
    cov = run.summary["coverage"]
    assert cov["collected"] == 1 and cov["blocked_by_policy"] >= 1 and cov["inaccessible"] == 1
    assert cov["collection_failed"] == 0
    co = s.query(m.CICompany).filter_by(id=run.company_id).one()
    rep = RP.build(s, co, run)
    sec = rep["sections"]
    c4 = sec["4_collection_coverage"]
    assert c4["by_outcome"]["blocked_by_policy"] == cov["blocked_by_policy"]
    assert c4["by_outcome"]["collection_failed"] == 0 and "blocked_by_policy" in c4["outcome_labels"]
    nc = sec["5b_sources_not_collected"]
    assert all(j["coverage"] == "blocked_by_policy" for j in nc["blocked_by_policy"])
    assert {j["source"] for j in nc["inaccessible"]} == {"instagram_ads"}
    assert "collection_failed" not in nc and sec["5_collection_failures"] == []      # failures are their own section
    md = RP.to_markdown(rep)
    assert "Outcome" in md and "blocked by policy" in md.lower()
