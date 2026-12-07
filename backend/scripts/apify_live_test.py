"""Guarded LIVE Apify verification under the collection policy (consumer_intel/collection_policy.py).

Three commands. Only `collect` can start an Actor run, and only under a collection-specific approval.

  check      Authentication (GET /v2/users/me), metadata of every Actor in the registry and a comparison of
             Apify's current pricing with the reviewed declaration. No Actor is run, no credit is spent.
               python -m scripts.apify_live_test check

  preflight  Read-only: builds the Actor input for one query or target and shows whether the collection
             policy would authorise it under the given approval file (pricing read from Apify, cost
             responsibility, record and spend limits, pilot scale, hard ceiling). Never starts a run.
               python -m scripts.apify_live_test preflight --approval approval.json --actor reddit \\
                   --brand "<brand>" --query '"<brand>"'

  collect    The governed pipeline (discovery -> plan -> collection -> ingest -> analysis) for one brand against
             your local database and an existing deal. Every Actor run must be covered by an approval in the
             file, which is recorded on the collection and cannot be used again.
               python -m scripts.apify_live_test collect --decision-id 1 --brand "<brand>" --approval approval.json \\
                   --max-records 10 --max-spend 0.05 --confirm-spend 0.05

Approval file: a JSON object or list of objects with ref, approved_on, brand, source_kind, actor_id, scope (exact
queries or targets), max_records, max_spend_usd and cost_responsibility (developer_pays_platform or
user_pays_platform). See docs/CONSUMER_COLLECTION_POLICY.md.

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
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

MAX_RECORDS, MAX_SPEND, MAX_RUNTIME = 25, Decimal("1.00"), 300


def _guard(args) -> None:
    from consumer_intel.discovery.apify_api import auth_status

    auth = auth_status()
    if not auth["configured"]:
        sys.exit(f"REFUSED: {auth['problem']}.")
    if getattr(args, "max_spend", None) is not None:
        if Decimal(args.max_spend) > MAX_SPEND or int(args.max_records) > MAX_RECORDS or int(args.max_runtime) > MAX_RUNTIME:
            sys.exit(f"REFUSED: limits exceed the live-test ceilings ({MAX_RECORDS} records, {MAX_SPEND} USD, {MAX_RUNTIME} s)")
        if args.cmd == "collect" and (args.confirm_spend is None or Decimal(args.confirm_spend) != Decimal(args.max_spend)):
            sys.exit(f"REFUSED: pass --confirm-spend {args.max_spend} to confirm the maximum Apify spend for this test")


def _pricing_review(spec, meta: dict) -> str:
    """How Apify's current pricing compares with the reviewed declaration (read-only, informational)."""
    from consumer_intel import collection_policy as CP

    if not spec.pricing.reviewed:
        return "review=NOT-REVIEWED (live runs refused)"
    try:
        actual = CP.pricing_from_actor(meta)
        CP.check_pricing(spec.pricing, actual)
    except CP.PolicyRefusal as e:
        return f"review=CHANGED ({e.code}; live runs refused)"
    return f"review=matches cost={actual.cost_responsibility}"


def _load_approvals(path: str) -> list:
    data = json.loads(pathlib.Path(path).read_text())
    return data if isinstance(data, list) else [data]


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
            print(f"  [ok]   {key:20s} {spec.actor_id:40s} pricing={pricing} enabled={spec.enabled} "
                  f"{_pricing_review(spec, a)}")
        except ApifyHTTPError as e:
            ok = False
            print(f"  [FAIL] {key:20s} {spec.actor_id:40s} {e}  -> set APEX_APIFY_ACTOR_{key.upper()} to a valid Actor")
    return 0 if ok else 2


def cmd_preflight(args) -> int:
    """Read-only: would the collection policy authorise this run? Never starts an Actor."""
    from consumer_intel import collection_policy as CP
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
    print(json.dumps({"actor_id": spec.actor_id, "input": run_input,
                      "declared_pricing": spec.pricing.as_dict()}, indent=1, default=str))
    try:
        CP.check_run_input(run_input)
        approvals = CP.parse_approvals(_load_approvals(args.approval))
        api = ApifyApi()
        api.ensure_authenticated()
        try:
            actual = CP.pricing_from_actor(api.actor(spec.actor_id))
        except (ApifyHTTPError, ApifyContractError) as e:
            raise CP.PolicyRefusal("pricing_unverified", str(e)) from None
        spent = CP.PRIOR_UNRECORDED_SPEND_USD
        try:
            from consumer_intel.apify.ledger import all_live_spend
            from db.database import SessionLocal

            db = SessionLocal()
            try:
                spent = Decimal(str(all_live_spend(db)))
            finally:
                db.close()
        except Exception:  # noqa: BLE001 - no database: the recorded pre-ledger spend is the floor
            print("note: no database reachable; spend so far counted as the recorded pre-ledger spend only")
        auth = CP.authorise_run(brand=args.brand, source_kind=args.actor, platform=spec.platform,
                                actor_id=spec.actor_id, scope=args.query or args.url,
                                requested_items=int(args.max_records), requested_charge_usd=Decimal(args.max_spend),
                                declared=spec.pricing, actual=actual, approvals=approvals, spent_total_usd=spent)
    except CP.PolicyRefusal as e:
        print(f"NOT AUTHORISED: {e}")
        return 4
    print(f"AUTHORISED under approval {auth.approval_ref}: at most {auth.max_items} records and "
          f"{auth.max_charge_usd} USD; platform usage: {auth.cost_responsibility}. Nothing was started.")
    return 0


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
    try:
        run = OR.create_run(db, member.user_id if member else None, d.workspace_id, d.id, inputs, "live", lim,
                            args.confirm_spend, approvals=_load_approvals(args.approval))
    except OR.StartError as e:
        print(f"REFUSED ({e.code}): {e}")
        return 1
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
    for name in ("preflight", "collect"):
        s = sub.add_parser(name)
        s.add_argument("--max-records", type=int, default=10)
        s.add_argument("--max-spend", default="0.20")
        s.add_argument("--max-runtime", type=int, default=180)
        s.add_argument("--confirm-spend", default=None)
        s.add_argument("--approval", required=True, help="JSON file with the collection-specific approval(s)")
    sp = sub.choices["preflight"]
    sp.add_argument("--actor", required=True)
    sp.add_argument("--brand", required=True)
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
    return {"check": cmd_check, "preflight": cmd_preflight, "collect": cmd_collect}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
