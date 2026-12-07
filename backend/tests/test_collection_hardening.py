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
from tests.test_diligence_workflow import api, make_tenant  # noqa: F401 (fixture)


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


# =========================================================================== legacy rows (Postgres)
def _legacy(s, run, source_kind):
    """Rewrite one job the way rows recorded before 2026-12-07 look: status 'unavailable'."""
    j = jobs_all(s, run, source_kind)[0]
    j.status = "unavailable"
    s.commit()
    return j


def test_legacy_unavailable_rows_stay_unclassified_in_the_report(tenant):
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "mock")
    tr = FakeApifyTransport(live_scripts(), token=TOKEN)
    run = OR.execute(s, run.public_id, lambda r: ApifyApi(TOKEN, transport=tr, sleep=lambda x: None), poll_s=0)
    baseline = RP.build(s, s.get(m.CICompany, run.company_id), run)["sections"]
    # a source that WAS collected, and one that was NOT FOUND, are both rewritten as legacy rows
    collected = _legacy(s, run, "youtube_comments")
    assert collected.records_retrieved > 0
    _legacy(s, run, "instagram_ads")
    sec = RP.build(s, s.get(m.CICompany, run.company_id), run)["sections"]
    out, before = sec["4_collection_coverage"]["by_outcome"], baseline["4_collection_coverage"]["by_outcome"]
    assert out["unclassified"] == 2
    assert out["collected"] == before["collected"] - 1                       # records alone never make "collected"
    assert out["inaccessible"] == before["inaccessible"] - 1
    for o in ("not_found", "blocked_by_policy", "not_supported", "collection_failed", "not_run"):
        assert out[o] == before[o], o
    unclassified = {j["source"] for j in sec["5b_sources_not_collected"]["unclassified"]}
    assert unclassified == {"youtube_comments", "instagram_ads"}
    assert all(j["coverage"] == "unclassified" for j in sec["5b_sources_not_collected"]["unclassified"])
    for bucket in ("not_found", "inaccessible", "blocked_by_policy", "not_supported"):
        assert not unclassified & {j["source"] for j in sec["5b_sources_not_collected"][bucket]}, bucket
    assert "youtube_comments" not in {j["source"] for j in sec["3_sources_accessed"]}
    assert all(j["source"] not in unclassified for j in sec["5_collection_failures"])
    md = RP.to_markdown(RP.build(s, s.get(m.CICompany, run.company_id), run))
    assert "unclassified" in md.lower()


def test_legacy_unavailable_rows_stay_unclassified_in_the_api(client, api, monkeypatch):
    monkeypatch.delenv("APIFY_API_TOKEN", raising=False)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    h, did = api("cd-legacy")
    run = client.post(f"/api/v2/decisions/{did}/consumer-discovery/runs", headers=h,
                      json={**INPUTS, "mode": "mock"}).json()
    before = run["coverage"]
    s = _session()
    r = s.query(m.CIDiscoveryRun).filter_by(public_id=run["id"]).one()
    _legacy(s, r, "youtube_comments")
    _legacy(s, r, "instagram_ads")
    got = client.get(f"/api/v2/consumer-discovery/runs/{run['id']}", headers=h).json()
    cov = got["coverage"]
    assert cov["unclassified"] == 2 and cov["collected"] == before["collected"] - 1
    assert cov["inaccessible"] == before["inaccessible"] - 1 and cov["not_found"] == before["not_found"]
    assert cov["collection_failed"] == before["collection_failed"] == 0
    legacy = [j for j in got["jobs"] if j["status"] == "unavailable"]
    assert {j["source"] for j in legacy} == {"youtube_comments", "instagram_ads"}
    assert {j["coverage"] for j in legacy} == {"unclassified"}
    rep = client.get(f"/api/v2/decisions/{did}/consumer-discovery/report", headers=h).json()["sections"]
    assert rep["4_collection_coverage"]["by_outcome"]["unclassified"] == 2
    assert {j["source"] for j in rep["5b_sources_not_collected"]["unclassified"]} == {"youtube_comments",
                                                                                      "instagram_ads"}
    assert "youtube_comments" not in {j["source"] for j in rep["3_sources_accessed"]}


