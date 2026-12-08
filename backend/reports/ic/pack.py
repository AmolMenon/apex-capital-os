"""Evidence pack: everything the IC report may say, each item with a citation id, classification and source.

Sources (all read-only):
  - the Phase 1 evidence store (current version of every active statement: findings, profile, figures,
    metrics, market sizes, competitors, people, risks, mitigants, contradictions, gaps, objections,
    thesis, rationale, recommendation) with its classification, verification state and exact evidence
    (document, version, location, quote);
  - Step 2.1 financial facts (reported, normalised, with sheet!cell);
  - the consumer-intelligence report (counts, themes, verbatims, coverage; synthetic data flagged);
  - the latest completeness assessment (information requests) and the latest diligence run's memo.
  - the deal record, financial-engine calculations, competitor and risk registers and consumer-evidence questions
    (reports/ic/pack_extra.py), and rule-derived red-team challenges and top questions (reports/ic/challenge.py).
Item ids: E# (evidence store), F# (financial facts), C# (consumer intelligence), Q# (information requests),
D#/K#/R#/X#/U# (pack_extra), T# (red-team challenges), P# (top questions).
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Optional

from db.models import (CICompany, Decision, DecisionSubject, DiligenceRun, DiligenceStageResult, DocDocument,
                       DocVersion, EvSource, EvStatement, FinFact)
from evidence import coverage as COV
from evidence.store import EvidenceStore

CLASS_LABEL = {"verified_fact": "Verified fact", "management_claim": "Management claim",
               "third_party_claim": "Third-party claim", "analyst_calculation": "Analyst calculation",
               "analyst_interpretation": "Analyst interpretation", "hypothesis": "Hypothesis",
               "unavailable": "Unavailable information", "assumption": "Analyst assumption"}


def _num(v) -> Optional[str]:
    if v is None:
        return None
    s = format(Decimal(v).normalize(), "f")
    return s


def build(db, workspace_id: int, decision_id: int) -> dict:
    d = db.get(Decision, decision_id)
    subj = db.get(DecisionSubject, d.subject_id) if d and d.subject_id else None
    items: list[dict] = []

    # ---- Phase 1 evidence store
    store = EvidenceStore(db, workspace_id, decision_id)
    sts = store.statements()
    cur = store.latest_many([s.id for s in sts])
    ev = store.evidence_of([v.id for v in cur.values()])
    srcs = {s.id: s for s in db.query(EvSource).filter_by(decision_id=decision_id)}
    n = 0
    for st in sorted(sts, key=lambda s: s.id):
        v = cur.get(st.id)
        if v is None or v.lifecycle == "withdrawn" or v.verification == "rejected":
            continue
        n += 1
        evs = ev.get(v.id, [])
        sources = []
        for e in evs[:3]:
            s = srcs.get(e.source_id)
            sources.append({"title": s.title if s else None, "provenance": s.provenance if s else None,
                            "location": e.anchor_label, "quote": (e.quote or "")[:400], "url": s.url if s else None,
                            "source_id": s.public_id if s else None})
        items.append({"id": f"E{n}", "origin": "evidence_store", "statement": st.public_id, "kind": st.kind,
                      "module": st.module, "key": st.stmt_key, "subject": st.subject, "metric": st.metric,
                      "period": v.period or st.period, "text": v.text, "value": _num(v.value_num), "unit": v.unit,
                      "currency": v.currency, "classification": v.classification, "verification": v.verification,
                      "attributes": v.attributes or {}, "sources": sources})

    # derived_from links between evidence-store items, as pack ids: a calculation's inputs (Appendix 22)
    pid = {i["statement"]: i["id"] for i in items}
    sid = {st.id: st.public_id for st in sts}
    by_pid = {i["id"]: i for i in items}
    for ln in store.links([s.id for s in sts]):
        if ln.relation != "derived_from":
            continue
        a, b = pid.get(sid.get(ln.from_statement_id)), pid.get(sid.get(ln.to_statement_id))
        if a and b:
            by_pid[a].setdefault("derived_from", []).append(b)

    # ---- Step 2.1 financial facts (current versions only: latest per fact key)
    facts = (db.query(FinFact).filter(FinFact.decision_id == decision_id, FinFact.status == "normalised")
             .order_by(FinFact.fact_key, FinFact.version_no.desc()).all())
    seen, fn = set(), 0
    docs = {x.id: x for x in db.query(DocDocument).filter_by(decision_id=decision_id)}
    from docintel.exclusions import excluded_ids
    gone = excluded_ids(db, workspace_id, set(docs)) if docs else set()   # analyst-excluded documents (M10)
    for f in facts:
        if f.fact_key in seen:
            continue
        seen.add(f.fact_key)
        if f.document_id in gone:            # same rule as the finance store: an excluded document is not used
            continue
        fn += 1
        doc = docs.get(f.document_id)
        cls = "verified_fact" if f.source_tier == "record" and f.audit_status == "audited" else (
            "management_claim" if f.source_tier in ("record", "presentation", "narrative") else "third_party_claim")
        items.append({"id": f"F{fn}", "origin": "financial_fact", "kind": "financial_fact", "module": "financial",
                      "metric": f.line_item, "period": f"{f.period_type} {f.period_start}..{f.period_end}",
                      "text": f"{f.line_item}{' (' + f.dimension_value + ')' if f.dimension_value else ''} "
                              f"{f.period_type} ending {f.period_end}: {_num(f.value_normalised)} {f.currency or ''} "
                              f"({f.accounting_basis}, {f.audit_status})",
                      "value": _num(f.value_normalised), "unit": f.unit_kind, "currency": f.currency,
                      "classification": cls, "verification": "unverified",
                      "attributes": {"audit_status": f.audit_status, "basis": f.accounting_basis, "scope": f.entity_scope,
                                     "tax": f.tax_treatment, "flags": (f.detail or {}).get("flags")},
                      "sources": [{"title": doc.filename if doc else None, "location": f.cell_ref,
                                   "quote": f"{f.row_label} | {f.column_label} | {f.raw_text}", "provenance": doc.provenance if doc else None}]})

    # ---- consumer intelligence
    consumer = None
    co = db.query(CICompany).filter_by(workspace_id=workspace_id, decision_id=decision_id).order_by(CICompany.id).first()
    if co is not None:
        from consumer_intel.discovery import report as CR

        rep = CR.build(db, co)
        consumer = {"data_status": rep["data_status"], "run": rep["run"], "method": rep["method"]}
        s = rep["sections"]
        cn = 0

        def add(kind, text, cls, sources, extra=None):
            nonlocal cn
            cn += 1
            items.append({"id": f"C{cn}", "origin": "consumer_intelligence", "kind": kind, "module": "consumer",
                          "text": text, "classification": cls, "verification": "unverified",
                          "attributes": {"data_status": rep["data_status"], **(extra or {})}, "sources": sources})

        tot = s["6_total_reviews"]
        add("consumer_sample", f"{tot['unique_records']} unique public consumer records collected "
                               f"({tot['independent_authors']} independent authors; {tot['duplicates_linked']} duplicates "
                               f"linked; platforms: {s['7_volume_by_platform']}); synthetic records: {tot['synthetic_records']}.",
            "analyst_calculation", [{"title": "Consumer Intelligence Report", "location": "§6–7"}])
        se = s["10_sentiment"]
        add("consumer_sentiment", f"Rule-based sentiment of the public sample: {se['counts']} (net sentiment "
                                  f"{se['net_sentiment']}); platform ratings: {se['ratings']['count']} ratings, average "
                                  f"{se['ratings']['average'] or 'n/a'}.", "analyst_interpretation",
            [{"title": "Consumer Intelligence Report", "location": "§10"}])
        for th in s["12_negative_themes"][:5]:
            add("consumer_complaint_theme", f"Complaint theme '{th['theme']}': {th['negative']} negative of {th['records']} "
                                            f"records mentioning it ({th['independent_authors']} authors; platforms "
                                            f"{th['platforms']}).", "analyst_interpretation",
                [{"title": f"{e['platform']} record", "location": e.get("date"), "quote": e["text"][:300],
                  "url": e.get("url") or e.get("source_url")} for e in th["examples_negative"][:2]], {"theme": th["theme"]})
        for th in s["11_positive_themes"][:4]:
            add("consumer_praise_theme", f"Praise theme '{th['theme']}': {th['positive']} positive of {th['records']} "
                                         f"records mentioning it ({th['independent_authors']} authors).",
                "analyst_interpretation",
                [{"title": f"{e['platform']} record", "location": e.get("date"), "quote": e["text"][:300],
                  "url": e.get("url") or e.get("source_url")} for e in th["examples_positive"][:2]], {"theme": th["theme"]})
        rp = s["17_repeat_purchase"]
        add("consumer_repeat", f"Repeat-purchase mentions: {rp['repurchase']['items']}; switching/stopping mentions: "
                               f"{rp['switching_away']['items']}.", "analyst_interpretation",
            [{"title": "Consumer Intelligence Report", "location": "§17"}])
        pm = s["16_purchase_motivations"]
        add("consumer_motivation", f"Purchase-intent mentions: {pm['purchase_intent']['items']}; praise records: "
                                   f"{pm['praise']['items']}.", "analyst_interpretation",
            [{"title": "Consumer Intelligence Report", "location": "§16"}])
        for name, v in s["19_competitor_comparisons"]["competitor_listing_reviews"].items():
            add("consumer_competitor", f"Reviews collected from {name}'s listing: {v['records']} (sentiment {v['sentiment']}, "
                                       f"average rating {v['average_rating'] or 'n/a'}).", "analyst_interpretation",
                [{"title": f"{name} listing", "location": "§19"}], {"competitor": name})
        for e in (s["20_verbatims"]["positive"][:3] + s["20_verbatims"]["negative"][:3]):
            add("consumer_verbatim", f"\"{e['text'][:300]}\"", "third_party_claim",
                [{"title": f"{e['platform']} ({e['collection_method']}, {e['verification']})", "location": e.get("date"),
                  "quote": e["text"][:300], "url": e.get("url") or e.get("source_url")}], {"sentiment": e["sentiment"]})
        for i in s["24_investment_implications"] + s["23_product_positioning_implications"]:
            add("consumer_implication", i["text"], "analyst_interpretation",
                [{"title": "Consumer Intelligence Report", "location": "§23–24", "quote": i["basis"]}])
        for lim in s["25_limitations"]:
            add("consumer_limitation", lim, "unavailable" if "not" in lim.lower() else "analyst_interpretation",
                [{"title": "Consumer Intelligence Report", "location": "§25"}])

    # ---- information requests (completeness engine)
    requests = []
    a = COV.latest_assessment(db, workspace_id, decision_id)
    if a is not None:
        for qn, r in enumerate(COV.information_requests(db, a), 1):
            requests.append({"id": f"Q{qn}", "origin": "coverage", "kind": "information_request", "module": "coverage",
                             "text": f"{r['question']} — {r['text']}", "classification": "unavailable",
                             "verification": "unverified", "attributes": {"priority": r.get("priority"),
                                                                          "status": r.get("status")}, "sources": []})
    items += requests

    # ---- deal record, financial engine, competitor and risk registers, consumer questions; then rule-derived
    # red-team challenges (T#) and top questions (P#) over everything above
    from reports.ic import challenge as CH, pack_extra as PX

    items += PX.build(db, decision_id)
    # sequential: the top questions rank the red-team challenges appended just before them
    for prefix, derive in (("T", CH.challenges), ("P", CH.top_questions)):
        for k, it in enumerate(derive(items), 1):
            items.append({"id": f"{prefix}{k}", "verification": "unverified", **it})

    # ---- diligence run (recommendation, gates)
    run = (db.query(DiligenceRun).filter_by(workspace_id=workspace_id, decision_id=decision_id, status="succeeded")
           .order_by(DiligenceRun.id.desc()).first())
    memo = None
    if run is not None:
        res = (db.query(DiligenceStageResult).filter_by(run_id=run.id, stage="memo")
               .order_by(DiligenceStageResult.seq.desc()).first())
        if res is not None and isinstance(res.output, dict) and res.output.get("memo"):
            m = res.output["memo"]
            memo = {"run": run.public_id, "recommendation": m.get("recommendation"),
                    "model_recommendation": m.get("model_recommendation"), "capped_by": m.get("recommendation_capped_by"),
                    "conviction": m.get("conviction"), "conditions": m.get("conditions"),
                    "open_questions": m.get("open_questions")}

    documents = []
    for doc in docs.values():
        v = (db.query(DocVersion).filter_by(document_id=doc.id).order_by(DocVersion.version_no.desc()).first())
        documents.append({"filename": doc.filename, "provenance": doc.provenance, "version": v.version_no if v else None,
                          "status": v.status if v else None, "excluded": doc.id in gone})
    pack = {"deal": {"id": decision_id, "title": d.title if d else None, "company": subj.name if subj else None},
            "documents": sorted(documents, key=lambda x: x["filename"]), "items": items, "memo": memo,
            "consumer": consumer, "counts": {"evidence_store": n, "financial_facts": fn,
                                             "consumer": sum(1 for i in items if i["origin"] == "consumer_intelligence"),
                                             "information_requests": len(requests),
                                             **PX.summary_counts([i for i in items if i["id"][0] in "DKRXUTP"])}}
    pack["sha256"] = hashlib.sha256(json.dumps(pack, sort_keys=True, default=str).encode()).hexdigest()
    return pack
