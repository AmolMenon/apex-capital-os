"""End-to-end platform demonstration on FICTIONAL companies (no network, no live collection, no model calls).

    TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/apex_demo_test \\
        python -m tests.support.platform_demo --out /path/to/output_dir [--only beauty,fnb] [--brightleaf]

Rebuilds the schema of the throwaway TEST_DATABASE_URL database, then for each synthetic sector pack
(tests/support/sector_packs.py) runs, as the restricted apex_app role:
  deal record (round terms) -> data room upload and document intelligence -> financial ingestion of the MIS ->
  deterministic financial analysis -> cap-table and exit-returns models -> bottom-up market sizing with the
  management claim challenged -> competitor register -> rule-suggested risks adopted into the register ->
  synthetic consumer discovery (offline mock transport; records are marked synthetic) -> evidence-only IC report
  on the durable job queue -> Markdown / DOCX / PDF export, plus a JSON summary.
With --brightleaf it also runs the ten-stage diligence workflow on the Brightleaf synthetic data room (rule-based
stand-in model behind the real gateway) and adds every module above, so that report carries a workflow
recommendation. The sector packs have no diligence run, and their reports say so.
Test-support only: never imported by application code.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _say(*a):
    print(*a, file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--brightleaf", action="store_true")
    args = ap.parse_args(argv)
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APEX_LLM_MODE", "test")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool

    import db.models as m
    from tests.support import database as testdb

    owner = testdb.owner_engine()
    testdb.rebuild_schema(owner)
    with owner.begin() as c:
        testdb.ensure_app_role(c)
    Session = sessionmaker(bind=create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool))

    s = Session()
    ws = m.Workspace(name="Synthetic Growth Fund I")
    analyst = m.User(email="analyst@example.test", name="Demo Analyst", hashed_password="x", role="Analyst", is_active=True)
    partner = m.User(email="partner@example.test", name="Demo Partner", hashed_password="x", role="Partner", is_active=True)
    s.add_all([ws, analyst, partner])
    s.flush()
    for u in (analyst, partner):
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Member"))
    s.commit()
    ids = (ws.id, analyst.id, partner.id)
    s.close()

    from tests.support import sector_packs as SP

    only = {x for x in args.only.split(",") if x}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for p in SP.PACKS:
        if only and p.key not in only:
            continue
        summary[p.key] = run_pack(Session, ids, p, out)
    if args.brightleaf:
        summary["brightleaf"] = run_brightleaf(Session, ids, out)
    (out / "platform_demo_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    _say(f"summary written to {out / 'platform_demo_summary.json'}")
    return 0 if all(v.get("report_status") == "complete" for v in summary.values()) else 1


class _U:
    def __init__(self, uid, role):
        self.id, self.role = uid, role


def _deal(Session, ids, values):
    import db.models as m
    from deals import service as D

    ws_id, analyst_id, _ = ids
    s = Session()
    d = D.create_deal(s, s.get(m.User, analyst_id), values, ws_id)
    s.commit()
    did = d.id
    s.close()
    return did


def _upload(Session, ids, did, name, data):
    from docintel.service import DocumentService

    s = Session()
    v = DocumentService(s).ingest(_U(ids[1], "Analyst"), did, name, data)
    status, vid, docid = v.status, v.id, v.document_id
    s.commit()
    s.close()
    _say(f"  {name}: {status}")
    return vid, docid


def _modules(Session, ids, did, p, out_rows):
    """Financial ingestion and analysis, models, market sizing, competitors, consumer, risks."""
    import db.models as m
    from consumer_intel.discovery import orchestrator as OR
    from consumer_intel.discovery.apify_api import ApifyApi
    from consumer_intel.discovery.mock_apify import FakeApifyTransport, synthetic_scenario
    from deals import risks as RK
    from finance.engine import service as FS
    from finance.ingest_store import FinanceIngestStore
    from market import service as MS
    from tests.support import sector_packs as SP

    ws_id, analyst_id, _ = ids
    if p is not None:
        mis = SP.mis(p)
        vid, _ = _upload(Session, ids, did, f"{p.key}_MIS_FY2026.xlsx", mis)
        _upload(Session, ids, did, f"{p.key}_company_overview.docx", SP.narrative(p))
        s = Session()
        v = s.get(m.DocVersion, vid)       # the same bytes that were uploaded (document storage is off in the demo)
        run, _ = FinanceIngestStore(s, ws_id, did).ingest(v, mis, "demo")
        out_rows["financial_facts"] = len(run.fact_ids)
        s.commit()
        s.close()
    s = Session()
    d = s.get(m.Decision, did)
    fa = FS.run_fact_analysis(s, d, analyst_id)
    s.commit()
    calcs = s.query(m.FinCalculation).filter_by(run_id=fa.id).all()
    out_rows["calculations"] = len(calcs)
    out_rows["calc_warnings"] = sorted({c.metric for c in calcs if c.status == "warning"})
    pick = {c.metric: c.result.get("value") for c in calcs if c.metric in ("runway_months", "cac")}
    out_rows["runway_months"], out_rows["cac_latest"] = pick.get("runway_months"), pick.get("cac")
    if p is not None:
        FS.save_model(s, d, analyst_id, "cap_table_round", "default", SP.cap_table(p), "Synthetic term sheet draft")
        _, er = FS.save_model(s, d, analyst_id, "exit_returns", "default", SP.exit_returns(p), "Illustrative exits")
        _, mr = FS.save_model(s, d, analyst_id, "market_sizing", "default", SP.market_sizing(p), "Synthetic sizing")
        s.commit()
        mc = {c.metric: c.result for c in s.query(m.FinCalculation).filter_by(run_id=mr.id)}
        out_rows["tam_bottom_up"] = mc["tam_bottom_up"]["value"]
        out_rows["claimed_tam_check"] = mc.get("claimed_tam_vs_bottom_up", {}).get("value")
        ex = [c.result for c in s.query(m.FinCalculation).filter_by(run_id=er.id) if c.metric == "exit_scenarios"]
        out_rows["exit_scenarios"] = ex[0]["value"] if ex else None
        for c in p.competitors:
            MS.add_competitor(s, d, analyst_id, {**c, "basis": "management_claim", "category": p.sub_sector})
        s.commit()
        brand, prods, comps = p.company, list(p.products), [p.competitors[0]["name"]]
    else:
        brand, prods, comps = "Brightleaf Oat Co", ["Oat Milk"], ["Competitor Alpha Oats"]
    inp = {"brand": brand, "products": prods, "competitors": comps, "website": None, "category": "consumer",
           "geography": "IN"}
    run = OR.create_run(s, analyst_id, ws_id, did, inp, "mock")
    api = ApifyApi("k", transport=FakeApifyTransport(synthetic_scenario(brand, prods, comps, None), token="k"),
                   sleep=lambda x: None)
    OR.execute(s, run.public_id, lambda r: api, poll_s=0)
    s.commit()
    d = s.get(m.Decision, did)
    sugg = RK.suggestions(s, d)
    for x in sugg:
        RK.adopt(s, d, analyst_id, x["rule"])
    s.commit()
    out_rows["risks_adopted"] = [x["title"] for x in sugg]
    s.close()


def _report(Session, ids, did, out, stem, out_rows):
    import db.models as m
    from agent_runtime.agent import default_registry
    from agent_runtime.service import JobService
    from agent_runtime.worker import Worker
    from reports.ic import review as RV
    from reports.ic import service as S

    ws_id, analyst_id, partner_id = ids
    s = Session()
    r = S.create(s, ws_id, did, analyst_id, "evidence_only")
    JobService(s).enqueue(_U(analyst_id, "Analyst"), "ic_report_generation", {"report_id": r.public_id},
                          decision_id=did)
    rid = r.id
    s.close()
    Worker(Session, None, registry=default_registry(), worker_id="demo-ic").run_until_idle(3)
    s = Session()
    r = s.get(m.ICReport, rid)
    for fmt, ext in (("markdown", "md"), ("docx", "docx"), ("pdf", "pdf")):
        data, _, _ = S.export(s, r, fmt)
        (out / f"{stem}_ic_report.{ext}").write_bytes(data)
    md = S.markdown(s, r)
    RV.act(s, r, s.get(m.User, analyst_id), "submitted")
    RV.act(s, r, s.get(m.User, partner_id), "approved", rationale="Evidence pack complete for a first IC read.")
    RV.act(s, r, s.get(m.User, partner_id), "decision_recorded", decision=r.recommendation,
           rationale="Demo: decision recorded in line with the rules-based recommendation.")
    s.commit()
    out_rows.update({
        "report_status": r.status, "recommendation": r.recommendation_basis["label"],
        "recommendation_reasons": r.recommendation_basis["reasons"],
        "conditions": r.recommendation_basis["conditions"], "pack_counts": r.pack["counts"],
        "markdown_words": len(md.split()), "unavailable_blocks": md.count("**Unavailable.**"),
        "red_team_challenges": [i["text"] for i in r.pack["items"] if i["id"].startswith("T")],
        "top_questions": [i["text"] for i in r.pack["items"] if i["id"].startswith("P")],
        "review_state": RV.view(s, r)["state"],
    })
    s.close()
    _say(f"  IC report: {out_rows['report_status']}, {out_rows['recommendation']}, {out_rows['markdown_words']} words")


def run_pack(Session, ids, p, out) -> dict:
    _say(f"{p.company}")
    did = _deal(Session, ids, {"company_name": p.company, "sector": p.sector, "sub_sector": p.sub_sector,
                               "business_model": p.business_model, "description": p.description, "country": "India",
                               "currency": "INR", "round_name": "Series A", "instrument": "equity",
                               "round_size": p.round_size, "pre_money_valuation": p.pre_money, "stage": "diligence"})
    rows: dict = {"company": p.company, "sector": p.sector, "decision_id": did}
    _modules(Session, ids, did, p, rows)
    _report(Session, ids, did, out, p.key, rows)
    return rows


def run_brightleaf(Session, ids, out) -> dict:
    import db.models as m
    from agent_runtime.agent import default_registry
    from agent_runtime.worker import Worker
    from diligence import store
    from tests.support import synthetic_dataroom as DR
    from tests.support.diligence_fakes import analyst_gateway

    _say(DR.COMPANY)
    did = _deal(Session, ids, {"company_name": DR.COMPANY, "business_model": "omnichannel_brand", "currency": "USD",
                               "round_name": "Series A", "stage": "diligence"})
    for name, data in DR.files():
        _upload(Session, ids, did, name, data)
    s = Session()
    run_id = store.create_run(s, _U(ids[1], "Analyst"), did, ids[0], "consumer").public_id
    s.close()
    gw, _ = analyst_gateway()
    Worker(Session, gw, registry=default_registry(), worker_id="demo").run_until_idle(5)
    s = Session()
    status = store.get_run(s, run_id).status
    s.close()
    rows: dict = {"company": DR.COMPANY, "decision_id": did, "diligence_run": status}
    _modules(Session, ids, did, None, rows)
    _report(Session, ids, did, out, "brightleaf", rows)
    return rows


if __name__ == "__main__":
    raise SystemExit(main())
