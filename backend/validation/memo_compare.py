"""Compare an Apex IC report with the original investment memo of a completed deal.

Input 1: the IC report's evidence pack (``ICReport.pack``) and its rules-based recommendation, read from the local
database. Input 2: a structured extraction of the original memo, filled in by an analyst from the sanitised memo
(template: docs/validation/memo_extraction_template.yaml). Nothing here calls a model or the network, and nothing is
inferred about the memo: every memo value comes from the extraction file.

Output: a structured comparison (dict, and Markdown via ``render``) per dimension:
  financial metrics (value agreement within a tolerance), recommendation, thesis and counter-thesis, risks,
  diligence questions, market sizing, competitors, consumer insights; plus Apex-only findings, unsupported
  claims and information Apex could not establish. Text dimensions are matched on analyst-supplied keywords, so a
  match means "Apex raised the same point", not "Apex reasoned the same way"; the report leaves a column for the
  analyst's judgement.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

VERSION = "memo-compare-1"
DEFAULT_TOLERANCE = Decimal("0.02")        # 2% relative difference counts as agreement

# memo metric names -> Apex metric names (the engine's vocabulary); extend per deal if needed
ALIASES = {
    "revenue": "net_revenue", "net_sales": "net_revenue", "nr": "net_revenue", "gmv": "gmv",
    "gross_margin": "gross_margin_pct", "gm": "gross_margin_pct", "gm_pct": "gross_margin_pct",
    "cm1": "cm1_pct", "cm2": "cm2_pct", "cm3": "cm3_pct", "contribution_margin": "cm3_pct",
    "burn": "net_burn_monthly", "monthly_burn": "net_burn_monthly", "runway": "runway_months",
    "cac": "cac", "aov": "aov", "ltv_cac": "ltv_to_cac", "repeat_rate": "repeat_rate",
    "ebitda": "ebitda", "cash": "cash", "tam": "tam_bottom_up", "sam": "sam_bottom_up", "som": "som",
}
TEXT_KINDS = {
    "thesis": ("thesis_pillar", "rationale", "finding"),
    "counter_thesis": ("objection", "risk", "contradiction"),
    "risks": ("risk", "objection", "contradiction", "consumer_complaint_theme"),
    "diligence_questions": ("top_question", "information_request", "consumer_question", "gap"),
    "consumer_insights": ("consumer_praise_theme", "consumer_complaint_theme", "consumer_motivation",
                          "consumer_repeat", "consumer_competitor", "consumer_implication", "consumer_question",
                          "consumer_sentiment"),
}


def _dec(v) -> Optional[Decimal]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _period_key(p: Optional[str]) -> str:
    """Comparable period: 'as at 2025-09-30' -> '2025-09'; 'FY2025'/'FY25' -> 'FY2025'; '2025-09' unchanged."""
    if not p:
        return ""
    s = str(p).strip().lower().replace("as at ", "")
    m = re.match(r"^(\d{4})-(\d{2})(-\d{2})?$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = re.match(r"^fy\s*'?(\d{2}|\d{4})$", s)
    if m:
        y = m.group(1)
        return f"FY{'20' + y if len(y) == 2 else y}"
    return s.upper()


def _metric(name: str) -> str:
    n = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")
    return ALIASES.get(n, n)


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def _match_text(entry, items: list[dict]) -> list[str]:
    """Pack item ids whose text contains every keyword group of the memo entry. Keywords come from the
    extraction ('keywords': ['runway', 'months']); a keyword may list alternatives with '|'."""
    if isinstance(entry, str):
        entry = {"text": entry}
    kws = entry.get("keywords") or [w for w in _words(entry.get("text", "")) if len(w) > 4][:4]
    hits = []
    for it in items:
        words = _words(it.get("text", "") + " " + str((it.get("attributes") or {}).get("title", "")))
        text = (it.get("text") or "").lower()
        if all(any((alt.lower() in words) or (" " in alt and alt.lower() in text) for alt in str(k).split("|"))
               for k in kws):
            hits.append(it["id"])
    return hits


def _text_dimension(memo_entries: Iterable, items: list[dict], kinds: tuple[str, ...]) -> dict:
    pool = [i for i in items if i.get("kind") in kinds]
    rows, matched_ids = [], set()
    for e in memo_entries or []:
        e = {"text": e} if isinstance(e, str) else dict(e)
        hits = _match_text(e, pool)
        matched_ids.update(hits)
        rows.append({"memo": e.get("text") or e.get("title"), "keywords": e.get("keywords"),
                     "status": "raised_by_apex" if hits else "missed_by_apex", "apex_items": hits[:6],
                     "analyst_judgement": None})
    apex_only = [{"id": i["id"], "kind": i["kind"], "text": (i.get("text") or "")[:240]}
                 for i in pool if i["id"] not in matched_ids]
    n = len(rows)
    return {"rows": rows, "memo_items": n, "raised_by_apex": sum(r["status"] == "raised_by_apex" for r in rows),
            "coverage": None if n == 0 else round(sum(r["status"] == "raised_by_apex" for r in rows) / n, 3),
            "apex_only": apex_only}


def _financials(memo_metrics: list[dict], items: list[dict], tol: Decimal) -> dict:
    calcs = [i for i in items if i.get("origin") in ("calculation", "financial_fact") or i.get("kind") == "figure"]
    rows = []
    for mm in memo_metrics or []:
        metric, period = _metric(mm["metric"]), _period_key(mm.get("period"))
        memo_v = _dec(mm.get("value"))
        cands = [c for c in calcs if _metric(c.get("metric") or "") == metric]
        same_p = [c for c in cands if _period_key(c.get("period")) == period] if period else cands
        pick = (same_p or [])[-1:] or []
        row = {"metric": mm["metric"], "apex_metric": metric, "period": mm.get("period"), "memo_value": mm.get("value"),
               "memo_source": mm.get("source"), "unit": mm.get("unit"), "analyst_judgement": None}
        if not cands:
            row.update(status="not_computed_by_apex", apex_value=None, apex_item=None)
        elif not pick:
            row.update(status="period_not_available", apex_value=None, apex_item=None,
                       apex_periods=sorted({str(c.get("period")) for c in cands})[:12])
        else:
            c = pick[0]
            av = _dec(c.get("value"))
            row.update(apex_value=c.get("value"), apex_item=c["id"], apex_classification=c.get("classification"),
                       apex_status=(c.get("attributes") or {}).get("status"))
            if memo_v is None or av is None:
                row["status"] = "not_comparable"
            else:
                scale = Decimal(str(mm.get("scale_to_apex", 1)))   # e.g. memo in lakh, Apex in units: 100000
                mv = memo_v * scale
                diff = (av - mv) / abs(mv) if mv != 0 else (Decimal(0) if av == 0 else Decimal(1))
                row["relative_difference"] = str(diff.quantize(Decimal("0.0001")))
                row["status"] = "agrees" if abs(diff) <= tol else "differs"
        rows.append(row)
    n = len(rows)
    agree = sum(r["status"] == "agrees" for r in rows)
    return {"rows": rows, "memo_items": n, "agrees": agree,
            "differs": sum(r["status"] == "differs" for r in rows),
            "not_available": sum(r["status"] in ("not_computed_by_apex", "period_not_available", "not_comparable")
                                 for r in rows),
            "agreement_rate": None if n == 0 else round(agree / n, 3)}


def _market(memo_market: dict, items: list[dict], tol: Decimal) -> dict:
    out = {"rows": []}
    calc = {i.get("metric"): i for i in items if i.get("origin") == "calculation"}
    for k, apex_metric in (("tam", "tam_bottom_up"), ("sam", "sam_bottom_up"), ("som", "som")):
        m = (memo_market or {}).get(k)
        if not m:
            continue
        a = calc.get(apex_metric)
        mv = _dec(m.get("value") if isinstance(m, dict) else m)
        av = _dec(a.get("value")) if a else None
        row = {"measure": k.upper(), "memo_value": str(mv) if mv is not None else None,
               "memo_basis": m.get("basis") if isinstance(m, dict) else None,
               "apex_value": str(av) if av is not None else None, "apex_item": a["id"] if a else None,
               "analyst_judgement": None}
        if av is None or mv in (None, Decimal(0)):
            row["status"] = "not_available"
        else:
            row["ratio_memo_to_apex"] = str((mv / av).quantize(Decimal("0.01")))
            row["status"] = "agrees" if abs((av - mv) / mv) <= tol else "differs"
        out["rows"].append(row)
    claim = next((i for i in items if i.get("metric") in ("claimed_tam_vs_bottom_up", "claimed_sam_vs_bottom_up")), None)
    out["apex_claim_check"] = None if claim is None else {"item": claim["id"], "text": claim.get("text"),
                                                          "status": (claim.get("attributes") or {}).get("status")}
    return out


def _competitors(memo_names: list, items: list[dict]) -> dict:
    apex = [i for i in items if i.get("kind") == "competitor"]
    names = {re.sub(r"\s*\(.*?\)\s*", " ", (i.get("subject") or i.get("text") or "")).strip().lower(): i["id"]
             for i in apex}
    rows = []
    for n in memo_names or []:
        key = str(n).strip().lower()
        hit = next((iid for nm, iid in names.items() if key and (key in nm or nm in key)), None)
        rows.append({"competitor": n, "status": "in_apex_register" if hit else "missing_from_apex", "apex_item": hit})
    listed = {r["apex_item"] for r in rows if r["apex_item"]}
    return {"rows": rows, "memo_items": len(rows), "found": len(listed),
            "apex_only": [{"id": i["id"], "text": i.get("text")} for i in apex if i["id"] not in listed]}


def compare(pack: dict, recommendation: Optional[str], memo: dict,
            tolerance: Decimal = DEFAULT_TOLERANCE) -> dict[str, Any]:
    items = pack.get("items") or []
    unsupported = [{"id": i["id"], "kind": i.get("kind"), "text": (i.get("text") or "")[:240]}
                   for i in items if i.get("classification") == "management_claim"
                   and i.get("verification") in (None, "unverified") and i.get("kind") in ("figure", "metric",
                                                                                          "market_size", "claim")]
    unavailable = [{"id": i["id"], "kind": i.get("kind"), "text": (i.get("text") or "")[:240]}
                   for i in items if i.get("classification") == "unavailable" and i.get("kind") != "top_question"]
    memo_rec = (memo.get("recommendation") or "").strip() or None
    out = {
        "version": VERSION,
        "deal": memo.get("deal") or {},
        "tolerance": str(tolerance),
        "evidence_pack_sha256": pack.get("sha256"),
        "recommendation": {"memo": memo_rec, "apex": recommendation,
                           "status": None if not memo_rec else ("agrees" if memo_rec == recommendation else "differs"),
                           "memo_rationale": memo.get("recommendation_rationale"), "analyst_judgement": None},
        "financial_metrics": _financials(memo.get("financial_metrics") or [], items, tolerance),
        "thesis": _text_dimension(memo.get("thesis"), items, TEXT_KINDS["thesis"]),
        "counter_thesis": _text_dimension(memo.get("counter_thesis"), items, TEXT_KINDS["counter_thesis"]),
        "risks": _text_dimension(memo.get("risks"), items, TEXT_KINDS["risks"]),
        "diligence_questions": _text_dimension(memo.get("diligence_questions"), items,
                                               TEXT_KINDS["diligence_questions"]),
        "market": _market(memo.get("market") or {}, items, tolerance),
        "competitors": _competitors(memo.get("competitors") or [], items),
        "consumer_insights": _text_dimension(memo.get("consumer_insights"), items, TEXT_KINDS["consumer_insights"]),
        "unsupported_claims_in_apex": unsupported,
        "information_apex_could_not_establish": unavailable,
    }
    out["summary"] = {
        "financial_agreement_rate": out["financial_metrics"]["agreement_rate"],
        "risk_coverage": out["risks"]["coverage"],
        "question_coverage": out["diligence_questions"]["coverage"],
        "thesis_coverage": out["thesis"]["coverage"],
        "counter_thesis_coverage": out["counter_thesis"]["coverage"],
        "consumer_coverage": out["consumer_insights"]["coverage"],
        "competitors_found": f"{out['competitors']['found']}/{out['competitors']['memo_items']}",
        "recommendation": out["recommendation"]["status"],
        "apex_only_risks": len(out["risks"]["apex_only"]),
        "unsupported_claims": len(unsupported),
        "unavailable_items": len(unavailable),
    }
    return out


def _pct(v):
    return "n/a" if v is None else f"{v * 100:.0f}%"


def render(c: dict) -> str:
    d, s = c["deal"], c["summary"]
    L = [f"# Real-deal validation: {d.get('name', 'unnamed deal')}", "",
         f"Comparison `{c['version']}` · evidence pack `{(c.get('evidence_pack_sha256') or '')[:12]}` · "
         f"tolerance {Decimal(c['tolerance']) * 100:.0f}% · memo dated {d.get('memo_date', 'n/a')} · "
         f"authorisation {d.get('authorisation_ref', 'NOT RECORDED')} · sanitised: {d.get('sanitised', 'NOT RECORDED')}",
         "", "Matches on text dimensions mean Apex raised the same point (keyword match), not that it reasoned the "
         "same way. Fill the *Analyst judgement* column before drawing conclusions.", "",
         "## Summary", "", "| Dimension | Result |", "|---|---|",
         f"| Recommendation | memo `{c['recommendation']['memo']}` vs Apex `{c['recommendation']['apex']}`: "
         f"{c['recommendation']['status'] or 'n/a'} |",
         f"| Financial metrics agreeing | {_pct(s['financial_agreement_rate'])} "
         f"({c['financial_metrics']['agrees']}/{c['financial_metrics']['memo_items']}; "
         f"{c['financial_metrics']['differs']} differ, {c['financial_metrics']['not_available']} not available) |",
         f"| Thesis points raised | {_pct(s['thesis_coverage'])} |",
         f"| Counter-thesis points raised | {_pct(s['counter_thesis_coverage'])} |",
         f"| Memo risks raised | {_pct(s['risk_coverage'])} (Apex-only risks: {s['apex_only_risks']}) |",
         f"| Memo diligence questions raised | {_pct(s['question_coverage'])} |",
         f"| Competitors in Apex register | {s['competitors_found']} |",
         f"| Consumer insights raised | {_pct(s['consumer_coverage'])} |",
         f"| Unsupported claims in Apex | {s['unsupported_claims']} |",
         f"| Items Apex could not establish | {s['unavailable_items']} |", ""]
    fm = c["financial_metrics"]["rows"]
    if fm:
        L += ["## Financial metrics", "", "| Metric | Period | Memo | Apex | Rel. diff | Status | Apex item | Analyst judgement |",
              "|---|---|---|---|---|---|---|---|"]
        L += [f"| {r['metric']} | {r.get('period') or ''} | {r['memo_value']} | {r.get('apex_value') or '—'} | "
              f"{r.get('relative_difference', '—')} | {r['status']} | {r.get('apex_item') or '—'} | |" for r in fm]
        L.append("")
    for key, title in (("thesis", "Thesis"), ("counter_thesis", "Counter-thesis"), ("risks", "Risks"),
                       ("diligence_questions", "Diligence questions"), ("consumer_insights", "Consumer insights")):
        dim = c[key]
        if not dim["rows"] and not dim["apex_only"]:
            continue
        L += [f"## {title}", "", "| Memo point | Status | Apex items | Analyst judgement |", "|---|---|---|---|"]
        L += [f"| {r['memo']} | {r['status']} | {', '.join(r['apex_items']) or '—'} | |" for r in dim["rows"]]
        if dim["apex_only"]:
            L += ["", f"Raised by Apex but not in the memo ({len(dim['apex_only'])}): judge each as a valid "
                  "additional finding or noise.", ""]
            L += [f"- [{a['id']}] {a['text']}" for a in dim["apex_only"][:20]]
        L.append("")
    mk = c["market"]
    if mk["rows"] or mk.get("apex_claim_check"):
        L += ["## Market sizing", "", "| Measure | Memo | Memo basis | Apex bottom-up | Memo / Apex | Status |",
              "|---|---|---|---|---|---|"]
        L += [f"| {r['measure']} | {r['memo_value']} | {r.get('memo_basis') or ''} | {r.get('apex_value') or '—'} | "
              f"{r.get('ratio_memo_to_apex', '—')} | {r['status']} |" for r in mk["rows"]]
        if mk.get("apex_claim_check"):
            L += ["", f"Apex claim check [{mk['apex_claim_check']['item']}]: {mk['apex_claim_check']['text']}"]
        L.append("")
    co = c["competitors"]
    if co["rows"] or co["apex_only"]:
        L += ["## Competitors", ""] + [f"- {r['competitor']}: {r['status']}" for r in co["rows"]]
        L += [f"- (Apex only) [{a['id']}] {a['text']}" for a in co["apex_only"]]
        L.append("")
    L += ["## Unsupported claims in the Apex report", ""] + \
         ([f"- [{u['id']}] {u['text']}" for u in c["unsupported_claims_in_apex"][:30]] or ["None."]) + [""]
    L += ["## Information Apex could not establish", ""] + \
         ([f"- [{u['id']}] {u['text']}" for u in c["information_apex_could_not_establish"][:40]] or ["None."]) + [""]
    return "\n".join(L)
