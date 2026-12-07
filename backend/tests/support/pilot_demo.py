"""DSG internal pilot: synthetic end-to-end demonstration (no external requests).

    TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/apex_pilot_demo_test \\
        python -m tests.support.pilot_demo --out DIR

1. A company/deal enters Apex and its synthetic data room is ingested.
2. The dataset of an existing run of an approved (two-person) Apify Actor is read from a
   LOOPBACK MOCK of the Apify API (synthetic token, no real Actor, no credits) and enters
   the common consumer-intelligence ingestion pipeline (matching, dedup, provenance). Starting
   a run through this connector is disabled by the collection policy (2026-12-07), so the demo
   reads an existing dataset instead.
3. Rule-based consumer intelligence is generated from that evidence.
4. The findings are published into the deal's data room as a consumer evidence pack and
   frozen into the diligence run, where they become cited risks and a memo section.
5. The ten-stage diligence workflow produces an evidence-linked IC memo (LLM = the
   rule-based test stand-in behind the real gateway; no data leaves the machine).
Test-support only: never imported by application code.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

SYNTHETIC_TOKEN = "apify_api_SYNTHETICpilotDEMOtoken0000"
ACTOR = "apexsynthetic~youtube-comments"


def actor_fields() -> dict:
    return {"actor_id": ACTOR, "build": "1.0.0", "title": "Synthetic YouTube comments Actor (official-API based)",
            "purpose": "Public comments on the company's own YouTube videos (synthetic demonstration).",
            "collection_method": "official_api", "platforms": ["youtube"],
            "allowed_input_hosts": ["www.youtube.com", "youtube.com"],
            "input_template": {"startUrls": [{"url": "https://www.youtube.com/watch?v=bl1"},
                                             {"url": "https://www.youtube.com/watch?v=bl2"}], "maxComments": 200},
            "overridable_input_keys": ["maxComments"],
            "mapping": {"platform": "youtube", "external_id_prefix": "yt:comment:",
                        "fields": {"external_id": "cid", "url": "url", "text": "text", "author": "author",
                                   "published_at": "date", "item_type": "type", "parent_external_id": "replyTo",
                                   "thread_external_id": "videoId"},
                        "engagement": {"likes": "votes"}},
            "capabilities": {"posts": "partial", "comments": "partial", "replies": "partial", "history": "partial"},
            "pricing_model": "pay_per_result", "max_charge_usd_per_run": 0.50, "timeout_s": 300, "memory_mb": 512,
            "max_items": 1000}


def start_mock_apify(dataset: list[dict]):
    from tests.support.ci_mock import MockServer, json_ok

    srv = MockServer().__enter__()
    srv.route("/v2/users/me/limits", json_ok({"data": {"current": {"monthlyUsageUsd": 0.0},
                                                       "limits": {"maxMonthlyUsageUsd": 15.0}}}))
    srv.route(f"/v2/acts/{ACTOR}", json_ok({"data": {"id": "a1", "pricingInfos": [
        {"pricingModel": "PRICE_PER_DATASET_ITEM"}]}}))
    srv.route(f"/v2/acts/{ACTOR}/runs", json_ok({"data": {"id": "demo-run-1", "status": "READY",
                                                          "defaultDatasetId": "demo-ds"}}), method="POST")
    states = ["RUNNING", "SUCCEEDED"]
    srv.route("/v2/actor-runs/demo-run-1", lambda r: json_ok({"data": {
        "id": "demo-run-1", "status": states.pop(0) if len(states) > 1 else states[0],
        "defaultDatasetId": "demo-ds", "usageTotalUsd": 0.12}}))
    srv.route("/v2/datasets/demo-ds/items", lambda r: json_ok(
        dataset[int(r["query"]["offset"]):int(r["query"]["offset"]) + int(r["query"]["limit"])]))
    return srv


def run_pilot(Session, *, out: Path | None = None) -> dict:
    """Runs the whole pilot flow on an already-migrated database; returns a summary."""
    import db.models as m
    from agent_runtime.agent import default_registry
    from agent_runtime.common import utcnow
    from agent_runtime.worker import Worker
    from consumer_intel.analysis import analyse_pending, insights
    from consumer_intel.diligence_bridge import publish_evidence_pack, snapshot_for_decision
    from consumer_intel.pipeline import normalize
    from consumer_intel.runner import run_subscription
    from core.config import settings
    from diligence import store
    from docintel.service import DocumentService
    from tests.support import synthetic_consumer as SC
    from tests.support import synthetic_dataroom as DR
    from tests.support.diligence_fakes import analyst_gateway

    os.environ["APIFY_TOKEN"] = SYNTHETIC_TOKEN
    settings.APIFY_TOTAL_BUDGET_USD = 15.0
    settings.APIFY_BUDGET_APPROVED_AT = "synthetic-demo"
    s = Session()
    ws = m.Workspace(name="DSG Consumer Partners (synthetic pilot)")
    users = {r: m.User(email=f"{r.lower()}-{uuid.uuid4().hex[:6]}@example.test", name=f"Demo {r}", role=r,
                       hashed_password="x", is_active=True) for r in ("Analyst", "Partner", "Admin")}
    subj = m.DecisionSubject(name=DR.COMPANY)
    s.add_all([ws, subj, *users.values()])
    s.flush()
    for u in users.values():
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Member"))
    d = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"{DR.COMPANY} Series A")
    s.add(d)
    s.commit()
    ids = {r: u.id for r, u in users.items()}
    ws_id, decision_id = ws.id, d.id
    s.close()
    analyst = type("U", (), {"id": ids["Analyst"]})()

    # 1. data room
    for name, data in DR.files():
        sx = Session()
        DocumentService(sx).ingest(analyst, decision_id, name, data)
        sx.close()

    # 2. consumer-intelligence company, approved Actor, approved subscription, mock Apify run
    s = Session()
    now = utcnow()
    co = m.CICompany(public_id=str(uuid.uuid4()), workspace_id=ws_id, name=DR.COMPANY, slug="brightleaf",
                     status="active", decision_id=decision_id, created_by=ids["Analyst"], created_at=now, updated_at=now)
    s.add(co)
    s.flush()
    for kind, values in SC.TERMS.items():
        for v in values:
            s.add(m.CITerm(workspace_id=ws_id, company_id=co.id, kind=kind, value=v, normalized=normalize(v),
                           active=True, created_at=now))
    actor = m.CIApifyActor(public_id=str(uuid.uuid4()), workspace_id=ws_id, status="approved",
                           created_by=ids["Analyst"], approved_by=ids["Partner"], approved_at=now,
                           terms_url="https://synthetic.example.test/actor-terms", reviewer="Demo Partner",
                           terms_reviewed_at=now, implementation_reviewed_at=now,
                           review_notes="Synthetic demo: official API based, pay-per-result, no proxy, no login.",
                           created_at=now, updated_at=now, **actor_fields())
    s.add(actor)
    s.flush()
    srv = start_mock_apify(SC.dataset())
    sub = m.CISubscription(public_id=str(uuid.uuid4()), workspace_id=ws_id, company_id=co.id, source_id="apify_actor",
                           label="YouTube comments via approved Apify Actor", mode="automated",
                           config={"actor_entry_id": actor.public_id, "api_base": srv.base, "dataset_id": "demo-ds"},
                           status="approved",
                           legal_basis="Synthetic demo: public comments on the company's own videos.",
                           approved_by=ids["Admin"], approved_at=now, created_by=ids["Analyst"],
                           created_at=now, updated_at=now)
    s.add(sub)
    s.flush()
    s.add(m.CIEvent(workspace_id=ws_id, company_id=co.id, actor=f"user:{ids['Analyst']}",
                    action="activation_requested", detail={"subscription": sub.public_id}, created_at=now))
    s.commit()
    collection = run_subscription(Session, sub.id, sleep=lambda x: None)
    srv.__exit__(None, None, None)

    # 3. consumer intelligence
    analysis = analyse_pending(s, s.get(m.CICompany, co.id))
    company_insights = insights(s, s.get(m.CICompany, co.id))
    # 4. evidence pack into the data room, snapshot frozen into the diligence run
    pack = publish_evidence_pack(s, analyst, s.get(m.CICompany, co.id))
    snap = snapshot_for_decision(s, ws_id, decision_id)
    run_id = store.create_run(s, analyst, decision_id, ws_id, "consumer", consumer_snapshot=snap).public_id
    s.close()
    # 5. ten-stage diligence workflow
    gw, _ = analyst_gateway()
    Worker(Session, gw, registry=default_registry(), worker_id="pilot").run_until_idle(5)
    s = Session()
    run = store.get_run(s, run_id)
    rows = {r.stage: r.output for r in store.stage_rows(s, run)}
    spend = s.query(m.CIApifyRun).all()
    summary = {
        "collection": collection, "analysis": analysis, "evidence_pack": pack,
        "apify_ledger": [{"run": r.apify_run_id, "status": r.status, "cap": r.charge_cap_usd, "usage": r.usage_usd}
                         for r in spend],
        "insights": company_insights,
        "snapshot_risks": [r["code"] for r in snap["risks"]],
        "run": {"id": run.public_id, "status": run.status, "recommendation": run.recommendation},
        "risks": rows.get("risks", {}).get("risks", []),
        "memo": rows.get("memo", {}).get("memo"),
    }
    memo_md = rows.get("memo", {}).get("memo_markdown") or ""
    s.close()
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "brightleaf_pilot_ic_memo.md").write_text(memo_md)
        (out / "brightleaf_pilot_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    summary["memo_markdown"] = memo_md
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APEX_LLM_MODE", "test")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool

    from tests.support import database as testdb

    owner = testdb.owner_engine()
    testdb.rebuild_schema(owner)
    with owner.begin() as c:
        testdb.ensure_app_role(c)
    Session = sessionmaker(bind=create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool))
    summary = run_pilot(Session, out=Path(args.out))
    print(json.dumps({k: summary[k] for k in ("collection", "analysis", "evidence_pack", "snapshot_risks", "run")},
                     default=str, indent=1), file=sys.stderr)
    return 0 if summary["run"]["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