# =========================================================================== budget accounting (Postgres)
@pytest.mark.parametrize("failure", [503, 0])
def test_an_ambiguous_start_keeps_its_reservation_and_is_sent_once(tenant, live_env, failure):
    s, run, t = live_run(tenant, [approval()], live_scripts(start_http_failures=[failure]))
    rd = [j for j in jobs_all(s, run, "reddit") if j.attempts][0]
    assert rd.status == "failed" and "whether a run started is unknown" in rd.failure_reason
    assert Decimal(str(rd.usage_usd)) > 0 and Decimal(run.spend_usd) == Decimal(str(rd.usage_usd))
    assert Decimal(str(rd.usage_usd)) <= Decimal("0.05")                      # the approval's maximum, not more
    assert sum(1 for meth, u, _p in t.log if meth == "POST" and u.endswith("/runs")) == 1
    from consumer_intel.apify.ledger import all_live_spend
    assert Decimal(str(all_live_spend(s))) >= Decimal(str(rd.usage_usd))  # counted against the ceiling


@pytest.mark.parametrize("refusal", [404, 429])
def test_a_definite_refusal_releases_the_reservation(tenant, live_env, refusal):
    s, run, t = live_run(tenant, [approval()], live_scripts(start_http_error=refusal))
    rd = [j for j in jobs_all(s, run, "reddit") if j.attempts][0]
    assert rd.status == "failed" and rd.usage_usd is None and Decimal(run.spend_usd) == 0
    assert "unknown" not in rd.failure_reason


def test_concurrent_collections_cannot_exceed_the_global_ceiling(tenant, live_env, monkeypatch):
    """Room for exactly one 0.05 USD run is left under the ceiling. Two collections of different companies reach
    the spend check at the same moment (the barrier); the budget lock lets exactly one of them reserve."""
    from consumer_intel.apify.ledger import all_live_spend

    s = _session()
    other = make_tenant(s, "cd-ceiling")
    spender = make_tenant(s, "cd-spender")
    s.commit()
    earlier = OR.create_run(s, spender.user.id, spender.ws, spender.decision, dict(INPUTS), "live", None, "2.00",
                            approvals=[approval(ref="CEILING-EARLIER")])
    earlier.status = "succeeded"
    earlier.spend_usd = CP.HARD_SPEND_CEILING_USD - CP.PRIOR_UNRECORDED_SPEND_USD - Decimal("0.07")
    s.commit()
    runs = [OR.create_run(s, t.user.id, t.ws, t.decision, dict(INPUTS), "live", None, "2.00",
                          approvals=[approval(ref=f"CEILING-{i}")]).public_id for i, t in enumerate((tenant, other))]
    barrier = threading.Barrier(2, timeout=30)
    real_pricing = OR.Executor._current_pricing

    def pricing_then_wait(self, spec):
        out = real_pricing(self, spec)
        barrier.wait()                    # both collections hold valid pricing; both now race for the budget
        return out

    monkeypatch.setattr(OR.Executor, "_current_pricing", pricing_then_wait)
    transports, errors = [], []

    def collect(pid):
        try:
            tr = FakeApifyTransport(live_scripts(), token=TOKEN)
            transports.append(tr)
            OR.execute(_session(), pid, lambda r: ApifyApi(TOKEN, transport=tr, sleep=lambda x: None), poll_s=0)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(repr(e))

    threads = [threading.Thread(target=collect, args=(p,)) for p in runs]
    for th in threads:
        th.start()
    for th in threads:
        th.join(120)
    assert not errors, errors
    assert sorted(len(started(tr)) for tr in transports) == [0, 1]
    s2 = _session()
    jobs = s2.query(m.CICollectionJob).join(m.CIDiscoveryRun).filter(
        m.CIDiscoveryRun.public_id.in_(runs), m.CICollectionJob.source_kind == "reddit",
        m.CICollectionJob.attempts > 0).all()
    blocked = [j for j in s2.query(m.CICollectionJob).join(m.CIDiscoveryRun).filter(
        m.CIDiscoveryRun.public_id.in_(runs), m.CICollectionJob.failure_reason.like("%hard_spend_ceiling%"))]
    assert len(jobs) == 1 and len(blocked) >= 1
    assert Decimal(str(all_live_spend(s2))) <= CP.HARD_SPEND_CEILING_USD


