"""Guarded LIVE Apify verification (run locally, with your own token; it spends real Apify credit).

Three commands, from cheapest to most complete:

  check     Authentication (GET /v2/users/me) and metadata of every Actor in the registry. No Actor is run,
            no credit is spent.
              python -m scripts.apify_live_test check

  single    ONE Actor run with strict limits, then status polling, paginated dataset retrieval and
            normalisation through the production adapter. Writes a JSON evidence file. No database.
              python -m scripts.apify_live_test single --actor reddit --query "Moromaa" \\
                  --max-records 10 --max-spend 0.20 --max-runtime 180 --confirm-spend 0.20
              python -m scripts.apify_live_test single --actor amazon_reviews \\
                  --url "https://www.amazon.in/dp/<ASIN>" --max-records 10 --max-spend 0.25 --confirm-spend 0.25

  collect   The full autonomous pipeline (discovery -> plan -> collection -> ingest -> analysis) for one brand
            against your local database and an existing deal, with strict limits (<= 3 collection jobs,
            1 concurrent run).
              python -m scripts.apify_live_test collect --decision-id 1 --brand "Moromaa" \\
                  --website https://moromaa.com --category food --max-records 10 --max-spend 0.50 --confirm-spend 0.50

Authentication: APIFY_API_TOKEN in this shell (local), or APIFY_AUTH_MODE=proxy where an HTTPS proxy injects the
credential (no token in the process; authentication is verified with /v2/users/me before any run).

Safety: refuses without a configured credential; --confirm-spend must equal --max-spend; hard ceilings of 25 records,
1.00 USD and 300 s per Actor run; maxItems, timeout and maxTotalChargeUsd are sent to Apify with each run.
The token is never printed. "Verified" is reported only when a run SUCCEEDED and its dataset was retrieved.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

MAX_RECORDS, MAX_SPEND, MAX_RUNTIME = 25, Decimal("1.00"), 300
OUT_DIR = pathlib.Path(__file__).resolve().parents[1] / "live_test_output"


def _guard(args) -> None:
    from consumer_intel.discovery.apify_api import auth_status

    auth = auth_status()
    if not auth["configured"]:
        sys.exit(f"REFUSED: {auth['problem']}.")
    if getattr(args, "max_spend", None) is not None:
        if Decimal(args.max_spend) > MAX_SPEND or int(args.max_records) > MAX_RECORDS or int(args.max_runtime) > MAX_RUNTIME:
            sys.exit(f"REFUSED: limits exceed the live-test ceilings ({MAX_RECORDS} records, {MAX_SPEND} USD, {MAX_RUNTIME} s)")
        if args.confirm_spend is None or Decimal(args.confirm_spend) != Decimal(args.max_spend):
            sys.exit(f"REFUSED: pass --confirm-spend {args.max_spend} to confirm the maximum Apify spend for this test")


def cmd_check(args) -> int:
    from consumer_intel.discovery.apify_api import ApifyApi, ApifyHTTPError
    from consumer_intel.discovery.config import load_registry

    _guard(args)
    api = ApifyApi()
    print(f"Authentication mode: {api.auth_mode}"
          + (" (credential injected by the HTTPS proxy; no token in this process)" if api.auth_mode == "proxy" else ""))
    try:
        me = api.verify_authentication()
    except ApifyHTTPError as e:
        print(f"AUTH FAILED: {e}")
        return 1
    print(f"Authenticated as Apify user {me['username']!r} (plan {me['plan']}).")
    reg, _ = load_registry()
    ok = True
    for key, spec in reg.items():
        try:
            a = api.actor(spec.actor_id)
            infos = a.get("pricingInfos") or []
            pricing = infos[-1].get("pricingModel") if infos and isinstance(infos[-1], dict) else None
            print(f"  [ok]   {key:20s} {spec.actor_id:40s} pricing={pricing} enabled={spec.enabled}")
        except ApifyHTTPError as e:
            ok = False
            print(f"  [FAIL] {key:20s} {spec.actor_id:40s} {e}  -> set APEX_APIFY_ACTOR_{key.upper()} to a valid Actor")
    return 0 if ok else 2


def cmd_single(args) -> int:
    from consumer_intel.discovery import adapters as AD
    from consumer_intel.discovery.apify_api import ApifyApi, ApifyContractError, ApifyHTTPError
    from consumer_intel.discovery.config import load_registry

    _guard(args)
    reg, _ = load_registry()
    spec = reg.get(args.actor)
    if spec is None:
        sys.exit(f"unknown actor key {args.actor!r}; choose from {sorted(reg)}")
    params = {"max_items": int(args.max_records), "query": args.query, "url": args.url,
              "urls": [args.url] if args.url else [], "queries": [args.query] if args.query else []}
    run_input = {k: v for k, v in AD.INPUT_BUILDERS[spec.input_builder](params).items() if v is not None}
    api = ApifyApi()
    t0 = time.monotonic()
    evidence = {"actor_key": args.actor, "actor_id": spec.actor_id, "input": run_input,
                "limits": {"max_records": int(args.max_records), "max_spend_usd": str(args.max_spend),
                           "max_runtime_s": int(args.max_runtime)}, "started_at": datetime.now(timezone.utc).isoformat()}
    try:
        info = api.start_run(spec.actor_id, run_input, max_items=int(args.max_records), timeout_s=int(args.max_runtime),
                             memory_mb=spec.memory_mb, max_charge_usd=float(args.max_spend))
        print(f"Started run {info.run_id} (dataset {info.dataset_id}); polling...")
        info = api.wait_for_run(info.run_id, deadline_s=int(args.max_runtime) + 30, poll_s=10)
        items = list(api.dataset_items(info.dataset_id, max_items=int(args.max_records))) if info.dataset_id else []
    except (ApifyHTTPError, ApifyContractError) as e:
        print(f"LIVE TEST FAILED: {e}")
        return 1
    normalised, rejected = [], 0
    adapter = AD.REVIEW_ADAPTERS.get(spec.adapter) or AD.HIT_ADAPTERS.get(spec.adapter)
    for it in items:
        try:
            for r in adapter(it, {"source_url": args.url}):
                d = {k: (str(v) if v is not None and not isinstance(v, (str, int, float, bool, list, dict)) else v)
                     for k, v in r.__dict__.items() if k not in ("raw", "author")}
                normalised.append(d)
        except AD.Rejected:
            rejected += 1
    verified = info.status == "SUCCEEDED" and len(items) > 0
    evidence.update({"run_id": info.run_id, "status": info.status, "status_message": info.status_message,
                     "dataset_id": info.dataset_id, "usage_usd": info.usage_usd, "records_retrieved": len(items),
                     "records_normalised": len(normalised), "records_rejected": rejected,
                     "elapsed_s": round(time.monotonic() - t0, 1), "api_calls": api.calls,
                     "raw_field_names": sorted({k for it in items for k in it})[:80],
                     "sample_normalised": normalised[:5], "verified": verified})
    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"{args.actor}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    out.write_text(json.dumps(evidence, indent=1, default=str))
    print(json.dumps({k: evidence[k] for k in ("status", "run_id", "dataset_id", "usage_usd", "records_retrieved",
                                                "records_normalised", "records_rejected", "verified")}, indent=1))
    print(f"Evidence written to {out}")
    print("LIVE APIFY VERIFIED for this Actor." if verified else "NOT VERIFIED: the run did not succeed with data.")
    return 0 if verified else 3


def cmd_collect(args) -> int:
    from consumer_intel.discovery import orchestrator as OR
    from consumer_intel.discovery.apify_api import ApifyApi
    from db.database import SessionLocal
    from db.models import CICollectionJob, Decision, WorkspaceMembership

    _guard(args)
    db = SessionLocal()
    d = db.get(Decision, args.decision_id)
    if d is None:
        sys.exit(f"deal {args.decision_id} not found")
    member = db.query(WorkspaceMembership).filter_by(workspace_id=d.workspace_id).first()
    lim = {"max_records_per_actor": int(args.max_records), "max_spend_per_collection_usd": str(args.max_spend),
           "max_runtime_s_per_run": int(args.max_runtime), "max_collection_jobs": 3, "max_concurrent_runs": 1,
           "max_reddit_queries": 1, "max_listings_per_brand": 1, "max_competitors": 0, "max_videos": 1,
           "max_instagram_posts": 3, "max_total_runtime_s": 1200}
    inputs = {"brand": args.brand, "website": args.website, "products": args.product or [], "category": args.category,
              "competitors": args.competitor or [], "geography": args.geography}
    run = OR.create_run(db, member.user_id if member else None, d.workspace_id, d.id, inputs, "live", lim, args.confirm_spend)
    print(f"Run {run.public_id}: {run.status}")
    if run.status != "queued":
        print(run.error)
        return 1
    run = OR.execute(db, run.public_id, lambda r: ApifyApi())
    print(f"Run finished: {run.status} spend={run.spend_usd} USD error={run.error}")
    for j in db.query(CICollectionJob).filter_by(run_id=run.id).order_by(CICollectionJob.id):
        print(f"  {j.phase:10s} {j.source_kind:20s} {j.status:14s} retrieved={j.records_retrieved:3d} "
              f"accepted={j.records_accepted:3d} run={j.actor_run_id} {j.failure_reason or ''}")
    verified = db.query(CICollectionJob.id).filter(CICollectionJob.run_id == run.id, CICollectionJob.records_retrieved > 0,
                                                   CICollectionJob.status.in_(("succeeded", "partial"))).first()
    print("LIVE APIFY VERIFIED (at least one Actor run succeeded with dataset retrieval)." if verified
          else "NOT VERIFIED.")
    return 0 if verified else 3


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for name in ("single", "collect"):
        s = sub.add_parser(name)
        s.add_argument("--max-records", type=int, default=10)
        s.add_argument("--max-spend", default="0.20")
        s.add_argument("--max-runtime", type=int, default=180)
        s.add_argument("--confirm-spend", default=None)
    sp = sub.choices["single"]
    sp.add_argument("--actor", required=True)
    sp.add_argument("--query")
    sp.add_argument("--url")
    cp = sub.choices["collect"]
    cp.add_argument("--decision-id", type=int, required=True)
    cp.add_argument("--brand", required=True)
    cp.add_argument("--website")
    cp.add_argument("--category")
    cp.add_argument("--geography", default="IN")
    cp.add_argument("--product", action="append")
    cp.add_argument("--competitor", action="append")
    args = p.parse_args(argv)
    return {"check": cmd_check, "single": cmd_single, "collect": cmd_collect}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
