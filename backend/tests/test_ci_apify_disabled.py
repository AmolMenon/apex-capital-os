"""The older, subscription-based Apify connector cannot start a live Actor run (collection policy, 2026-12-07).

Every test here runs with the shipped value of CP.LEGACY_APIFY_LIVE_STARTS (False), with every one of the
connector's own requirements satisfied: an Apify token, an approved budget above zero, an Actor approved under
the two-person rule, and a subscription requested and approved by different people. Nothing is started on any
entry point: the scheduler (run_due, also behind scripts/ci_run_due.py), a direct run, a second run, the API,
the connector, its client and its HTTP transport. Reading existing runs and datasets keeps working.
All traffic goes to a local mock server; a socket guard fails the test on any other connection.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import timedelta

import pytest

import db.models as m
from agent_runtime.common import utcnow
from consumer_intel import collection_policy as CP
from consumer_intel.apify.client import ApifyClient
from consumer_intel.apify.connector import ApifyActorConnector
from consumer_intel.apify.credentials import ApifyToken
from consumer_intel.connectors.base import CollectContext
from consumer_intel.fetcher import PoliteFetcher, PolicyBlocked
from consumer_intel.runner import build_scope, run_due
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.test_ci_api import _company, team  # noqa: F401 (fixture)
from tests.test_ci_apify import ACTOR, TOKEN, ApifyMock, apify_env, apify_sub, approved_actor, items, run, runs  # noqa: F401
from tests.support.ci_mock import make_subscription

CODE = CP.LEGACY_APIFY_DISABLED_CODE


@pytest.fixture
def off(apify_env, monkeypatch):
    """The older tests' environment (token, USD 15 approved budget) with starts at their shipped value."""
    monkeypatch.setattr(CP, "LEGACY_APIFY_LIVE_STARTS", SHIPPED)
    return apify_env


def _shipped_value() -> bool:
    src = pathlib.Path(CP.__file__).read_text()
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "LEGACY_APIFY_LIVE_STARTS" for t in node.targets):
            assert isinstance(node.value, ast.Constant), "must be a literal, never read from configuration"
            return node.value.value
    raise AssertionError("LEGACY_APIFY_LIVE_STARTS is not defined")


SHIPPED = _shipped_value()


def test_starts_are_disabled_in_code_not_by_configuration():
    assert SHIPPED is False
    assert not any("LEGACY_APIFY" in k for k in type(settings).model_fields)        # no setting can turn it on
    st = CP.legacy_apify_live_status()
    assert st == {"live_starts": "disabled", "code": CODE, "reason": CP.LEGACY_APIFY_DISABLED_REASON,
                  "decided_on": "2026-12-07", "permitted_live_route": "consumer_discovery"}
    assert "per-collection approvals" in st["reason"] and "consumer discovery" in st["reason"]


# Requests that could start, restart or build a run: refused, including variants a careless caller could build.
MUST_REFUSE = [
    ("POST", "/v2/acts/u~a/runs"), ("POST", "/v2/acts/u~a/runs/"), ("POST", "/v2/actor-tasks/u~t/runs"),
    ("POST", "/v2/acts/u~a/run-sync"), ("GET", "/v2/acts/u~a/run-sync"),
    ("POST", "/v2/acts/u~a/run-sync-get-dataset-items"), ("GET", "/v2/acts/u~a/run-sync-get-dataset-items"),
    ("GET", "/v2/actor-tasks/u~t/run-sync-get-dataset-items"),
    ("POST", "/v2/actor-runs/r1/resurrect"), ("POST", "/v2/actor-runs/r1/metamorph"),
    ("POST", "/v2/actor-runs/r1/reboot"), ("POST", "/v2/acts/u~a/runs/last/resurrect"),
    ("POST", "/v2/actor-tasks/u~t/runs/last/resurrect"), ("POST", "/v2/acts/u~a/runs/r1/metamorph"),
    ("POST", "/v2/acts/u~a/builds"), ("POST", "/v2/actor-builds/b1/abort-and-rebuild"),
    ("POST", "/v2//acts/u~a/runs"), ("POST", "/V2/acts/u~a/runs"), ("POST", "/v2/ACTS/u~a/RUNS"),
    ("post", "/v2/acts/u~a/runs"), ("PUT", "/v2/acts/u~a/runs"), ("PATCH", "/v2/actor-tasks/u~t"),
    ("POST", "/v2/acts/u%7Ea/runs"), ("POST", "/v2/acts/u~a/runs;x"), ("POST", "/v2/acts/u~a/runs%2F"),
    ("POST", "/v2/acts/u~a/runs%252F"),
]
# Reads, dataset retrieval, polling and aborting an existing run: never refused.
MUST_ALLOW = [
    ("GET", "/v2/acts/u~a"), ("GET", "/v2/acts/u~a/runs"), ("GET", "/v2/actor-runs/r1"),
    ("GET", "/v2/datasets/ds1/items"), ("GET", "/v2/acts/u~a/runs/last"),
    ("GET", "/v2/acts/u~a/runs/last/dataset/items"), ("HEAD", "/v2/actor-runs/r1"),
    ("POST", "/v2/actor-runs/r1/abort"), ("POST", "/v2/acts/u~a/runs/r1/abort"),
    ("POST", "/v2/acts/u~a/runs/last/abort"), ("GET", "/v2/users/me/limits"), ("GET", "/v2/users/me"),
    ("GET", "/v2/key-value-stores/k/records/OUTPUT"), ("POST", "/youtube/v3/commentThreads"),
]


