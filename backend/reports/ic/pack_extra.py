"""Evidence-pack items from the deal workspace, the financial engine, the competitor register, market sizing and
consumer-evidence questions.

Ids: D# (deal record), K# (engine calculations, including market sizing), R# (competitor register), X# (risk
register), U# (consumer questions). Every item keeps its classification and its source (fact cells, model version, register entry, quote).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from db import models as m

# engine metric -> IC metric name used by the section selectors
METRIC_ALIASES = {"cm1_pct": "gross_margin", "cm2_pct": "contribution_margin", "cac": "cac", "aov": "aov",
                  "repeat_customer_rate": "repeat_rate", "contribution_per_order": "contribution_per_order",
                  "cac_payback_months": "cac_payback_months", "ltv_to_cac_observed": "ltv_to_cac"}
SKIP_TABLE_METRICS = ("cumulative_contribution_curve", "tam_by_segment", "cap_table", "pre_round_ownership")


def _fmt(v) -> str:
    if v is None:
        return "unavailable"
    if isinstance(v, (int, float, Decimal)) or (isinstance(v, str) and v.replace(".", "", 1).lstrip("-").isdigit()):
        d = Decimal(str(v))
        q = d.quantize(Decimal("0.0001")) if abs(d) < 100 else d.quantize(Decimal("1"))
        return format(q.normalize(), "f") if q == q.to_integral() else format(q, "f")
    return str(v)


def _calc_text(c: dict) -> str:
    v = c.get("value")
    if isinstance(v, (list, dict)):
        body = _table_text(c["metric"], v)
    else:
        unit = c.get("unit")
        body = f"{_fmt(v)}{' ' + c['currency'] if c.get('currency') and unit == 'currency' else ''}" \
               f"{' (ratio)' if unit == 'ratio' else ''}{' months' if unit == 'months' else ''}" \
               f"{'x' if unit == 'multiple' else ''}"
    status = c["validation"]["status"]
    tail = f" [{status}: {'; '.join(c['validation']['issues'])[:300]}]" if status != "valid" else ""
    return f"{c['metric']}{' ' + c['period'] if c.get('period') else ''} computed = {body}; formula: " \
           f"{c['formula']}{tail}"


def _table_text(metric: str, v) -> str:
    if metric == "exit_scenarios":
        return "; ".join(f"{r['scenario']}: exit {_fmt(r['exit_value'])}, proceeds {_fmt(r['proceeds'])}, MOIC "
                         f"{_fmt(r['moic'])}x, IRR {_fmt(r['irr'])}" for r in v)
    if metric == "exit_waterfall":
        return f"net proceeds {_fmt(v.get('net_proceeds'))}; by holder " + \
               ", ".join(f"{k} {_fmt(x)}" for k, x in (v.get("by_holder") or {}).items())
    if metric == "post_round_ownership" and isinstance(v, dict):
        return ", ".join(f"{k} {_fmt(Decimal(str(x)) * 100)}%" for k, x in v.items())
    if metric in ("claimed_tam_vs_bottom_up", "claimed_sam_vs_bottom_up"):
        return f"claimed {_fmt(v.get('claimed'))} vs bottom-up {_fmt(v.get('bottom_up'))} (ratio {_fmt(v.get('ratio'))})"
    if metric == "gross_to_net_bridge":
        return f"{v.get('top_line')} {_fmt(v.get('gross'))} - deductions = {_fmt(v.get('computed_net'))} vs reported " \
               f"{_fmt(v.get('reported_net'))} (unexplained {_fmt(v.get('unexplained'))})"
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_fmt(x) if not isinstance(x, (dict, list)) else '…'}" for k, x in list(v.items())[:8])
    return f"{len(v)} rows"


def _projection_text(c: dict) -> str:
    """One line per projection table: the horizon's end state and the cash trough, from the engine's rows."""
    rows = c.get("value") or []
    scen = c["metric"].split(":", 1)[1]
    if not rows:
        return f"Projection ({scen} scenario): no rows"
    last = rows[-1]
    low = min(rows, key=lambda r: Decimal(str(r["cash"])))
    cur = f" {c['currency']}" if c.get("currency") else ""
    return (f"Projection ({scen} scenario, {len(rows)} months): month {last['month']} revenue {_fmt(last['revenue'])}{cur}, "
            f"EBITDA {_fmt(last['ebitda'])}{cur}, cash {_fmt(last['cash'])}{cur}; lowest cash {_fmt(low['cash'])}{cur} in "
            f"month {low['month']}; formula: {c['formula']}")


def _inputs(c: dict) -> list[dict]:
    """The calculation's inputs as recorded by the engine: name, value and where the value came from."""
    out = []
    for i in c.get("inputs") or []:
        s = i.get("source") or {}
        v = i.get("value")
        shown = "(table)" if isinstance(v, (dict, list)) else str(v) if isinstance(v, (str, int)) else _fmt(v)
        out.append({"name": i.get("name"), "value": shown,     # as entered (0.04 stays 0.04)
                    "source": s.get("document") and f"{s.get('document')} {s.get('location') or ''}".strip()
                    or s.get("source") or s.get("note") or s.get("type")})
    return out