# =========================================================================== approval lifecycle (Postgres)
def test_approvals_are_reserved_all_or_none(tenant, live_env, monkeypatch):
    live_run(tenant, [approval(ref="LIFECYCLE-USED")])
    monkeypatch.setattr(OR, "approvals_already_used", lambda db, refs: [])     # only the database decides
    s = _session()
    second = approval(ref="LIFECYCLE-NEW", scope=['"Brightleaf Oat Co" Oat Milk'])
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                      approvals=[second, approval(ref="LIFECYCLE-USED")])
    assert e.value.code == "APPROVAL_ALREADY_USED"
    s.rollback()
    assert s.query(m.CIApprovalReservation).filter_by(approval_ref="LIFECYCLE-NEW").count() == 0  # no partial use
    assert s.query(m.CIDiscoveryRun).filter_by(mode="live").count() == 1
    with pytest.raises(OR.StartError) as e:                                    # a reference twice in one request
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                      approvals=[second, dict(second)])
    assert e.value.code == "APPROVAL_INVALID"


def test_a_cancelled_collection_still_uses_up_its_approval(tenant, live_env):
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                        approvals=[approval()])
    run.status = "cancelled"
    s.commit()
    with pytest.raises(OR.StartError) as e:
        OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                      approvals=[approval()])
    assert e.value.code == "APPROVAL_ALREADY_USED"
    tr = FakeApifyTransport(live_scripts(), token=TOKEN)
    out = OR.execute(_session(), run.public_id, lambda r: ApifyApi(TOKEN, transport=tr, sleep=lambda x: None),
                     poll_s=0)
    assert out.status == "cancelled" and tr.log == []                          # never executed


def test_the_api_accepts_no_approvals_and_a_live_rerun_needs_new_ones(client, api, monkeypatch, live_env):
    h, did = api("cd-entry")
    body = {**INPUTS, "mode": "live", "confirm_spend_usd": "2.00"}
    r = client.post(f"/api/v2/decisions/{did}/consumer-discovery/runs", headers=h,
                    json={**body, "approvals": [approval()]})
    assert r.status_code == 422                                                 # unknown field: refused
    r = client.post(f"/api/v2/decisions/{did}/consumer-discovery/runs", headers=h, json=body)
    assert r.status_code == 422 and "APPROVAL_REQUIRED" in r.text
    # a live collection created by an operator cannot be re-run through the API with its approvals
    s = _session()
    dec = s.get(m.Decision, did)
    user_id = s.query(m.WorkspaceMembership.user_id).filter_by(workspace_id=dec.workspace_id).scalar()
    run = OR.create_run(s, user_id, dec.workspace_id, did, dict(INPUTS), "live", None, "2.00",
                        approvals=[approval(ref="ENTRY-1")])
    run.status = "succeeded"
    s.commit()
    r = client.post(f"/api/v2/consumer-discovery/runs/{run.public_id}/rerun", headers=h,
                    json={"confirm_spend_usd": "2.00"})
    assert r.status_code == 422 and "APPROVAL_REQUIRED" in r.text
    assert s.query(m.CIApprovalReservation).count() == 1
