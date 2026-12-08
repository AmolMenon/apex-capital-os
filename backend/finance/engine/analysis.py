"""Financial analysis from ingested facts: statement checks, revenue quality, unit economics, working capital and cash.

Inputs are the current normalised fin_facts of a deal (reported values with sheet!cell provenance). Every result is
a Calc whose inputs cite the facts used. Rules:
- Only historical (not forward-looking) facts are analysed; projections are reported separately as management
  projections.
- When two facts give different values for the same line item, period and scope, the line is CONFLICTED: it is not
  used, the conflict is reported, and anything depending on it is unavailable. Nothing is averaged or picked.
- Entity scope: consolidated facts are preferred over standalone; facts with an unresolved or conflicting scope are
  used only when no consolidated/standalone fact exists, with a warning.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from finance.engine import cash as CASH
from finance.engine import revenue_quality as RQ
from finance.engine import unit_economics as UE
from finance.engine.core import Calc, Input, unavailable

SCOPE_ORDER = {"consolidated": 0, "standalone": 1, "unspecified": 2, "conflict": 3}
MARKETING = ("marketing", "performance_marketing", "brand_marketing", "platform_ads")


@dataclass
class PeriodData:
    key: tuple
    label: str
    type: str
    start: Optional[date]
    end: Optional[date]
    lines: dict = field(default_factory=dict)           # line_item -> (Decimal, source)
    conflicts: dict = field(default_factory=dict)       # line_item -> [values with sources]
    scopes: set = field(default_factory=set)
    currency: Optional[str] = None
    channels: dict = field(default_factory=dict)        # channel -> (Decimal, source) for net revenue


def _label(f) -> str:
    if f.period_type == "FY" and f.fiscal_year:
        return f"FY{f.fiscal_year}"
    if f.period_type == "FM" and f.period_start:
        return f.period_start.strftime("%Y-%m")
    if f.period_type == "POINT" and f.period_end:
        return f"as at {f.period_end.isoformat()}"
    if f.period_start and f.period_end:
        return f"{f.period_type} {f.period_start.isoformat()} to {f.period_end.isoformat()}"
    return f.period_type or "unknown period"


def _source(f, doc_names: dict) -> dict:
    return {"type": "fin_fact", "id": f.public_id, "document": doc_names.get(f.document_id),
            "location": f.cell_ref if "!" in (f.cell_ref or "") else f"{f.sheet}!{f.cell_ref}", "label": f.row_label, "column": f.column_label,
            "audit_status": f.audit_status, "scope": f.entity_scope}


def build_periods(facts, doc_names: dict) -> tuple[dict[tuple, PeriodData], list[dict]]:
    """Group facts by period; resolve scope preference; detect conflicts. Returns (periods, projections)."""
    candidates: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    channel_cands: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    periods: dict[tuple, PeriodData] = {}
    projections = []
    for f in facts:
        if f.status != "normalised" or f.line_item is None or f.value_normalised is None:
            continue
        if f.forward_looking:
            projections.append({"line_item": f.line_item, "period": _label(f), "value": f.value_normalised,
                                "source": _source(f, doc_names)})
            continue
        key = (f.period_type, f.period_start, f.period_end)
        p = periods.setdefault(key, PeriodData(key, _label(f), f.period_type, f.period_start, f.period_end))
        if f.currency and p.currency is None:
            p.currency = f.currency
        if f.dimension_value:
            if f.line_item == "net_revenue" and (f.dimension_kind or "") in ("channel", ""):
                channel_cands[key][f.dimension_value].append(f)
            continue
        candidates[key][f.line_item].append(f)
    for key, items in candidates.items():
        p = periods[key]
        for li, fs in items.items():
            best_rank = min(SCOPE_ORDER.get(f.entity_scope, 9) for f in fs)
            chosen = [f for f in fs if SCOPE_ORDER.get(f.entity_scope, 9) == best_rank]
            values = {f.value_normalised for f in chosen}
            p.scopes.add(chosen[0].entity_scope)
            if len(values) > 1:
                p.conflicts[li] = [{"value": f.value_normalised, "source": _source(f, doc_names)} for f in chosen]
            else:
                p.lines[li] = (chosen[0].value_normalised, _source(chosen[0], doc_names))
    for key, chans in channel_cands.items():
        for ch, fs in chans.items():
            if len({f.value_normalised for f in fs}) == 1:
                periods[key].channels[ch] = (fs[0].value_normalised, _source(fs[0], doc_names))
    return periods, projections


def _dep(p: PeriodData, metric: str, unit: str, formula: str, *needed) -> Optional[Calc]:
    """Unavailable calc if any needed line is conflicted or missing; else None."""
    conflicted = [n for n in needed if n in p.conflicts]
    if conflicted:
        return unavailable(metric, unit, formula, f"conflicting reported values for {', '.join(conflicted)} in "
                           f"{p.label}", period=p.label)
    missing = [n for n in needed if n not in p.lines]
    if missing:
        return unavailable(metric, unit, formula, f"{', '.join(missing)} not reported for {p.label}", period=p.label)
    return None


def _v(p, li):
    return p.lines[li][0] if li in p.lines else None


def _src(p, *names):
    return {n: p.lines[n][1] for n in names if n in p.lines}


def statement_checks(p: PeriodData, defn: UE.CMDefinition) -> list[Calc]:
    out = []
    if "gross_profit" in p.lines:
        dep = _dep(p, "gross_profit_tie_out", "currency", "net_revenue - cogs vs reported gross profit",
                   "net_revenue", "cogs")
        if dep:
            out.append(dep)
        else:
            computed = _v(p, "net_revenue") - abs(_v(p, "cogs"))
            diff = _v(p, "gross_profit") - computed
            c = Calc("gross_profit_tie_out", {"reported": _v(p, "gross_profit"), "computed": computed,
                                              "difference": diff}, "table", "reported gross profit - (net revenue - COGS)",
                     [Input(n, _v(p, n), p.lines[n][1]) for n in ("gross_profit", "net_revenue", "cogs")], period=p.label,
                     currency=p.currency)
            if abs(diff) > abs(computed) * Decimal("0.005") + 1:
                c.status = "warning"
                c.issues.append(f"reported gross profit differs from net revenue - COGS by {diff}")
            out.append(c)
    margins = {c.metric: c for c in UE.contribution_margins(p.lines, defn, p.label, p.currency)}
    for reported, level in (("contribution_margin_2", "cm2"), ("contribution_margin_3", "cm3")):
        if reported in p.lines and margins.get(level) and margins[level].value is not None:
            diff = _v(p, reported) - margins[level].value
            c = Calc(f"{level}_reported_vs_apex", {"reported": _v(p, reported), "apex": margins[level].value,
                                                   "difference": diff}, "table",
                     f"reported {level.upper()} - {level.upper()} under {defn.id}@{defn.version}",
                     [Input(reported, _v(p, reported), p.lines[reported][1])], period=p.label, currency=p.currency,
                     formula_version=f"{defn.id}@{defn.version}")
            if abs(diff) > abs(margins[level].value) * Decimal("0.01") + 1:
                c.status = "warning"
                c.issues.append(f"management's {level.upper()} differs from the Apex definition by {diff}: the cost "
                                "lines included differ; do not compare the two figures directly")
            out.append(c)
    return out


def analyse(facts, *, business_model: Optional[str] = None, definition_override: Optional[str] = None,
            doc_names: Optional[dict] = None) -> dict:
    """Returns {"sections": {name: [calc dicts]}, "periods": [...], "conflicts": [...], "projections": [...],
    "definition": {...}}."""
    defn = UE.definition_for(business_model, definition_override)
    periods, projections = build_periods(facts, doc_names or {})
    sections: dict[str, list[Calc]] = defaultdict(list)
    flow_periods = sorted([p for p in periods.values() if p.type in ("FY", "CY", "LTM", "FH", "FQ", "FM")],
                          key=lambda p: (p.end or date.min, p.start or date.min))
    annual = [p for p in flow_periods if p.type in ("FY", "CY")]
    months = sorted([p for p in periods.values() if p.type == "FM"], key=lambda p: p.start or date.min)
    points = {p.end: p for p in periods.values() if p.type == "POINT" and p.end}

    for p in flow_periods:
        sections["statement_checks"] += statement_checks(p, defn)
        rq_lines = {k: v for k, v in p.lines.items()}
        for k in p.conflicts:
            rq_lines.pop(k, None)
        sections["revenue_quality"] += RQ.gross_to_net(rq_lines, p.label, p.currency)
        if p.channels:
            sections["revenue_quality"] += RQ.concentration({k: v for k, (v, _) in p.channels.items()}, "channel",
                                                            p.label)
        cm_lines = {k: v for k, v in p.lines.items() if k not in p.conflicts}
        cms = UE.contribution_margins(cm_lines, defn, p.label, p.currency)
        for li in p.conflicts:
            if li in ("net_revenue",) + defn.cm1 + defn.cm2 + defn.cm3:
                for c in cms:
                    c.status = "unavailable" if li == "net_revenue" else "warning"
                    c.issues.append(f"{li} has conflicting reported values in {p.label}; excluded")
        sections["unit_economics"] += cms
        mkt_present = [m for m in MARKETING if m in cm_lines]
        mkt = sum((abs(cm_lines[m][0]) for m in mkt_present), Decimal(0)) if mkt_present else None
        cm2 = next((c.value for c in cms if c.metric == "cm2"), None)
        orders = _v(p, "orders_delivered") or _v(p, "orders_dispatched") or _v(p, "orders_placed")
        srcs = _src(p, "net_revenue", "new_customers", "repeat_customers", "active_customers")
        srcs["marketing_spend"] = {"type": "calculation", "note": "sum of " + ", ".join(mkt_present)} if mkt_present else {}
        for oname in ("orders_delivered", "orders_dispatched", "orders_placed"):
            if oname in p.lines:
                srcs["orders"] = p.lines[oname][1]
                break
        sections["unit_economics"] += UE.customer_metrics(
            marketing_spend=mkt, new_customers=_v(p, "new_customers"), net_revenue=_v(p, "net_revenue"),
            orders=orders, repeat_customers=_v(p, "repeat_customers"), active_customers=_v(p, "active_customers"),
            cm2=cm2, period=p.label, sources=srcs, currency=p.currency)
        bal = points.get(p.end)
        if bal is not None:
            sections["working_capital"] += CASH.working_capital(
                revenue=_v(p, "net_revenue"), cogs=abs(_v(p, "cogs")) if "cogs" in p.lines else None,
                receivables=_v(bal, "receivables"), inventory=_v(bal, "inventory"), payables=_v(bal, "payables"),
                days=365 if p.type in ("FY", "CY") else 30 * max(1, _months(p)), period=p.label,
                sources=_src(bal, "receivables", "inventory", "payables") | _src(p, "net_revenue", "cogs"))
        # cash
        opening = _v(p, "opening_cash")
        opening_src = p.lines.get("opening_cash", (None, None))[1]
        if opening is None and p.start:
            prev = points.get(_day_before(p.start))
            if prev is not None and "cash" in prev.lines:
                opening, opening_src = prev.lines["cash"]
        closing = _v(bal, "cash") if bal is not None else _v(p, "cash")
        closing_src = (bal.lines.get("cash") if bal is not None else p.lines.get("cash", (None, {})))
        if any(x in p.lines for x in ("cfo", "cfi", "cff")):
            sections["cash"].append(CASH.cash_bridge(
                p.label, opening=opening, cfo=_v(p, "cfo"), cfi=_v(p, "cfi"), cff=_v(p, "cff"), closing_reported=closing,
                currency=p.currency, sources={"opening_cash": opening_src or {}, "closing_cash_reported":
                                              (closing_src[1] if closing_src else {}), **_src(p, "cfo", "cfi", "cff")}))
            sections["cash"].append(CASH.fcf(_v(p, "cfo"), _v(p, "capex"), p.label, p.currency, _src(p, "cfo", "capex")))
            sections["cash"].append(CASH.cash_conversion(_v(p, "cfo"), _v(p, "ebitda"), p.label, _src(p, "cfo", "ebitda")))

    if len(annual) >= 2:
        sections["revenue_quality"] += RQ.growth([(p.label, _v(p, "net_revenue")) for p in annual
                                                  if "net_revenue" in p.lines])
    if len(months) >= 12:
        sections["revenue_quality"].append(RQ.seasonality([(p.label, _v(p, "net_revenue")) for p in months
                                                           if "net_revenue" in p.lines]))
    if months:
        net_flows = [(_v(p, "cfo") or Decimal(0)) + (_v(p, "cfi") or Decimal(0)) for p in months
                     if "cfo" in p.lines]
        latest_cash = None
        if points:
            last_point = points[max(points)]
            latest_cash = _v(last_point, "cash")
        sections["cash"] += CASH.burn_and_runway(
            cash_balance=latest_cash, monthly_net_cash_flows=net_flows,
            as_of=f"as at {max(points).isoformat()}" if points else "latest",
            currency=months[-1].currency)
    elif annual:
        sections["cash"].append(unavailable("runway_months", "months", "cash / average monthly net burn",
                                            "no monthly cash flow data; runway is not estimated from annual "
                                            "figures or from profit"))

    conflicts = [{"period": p.label, "line_item": li, "values": vals} for p in periods.values()
                 for li, vals in p.conflicts.items()]
    out_sections = {k: [c.as_dict() for c in v] for k, v in sections.items()}
    return {"sections": out_sections, "conflicts": conflicts, "projections": projections,
            "periods": [{"label": p.label, "type": p.type, "start": p.start.isoformat() if p.start else None,
                         "end": p.end.isoformat() if p.end else None, "lines": sorted(p.lines),
                         "currency": p.currency, "scopes": sorted(p.scopes)}
                        for p in sorted(periods.values(), key=lambda p: (p.end or date.min, p.type))],
            "definition": {"id": defn.id, "version": defn.version, "label": defn.label, "note": defn.note,
                           "cm1": list(defn.cm1), "cm2": list(defn.cm2), "cm3": list(defn.cm3)}}


def _months(p: PeriodData) -> int:
    if not (p.start and p.end):
        return 1
    return (p.end.year - p.start.year) * 12 + p.end.month - p.start.month + 1


def _day_before(d: date) -> date:
    from datetime import timedelta
    return d - timedelta(days=1)