def _calc_sources(c: dict) -> list[dict]:
    out = []
    for i in c.get("inputs") or []:
        s = i.get("source") or {}
        if s.get("type") == "fin_fact":
            out.append({"title": s.get("document"), "location": s.get("location"),
                        "quote": f"{i['name']} = {_fmt(i.get('value'))}", "provenance": "record"})
        elif s.get("source") or s.get("note"):
            out.append({"title": s.get("source") or s.get("note"), "location": s.get("basis") or s.get("type"),
                        "quote": f"{i['name']} = {_fmt(i.get('value'))}"})
    return out[:4]


def _latest_runs(db, decision_id: int) -> list[m.FinCalcRun]:
    runs = []
    fa = (db.query(m.FinCalcRun).filter_by(decision_id=decision_id, kind="fact_analysis")
          .order_by(m.FinCalcRun.id.desc()).first())
    if fa:
        runs.append(fa)
    latest_models = {}
    for mm in db.query(m.FinModel).filter_by(decision_id=decision_id).order_by(m.FinModel.version_no):
        latest_models[(mm.kind, mm.name)] = mm
    for mm in latest_models.values():
        r = db.query(m.FinCalcRun).filter_by(model_id=mm.id).order_by(m.FinCalcRun.id.desc()).first()
        if r:
            runs.append(r)
    return runs