@pytest.mark.unit
@pytest.mark.parametrize("host", ["https://api.apify.com", "http://127.0.0.1:8765"])
def test_the_transport_rule_refuses_every_start_and_allows_reads_and_abort(host):
    refused = [(m, p) for m, p in MUST_REFUSE if not CP.is_apify_run_start(m, host + p)]
    allowed = [(m, p) for m, p in MUST_ALLOW if CP.is_apify_run_start(m, host + p)]
    assert refused == [] and allowed == []


def _assert_nothing_started(srv, s):
    assert not [r for r in srv.log if r["method"] == "POST"]                         # no start, nothing else
    assert not [r for r in srv.log if "run-sync" in r["path"]]
    assert runs(s) == []                                                             # no spend reserved


def test_a_fully_approved_and_budgeted_subscription_starts_nothing(off):
    s, srv, ws, c = off
    ApifyMock(srv)
    assert settings.APIFY_TOTAL_BUDGET_USD == 15.0 and settings.APIFY_BUDGET_APPROVED_AT
    sub = apify_sub(s, c, srv, approved_actor(s, ws), input={"maxComments": 50})
    out = run(sub)
    assert out["error"] == CODE and out["health"] == "blocked_policy" and out["status"] == "blocked"
    assert srv.log == [] and runs(s) == [] and items(s, c) == []                     # not even a pricing read
    again = run(sub)                                                                 # a re-run: the same refusal
    assert again["error"] == CODE
    _assert_nothing_started(srv, s)
    s.expire_all()
    health = s.query(m.CISourceHealth).filter_by(subscription_id=sub.id).order_by(m.CISourceHealth.id).all()
    assert [h.detail["error"] for h in health if h.detail.get("error")] == [CODE, CODE]


def test_the_scheduler_starts_nothing(off):
    s, srv, ws, c = off
    ApifyMock(srv)
    sub = apify_sub(s, c, srv, approved_actor(s, ws))
    sub.status, sub.next_run_at = "active", utcnow() - timedelta(minutes=1)
    s.commit()
    results = run_due(TestingSessionLocal, sleep=lambda x: None)                    # also scripts/ci_run_due.py
    assert [r["error"] for r in results] == [CODE]
    _assert_nothing_started(srv, s)


def test_the_connector_client_and_transport_refuse_a_start_when_called_directly(off):
    s, srv, ws, c = off
    ApifyMock(srv)
    sub = apify_sub(s, c, srv, approved_actor(s, ws))
    scope, config = build_scope(s, sub)
    from consumer_intel.apify.ledger import ApifyLedger
    config["_apify"]["ledger"] = ApifyLedger(TestingSessionLocal, workspace_id=ws, subscription_id=sub.id,
                                             actor=config["_apify"]["actor"])
    fetcher = PoliteFetcher(TestingSessionLocal, scope, sleep=lambda x: None)
    ctx = CollectContext(fetcher, config, ApifyToken(TOKEN), max_items=10)
    with pytest.raises(PolicyBlocked) as e:
        list(ApifyActorConnector().collect(ctx))
    assert e.value.code == CODE
    client = ApifyClient(fetcher, ApifyToken(TOKEN), base=srv.base)
    with pytest.raises(PolicyBlocked) as e:
        client.start_run(ACTOR, "1.2.3", {}, timeout_s=60, memory_mb=256, max_items=1, max_charge_usd=0.01)
    assert e.value.code == CODE
    starts = [("POST", f"/v2/acts/{ACTOR}/runs"), ("POST", "/v2/actor-tasks/someone~task/runs"),
              ("GET", f"/v2/acts/{ACTOR}/run-sync-get-dataset-items"), ("POST", f"/v2/acts/{ACTOR}/run-sync"),
              ("POST", "/v2/actor-runs/run1/resurrect"), ("POST", "/v2/actor-runs/run1/metamorph"),
              ("POST", "/v2/actor-runs/run1/reboot")]
    for method, path in starts:
        with pytest.raises(PolicyBlocked) as e:
            if method == "GET":
                fetcher.get(srv.base + path, bearer=TOKEN)
            else:
                fetcher.post_json(srv.base + path, {}, bearer=TOKEN)
        assert e.value.code == CODE, path
    _assert_nothing_started(srv, s)
    # read-only requests and aborting a run are unaffected
    assert client.get_run("run1").run_id == "run1"
    assert len(client.dataset_page("ds1", 0)) > 0
    assert client.abort_run("run1").status == "ABORTED"


