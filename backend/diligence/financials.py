"""Deterministic financial and unit-economics calculations.

Pure functions over validated, cited figures (no model involvement, no I/O),
using Decimal arithmetic. Every metric records its formula and the ids of the
figures it used; a metric whose inputs are missing or conflicting is reported
as unavailable with the reason, never estimated.

Figure selection per (metric, period): data-room records take precedence over
company presentations; two data-room figures that disagree make the input
unusable (and are reported as a contradiction by `figure_conflicts`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Iterable, Optional

CONFLICT_TOLERANCE = Decimal("0.01")   # 1%


@dataclass(frozen=True)
class Fig:
    id: str
    metric: str
    period: str
    value: Decimal
    unit: str               # currency | count | percent
    source_class: str       # data_room | presentation
    document: str           # version/document id, to tell sources apart
    ledger: bool = False    # a normalised finance fact (diligence/ledger.py): preferred over every other source


def normalize_period(period: str) -> str:
    p = re.sub(r"\s+", "", (period or "").upper())
    p = re.sub(r"^(?:FY|FISCALYEAR|YEAR)?'?(\d{2})$", lambda m: f"FY20{m.group(1)}", p)
    p = re.sub(r"^(?:FY|FISCALYEAR|YEAR)(\d{4})$", r"FY\1", p)
    if re.fullmatch(r"\d{4}", p):
        p = f"FY{p}"
    return p or "UNSPECIFIED"


def period_key(period: str) -> tuple:
    p = normalize_period(period)
    if m := re.fullmatch(r"FY(\d{4})", p):
        return (int(m.group(1)), 13, p)
    if m := re.fullmatch(r"(\d{4})-(\d{2})", p):
        return (int(m.group(1)), int(m.group(2)), p)
    if m := re.fullmatch(r"Q([1-4])(\d{4})", p) or re.fullmatch(r"(\d{4})Q([1-4])", p):
        a, b = m.groups()
        year, q = (int(b), int(a)) if len(a) == 1 else (int(a), int(b))
        return (year, q * 3, p)
    return (0, 0, p)


def as_fraction(f: Fig) -> Decimal:
    """Validated percent figures arrive as fractions (unit "ratio"). A raw "percent"
    figure (no quote to resolve the scale) is read as 31 -> 0.31, 0.31 -> 0.31."""
    return f.value / 100 if f.unit == "percent" and abs(f.value) > 1 else f.value


def _differs(a: Decimal, b: Decimal) -> bool:
    base = max(abs(a), abs(b))
    return base != 0 and abs(a - b) / base > CONFLICT_TOLERANCE


def figure_conflicts(figs: Iterable[Fig]) -> list[tuple[str, str, list[Fig]]]:
    """(metric, period, figures) where sources report materially different values."""
    groups: dict[tuple[str, str], list[Fig]] = {}
    for f in figs:
        groups.setdefault((f.metric, normalize_period(f.period)), []).append(f)
    out = []
    for (metric, period), group in sorted(groups.items()):
        values = [as_fraction(f) for f in group]
        if any(_differs(values[0], v) for v in values[1:]):
            out.append((metric, period, sorted(group, key=lambda f: f.id)))
    return out


def select(figs: list[Fig], metric: str, period: str) -> tuple[Optional[Fig], Optional[str]]:
    """(figure, problem) for one input."""
    period = normalize_period(period)
    cands = [f for f in figs if f.metric == metric and normalize_period(f.period) == period]
    if not cands:
        return None, "missing"
    ledger = [f for f in cands if f.ledger]
    records = [f for f in cands if f.source_class == "data_room"]
    pool = ledger or records or cands
    if any(_differs(as_fraction(pool[0]), as_fraction(f)) for f in pool[1:]):
        return None, "conflicting"
    return sorted(pool, key=lambda f: f.id)[0], None


@dataclass
class MetricResult:
    name: str
    period: str
    status: str
    value: Optional[Decimal]
    unit: str
    formula: str
    inputs: list[str]
    missing: list[str]
    note: Optional[str] = None
    partial: bool = False     # unavailable, but some inputs exist (worth reporting)
    raw: Optional[Decimal] = None   # full precision, used by derived metrics (value is rounded)


@dataclass(frozen=True)
class Definition:
    name: str
    unit: str                     # ratio | currency | count | months | multiple | percent_change
    formula: str
    inputs: tuple[tuple[str, ...], ...]   # alternatives: first fully available set is used
    fn: Callable[..., Decimal]
    note: Optional[str] = None


def _div(a: Decimal, b: Decimal) -> Decimal:
    if b == 0:
        raise ZeroDivisionError
    return a / b


DEFINITIONS: tuple[Definition, ...] = (
    Definition("gross_margin", "ratio", "(revenue - cogs) / revenue", (("revenue", "cogs"),),
               lambda revenue, cogs: _div(revenue - cogs, revenue)),
    Definition("gross_margin", "ratio", "gross_profit / revenue", (("revenue", "gross_profit"),),
               lambda revenue, gross_profit: _div(gross_profit, revenue)),
    Definition("contribution_margin", "ratio", "(revenue - cogs - fulfillment_cost - marketing_spend) / revenue",
               (("revenue", "cogs", "fulfillment_cost", "marketing_spend"),),
               lambda revenue, cogs, fulfillment_cost, marketing_spend:
               _div(revenue - cogs - fulfillment_cost - marketing_spend, revenue)),
    Definition("cac", "currency", "marketing_spend / new_customers", (("marketing_spend", "new_customers"),),
               lambda marketing_spend, new_customers: _div(marketing_spend, new_customers),
               "blended CAC: all marketing spend over all new customers in the period"),
    Definition("aov", "currency", "revenue / orders", (("revenue", "orders"),),
               lambda revenue, orders: _div(revenue, orders)),
    Definition("orders_per_customer", "count", "orders / active_customers", (("orders", "active_customers"),),
               lambda orders, active_customers: _div(orders, active_customers)),
    Definition("repeat_rate", "ratio", "repeat_customers / active_customers",
               (("repeat_customers", "active_customers"),),
               lambda repeat_customers, active_customers: _div(repeat_customers, active_customers)),
    Definition("marketing_to_revenue", "ratio", "marketing_spend / revenue", (("marketing_spend", "revenue"),),
               lambda marketing_spend, revenue: _div(marketing_spend, revenue)),
)

# Second-order metrics computed from first-order results of the same period.
DERIVED: tuple[Definition, ...] = (
    Definition("period_gp_per_customer", "currency", "aov * orders_per_customer * gross_margin",
               (("aov", "orders_per_customer", "gross_margin"),),
               lambda aov, orders_per_customer, gross_margin: aov * orders_per_customer * gross_margin,
               "in-period gross profit per customer (NOT lifetime value: no retention or lifetime projection)"),
    Definition("period_gp_per_customer_to_cac", "multiple", "period_gp_per_customer / cac", (("period_gp_per_customer", "cac"),),
               lambda period_gp_per_customer, cac: _div(period_gp_per_customer, cac),
               "in-period gross profit per customer over blended CAC; not an LTV/CAC ratio"),
    Definition("cac_payback_orders", "count", "cac / (aov * gross_margin)", (("cac", "aov", "gross_margin"),),
               lambda cac, aov, gross_margin: _div(cac, aov * gross_margin),
               "orders needed for gross profit to recover CAC"),
)

_Q = {"ratio": Decimal("0.0001"), "multiple": Decimal("0.01"), "currency": Decimal("0.01"),
      "count": Decimal("0.01"), "months": Decimal("0.1"), "percent_change": Decimal("0.0001")}


def quantize(value: Decimal, unit: str) -> Decimal:
    return value.quantize(_Q.get(unit, Decimal("0.0001")), rounding=ROUND_HALF_UP)


def _evaluate(d: Definition, period: str, lookup) -> MetricResult:
    best: Optional[tuple[int, list[str], bool]] = None
    for names in d.inputs:
        vals, ids, missing = {}, [], []
        for n in names:
            v, ref, problem = lookup(n)
            if v is None:
                missing.append(f"{n} ({problem})")
            else:
                vals[n] = v
                ids.extend(ref)
        if not missing:
            try:
                raw = d.fn(**vals)
            except (ZeroDivisionError, ArithmeticError):
                return MetricResult(d.name, period, "unavailable", None, d.unit, d.formula, ids, [],
                                    "division by zero", partial=True)
            ids = list(dict.fromkeys(ids))   # each input figure once
            return MetricResult(d.name, period, "computed", quantize(raw, d.unit), d.unit, d.formula, ids, [],
                                d.note, raw=raw)
        partial = len(missing) < len(names) or any("conflicting" in m for m in missing)
        if best is None or (partial and not best[2]):
            best = (len(missing), missing, partial)
    return MetricResult(d.name, period, "unavailable", None, d.unit, d.formula, [], best[1], d.note,
                        partial=best[2])


def compute_metrics(figs: list[Fig]) -> list[MetricResult]:
    periods = sorted({normalize_period(f.period) for f in figs}, key=period_key)
    results: list[MetricResult] = []
    for period in periods:
        def from_figures(name, period=period):
            f, problem = select(figs, name, period)
            if f is None:
                return None, [], problem
            return as_fraction(f), [f.id], None

        first: dict[str, MetricResult] = {}
        for d in DEFINITIONS:
            r = _evaluate(d, period, from_figures)
            if d.name not in first or (first[d.name].status != "computed" and r.status == "computed"):
                first[d.name] = r

        known = dict(first)

        def from_results(name, known=known):
            r = known.get(name)
            if r is None or r.status != "computed":
                return None, [], "unavailable"
            return r.raw, r.inputs, None

        derived = []
        for d in DERIVED:   # in order: later definitions may use earlier derived results
            r = _evaluate(d, period, from_results)
            known[d.name] = r
            derived.append(r)
        results.extend([*first.values(), *derived])
    results.extend(_growth(figs))
    results.extend(_runway(figs))
    return _only_relevant(results)


def _only_relevant(results: list[MetricResult]) -> list[MetricResult]:
    """Computed metrics, plus unavailable ones whose inputs are partly present or
    conflicting (otherwise the metric simply does not apply to that period)."""
    return [r for r in results if r.status == "computed" or r.partial]


def _growth(figs: list[Fig]) -> list[MetricResult]:
    annual = sorted({normalize_period(f.period) for f in figs if f.metric == "revenue"
                     and re.fullmatch(r"FY\d{4}", normalize_period(f.period))}, key=period_key)
    out = []
    for prev, cur in zip(annual, annual[1:]):
        if period_key(cur)[0] - period_key(prev)[0] != 1:
            continue
        a, pa = select(figs, "revenue", prev)
        b, pb = select(figs, "revenue", cur)
        if a is None or b is None:
            out.append(MetricResult("revenue_growth", cur, "unavailable", None, "percent_change",
                                    f"revenue[{cur}] / revenue[{prev}] - 1", [], [f"revenue ({pa or pb})"],
                                    partial=True))
            continue
        try:
            v = quantize(_div(b.value, a.value) - 1, "percent_change")
        except ZeroDivisionError:
            continue
        out.append(MetricResult("revenue_growth", cur, "computed", v, "percent_change",
                                f"revenue[{cur}] / revenue[{prev}] - 1", [a.id, b.id], []))
    return out


def _months_between(a: str, b: str) -> Optional[int]:
    ka, kb = period_key(a), period_key(b)
    if not (re.fullmatch(r"\d{4}-\d{2}", ka[2]) and re.fullmatch(r"\d{4}-\d{2}", kb[2])):
        return None
    return (kb[0] - ka[0]) * 12 + (kb[1] - ka[1])


def _runway(figs: list[Fig]) -> list[MetricResult]:
    """Runway = latest cash / monthly net burn. Burn is the latest reported monthly
    net burn or, if none is reported, derived from the decline between the
    earliest and latest month-dated cash balances (never from net income, which is
    not a cash measure)."""
    cash = [f for f in figs if f.metric == "cash_balance"]
    burn = [f for f in figs if f.metric == "monthly_net_burn"]
    if not cash and not burn:
        return []
    formula = "cash_balance / monthly_net_burn (latest reported of each)"
    out: list[MetricResult] = []
    b_value, b_ids = None, []
    if burn:
        b = max(burn, key=lambda f: (period_key(f.period), f.source_class == "data_room"))
        b_value, b_ids = b.value, [b.id]
    elif len(cash) >= 2:
        first = min(cash, key=lambda f: period_key(f.period))
        last = max(cash, key=lambda f: period_key(f.period))
        span = _months_between(first.period, last.period)
        if span and span > 0:
            b_value, b_ids = (first.value - last.value) / span, [first.id, last.id]
            formula = "latest cash_balance / derived monthly burn"
            out.append(MetricResult("monthly_net_burn", normalize_period(last.period), "computed",
                                    quantize(b_value, "currency"), "currency",
                                    "(earliest cash_balance - latest cash_balance) / months between", b_ids, [],
                                    "derived from dated cash balances", raw=b_value))
    if not cash or b_value is None:
        return out + [MetricResult("runway_months", "LATEST", "unavailable", None, "months", formula, b_ids,
                                   ["cash_balance (missing)"] if not cash else ["monthly_net_burn (missing)"],
                                   partial=True)]
    c = max(cash, key=lambda f: (period_key(f.period), f.source_class == "data_room"))
    if b_value <= 0:
        return out + [MetricResult("runway_months", normalize_period(c.period), "unavailable", None, "months",
                                   formula, [c.id, *b_ids], [], "not burning cash", partial=True)]
    return out + [MetricResult("runway_months", normalize_period(c.period), "computed",
                               quantize(c.value / b_value, "months"), "months", formula,
                               list(dict.fromkeys([c.id, *b_ids])), [])]