def build(db, decision_id: int) -> list[dict]:
    items: list[dict] = []
    counters: dict[str, int] = {}

    def add(prefix, **kw):
        counters[prefix] = counters.get(prefix, 0) + 1
        items.append({"id": f"{prefix}{counters[prefix]}", "verification": "unverified", "attributes": {}, **kw})

    # ---- deal record
    p = db.query(m.DealProfile).filter_by(decision_id=decision_id).first()
    if p is not None:
        fields = [("company_name", p.company_name), ("sector", p.sector), ("sub_sector", p.sub_sector),
                  ("business_model", p.business_model), ("country", p.country), ("founded_year", p.founded_year),
                  ("description", p.description)]
        txt = "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in fields if v not in (None, ""))
        if txt:
            add("D", origin="deal_record", kind="profile", module="company", key="deal_profile", text=txt,
                classification="management_claim",
                sources=[{"title": "Deal record (analyst-entered)", "location": f"profile v{p.version_no}"}])
        for metric, val in (("round_size", p.round_size), ("pre_money_valuation", p.pre_money_valuation),
                            ("proposed_cheque", p.proposed_cheque), ("target_ownership_pct", p.target_ownership_pct)):
            if val is not None:
                add("D", origin="deal_record", kind="figure", module="valuation", metric=metric,
                    key=f"deal_{metric}", value=_fmt(val), currency=p.currency,
                    text=f"{metric.replace('_', ' ')} ({p.round_name or 'round'}, {p.instrument or 'instrument n/a'}): "
                         f"{_fmt(val)} {p.currency or ''} as recorded in the deal record",
                    classification="management_claim",
                    sources=[{"title": "Deal record (analyst-entered round terms)", "location": f"profile v{p.version_no}"}])

    # ---- financial engine calculations
    for run in _latest_runs(db, decision_id):
        model = db.get(m.FinModel, run.model_id) if run.model_id else None
        for c in (db.query(m.FinCalculation).filter_by(run_id=run.id).order_by(m.FinCalculation.id)):
            d = c.result
            if d["validation"]["status"] == "unavailable" or any(d["metric"].startswith(s) for s in SKIP_TABLE_METRICS):
                continue
            section = c.section
            projection = d["metric"].startswith("projection:")
            module = {"unit_economics": "financial", "revenue_quality": "financial", "statement_checks": "financial",
                      "cash": "financial", "working_capital": "financial", "market": "market",
                      "returns": "valuation", "round": "valuation", "waterfall": "valuation",
                      "scenarios": "projections", "cohorts": "financial"}.get(section, "financial")
            kind = "market_size" if section == "market" and d["metric"] in ("tam_bottom_up", "sam", "som",
                                                                             "tam_top_down") else "metric"
            metric = "projection_summary:" + d["metric"].split(":", 1)[1] if projection else d["metric"]
            add("K", origin="calculation", kind="projection" if projection else kind, module=module,
                metric=METRIC_ALIASES.get(metric, metric), key=f"calc_{metric}",
                period=d.get("period"), value=_fmt(d["value"]) if not isinstance(d["value"], (dict, list)) else None,
                unit=d.get("unit"), currency=d.get("currency"),
                text=_projection_text(d) if projection else _calc_text(d),
                classification="analyst_calculation",
                attributes={"calc_id": c.public_id, "formula_version": d.get("formula_version"),
                            "engine_version": d.get("engine_version"), "status": d["validation"]["status"],
                            "model": f"{model.kind}/{model.name} v{model.version_no}" if model else "fact analysis",
                            "formula": d.get("formula"), "inputs": _inputs(d), "assumptions": d.get("assumptions") or [],
                            **({"scenario": d["metric"].split(":", 1)[1]} if ":" in d["metric"] else {})},
                sources=_calc_sources(d) or [{"title": "Apex financial engine", "location":
                                              f"{model.kind}/{model.name} v{model.version_no}" if model else "fact analysis"}])

    # ---- competitor register
    for c in (db.query(m.MarketCompetitor).filter_by(decision_id=decision_id, active=True)
              .order_by(m.MarketCompetitor.is_direct.desc(), m.MarketCompetitor.name)):
        bits = [x for x in (c.category, c.price_tier and f"{c.price_tier} price tier",
                            c.channels and "channels: " + ", ".join(c.channels),
                            c.total_funding is not None and f"disclosed funding {_fmt(c.total_funding)} {c.currency}",
                            c.positioning) if x]
        cls = {"verified": "verified_fact", "third_party": "third_party_claim", "public_record": "third_party_claim",
               "management_claim": "management_claim"}.get(c.basis, "analyst_interpretation")
        add("R", origin="competitor_register", kind="competitor", module="competition", key=f"competitor_{c.name_key}",
            subject=c.name, text=f"{c.name} ({'direct' if c.is_direct else 'indirect'}): {'; '.join(bits) or 'no detail'}",
            classification=cls,
            sources=[{"title": s.get("filename") or s.get("url") or "analyst note", "location": s.get("type"),
                      "quote": (s.get("quote") or s.get("text") or "")[:300], "url": s.get("url")}
                     for s in (c.sources or [])[:3]] or [{"title": "Competitor register", "location": "no source recorded"}])

    # ---- risk register (analyst-owned; rule suggestions are not included until adopted)
    from deals.risks import SCORE
    risks = db.query(m.DealRisk).filter(m.DealRisk.decision_id == decision_id, m.DealRisk.status != "closed").all()
    for r in sorted(risks, key=lambda r: (-(SCORE[r.likelihood] * SCORE[r.impact]), r.id)):
        add("X", origin="risk_register", kind="risk", module="risk", key=f"risk_{r.risk_key}",
            text=f"{r.title} ({r.category}; likelihood {r.likelihood}, impact {r.impact}; status {r.status})"
                 f"{': ' + r.description.rstrip('. ') if r.description else ''}"
                 f"{'. Mitigation: ' + r.mitigation if r.mitigation else '. No mitigation recorded'}",
            classification="analyst_interpretation",
            attributes={"title": r.title, "category": r.category, "likelihood": r.likelihood, "impact": r.impact,
                        "status": r.status, "mitigation": r.mitigation, "origin": r.origin, "risk_id": r.public_id},
            sources=[{"title": "Risk register", "location": f"{r.origin} v{r.version_no}",
                      "quote": "; ".join(f"{e.get('type')} {e.get('metric') or e.get('key') or ''}".strip()
                                         for e in (r.evidence or [])[:3])}])

    # ---- consumer evidence questions
    co = db.query(m.CICompany).filter_by(decision_id=decision_id).order_by(m.CICompany.id).first()
    if co is not None:
        from consumer_intel import analysis as A
        ins = A.insights(db, co)
        for q in ins.get("questions") or []:
            if not q["supporting_items"]:
                continue
            add("U", origin="consumer_questions", kind="consumer_question", module="consumer", key=f"cq_{q['key']}",
                text=f"{q['question']} {q['supporting_items']} of {q['sample_size']} analysed items "
                     f"({q['independent_evidence_units']} independent evidence units, {q['independent_authors']} "
                     f"authors; sources {q['source_mix']}); support: {q['support']}"
                     f"{'; limits: ' + '; '.join(q['limits']) if q['limits'] else ''}",
                classification="analyst_interpretation",
                sources=[{"title": f"{e.get('platform')} item", "location": e.get("published_at"),
                          "quote": (e.get("text") or "")[:300], "url": e.get("url")} for e in q["examples"][:2]])
    return items


def summary_counts(items: list[dict]) -> Optional[dict]:
    out: dict[str, int] = {}
    for i in items:
        out[i["origin"]] = out.get(i["origin"], 0) + 1
    return out