def test_reading_an_existing_dataset_still_works(off):
    s, srv, ws, c = off
    ApifyMock(srv)
    out = run(apify_sub(s, c, srv, approved_actor(s, ws), dataset_id="ds1"))
    assert out["error"] is None and len(items(s, c)) == 3
    assert not [r for r in srv.log if r["method"] == "POST"]


def test_a_run_started_before_the_change_is_still_read_and_never_restarted(apify_env, monkeypatch):
    s, srv, ws, c = apify_env                                    # historical behaviour: starts were possible
    mock = ApifyMock(srv, dataset_fail=True)
    sub = apify_sub(s, c, srv, approved_actor(s, ws))
    assert run(sub)["error"] == "http_error" and len(mock.posts()) == 1
    monkeypatch.setattr(CP, "LEGACY_APIFY_LIVE_STARTS", SHIPPED)  # the change
    mock.dataset_fail = False
    out = run(sub)                                               # resume: reads the existing run's dataset
    assert out["error"] is None and len(items(s, c)) == 3 and len(mock.posts()) == 1
    (r,) = runs(s)                                               # the historical record is intact
    assert r.apify_run_id == "run1" and r.ingested_at is not None
    assert run(sub)["error"] == CODE and len(mock.posts()) == 1  # the next run would be a new start: refused


def test_the_api_reports_the_reason_and_refuses_to_activate_a_start(client, team, monkeypatch):  # noqa: F811
    H, (ws, _) = team
    monkeypatch.setenv("APIFY_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "APIFY_TOTAL_BUDGET_USD", 15.0)
    monkeypatch.setattr(settings, "APIFY_BUDGET_APPROVED_AT", "2026-12-05 (synthetic test)")
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION", "enabled")
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION_APPROVED_AT", "2026-12-05 (synthetic test)")
    st = client.get("/api/v2/consumer-intel/apify/status", headers=H["Viewer"]).json()
    assert st["runs_blocked"] is True and st["total_budget_usd"] == 15.0 and st["token"] == {"configured": True}
    assert st["live_collection"]["code"] == CODE and st["live_collection"]["live_starts"] == "disabled"
    cid = _company(client, H["Analyst"], ws)
    s = TestingSessionLocal()
    co = s.query(m.CICompany).filter_by(public_id=cid).one()
    start_sub = make_subscription(s, co, "apify_actor", {"actor_entry_id": "x"})
    read_sub = make_subscription(s, co, "apify_actor", {"actor_entry_id": "x", "dataset_id": "ds1"})
    start_id, read_id = start_sub.public_id, read_sub.public_id
    s.close()
    r = client.post(f"/api/v2/consumer-intel/subscriptions/{start_id}/activate", headers=H["Admin"])
    body = r.json()
    assert r.status_code == 409 and body["code"] == "APIFY_LEGACY_LIVE_COLLECTION_DISABLED"
    assert body["detail"] == CP.LEGACY_APIFY_DISABLED_REASON and body["live_collection"]["code"] == CODE
    r = client.post(f"/api/v2/consumer-intel/subscriptions/{read_id}/activate", headers=H["Admin"])
    assert r.status_code == 200 and r.json()["status"] == "active"                # reading a dataset: allowed
    s = TestingSessionLocal()
    assert s.query(m.CISubscription).filter_by(public_id=start_id).one().status == "approved"
    refused = [e for e in s.query(m.CIEvent).filter_by(action="activation_refused")]
    assert [e.detail.get("reason") for e in refused] == [CODE]
    s.close()
