"""Independent reference calculator for expected financial outputs.

Written separately from diligence/financials.py and deliberately different in
style: exact rational arithmetic (fractions.Fraction), explicit per-metric
functions over a plain dict ledger, no shared code. Used to produce the expected
values the platform is scored against. Rounding is applied only at comparison
time (see `close`)."""
from __future__ import annotations

from fractions import Fraction as Q
from typing import Optional


def _q(x) -> Optional[Q]:
    return None if x is None else Q(str(x))


def _ratio(a, b) -> Optional[Q]:
    a, b = _q(a), _q(b)
    if a is None or b is None or b == 0:
        return None
    return a / b


def expected_metrics(ledger: dict[str, dict[str, float]]) -> dict[str, Optional[Q]]:
    """ledger: {period: {metric: value}} with annual periods 'FY2024', 'FY2025' and
    optional point-in-time cash balances under 'cash' {"YYYY-MM": value} and a
    reported monthly burn under 'burn' {"YYYY-MM": value}. Returns {name@period: value|None}."""
    out: dict[str, Optional[Q]] = {}
    years = sorted(p for p in ledger if p.startswith("FY"))
    for p in years:
        L = ledger[p]
        g = L.get
        rev, cogs = _q(g("revenue")), _q(g("cogs"))
        gm = None
        if rev not in (None, 0) and cogs is not None:
            gm = (rev - cogs) / rev
        elif rev not in (None, 0) and g("gross_profit") is not None:
            gm = _q(g("gross_profit")) / rev
        out[f"gross_margin@{p}"] = gm
        parts = [g(k) for k in ("revenue", "cogs", "fulfillment_cost", "marketing_spend")]
        out[f"contribution_margin@{p}"] = (
            (rev - cogs - _q(g("fulfillment_cost")) - _q(g("marketing_spend"))) / rev
            if None not in parts and rev != 0 else None)
        cac = _ratio(g("marketing_spend"), g("new_customers"))
        aov = _ratio(g("revenue"), g("orders"))
        opc = _ratio(g("orders"), g("active_customers"))
        out[f"cac@{p}"], out[f"aov@{p}"], out[f"orders_per_customer@{p}"] = cac, aov, opc
        out[f"repeat_rate@{p}"] = _ratio(g("repeat_customers"), g("active_customers"))
        ltv = aov * opc * gm if None not in (aov, opc, gm) else None
        out[f"period_gp_per_customer@{p}"] = ltv
        out[f"period_gp_per_customer_to_cac@{p}"] = ltv / cac if ltv is not None and cac not in (None, 0) else None
    for a, b in zip(years, years[1:]):
        ra, rb = _q(ledger[a].get("revenue")), _q(ledger[b].get("revenue"))
        if int(b[2:]) - int(a[2:]) == 1:
            out[f"revenue_growth@{b}"] = rb / ra - 1 if ra not in (None, 0) and rb is not None else None
    cash = ledger.get("cash") or {}
    burn = ledger.get("burn") or {}
    if cash:
        months = sorted(cash)
        latest = _q(cash[months[-1]])
        monthly_burn = None
        if burn:
            monthly_burn = _q(burn[sorted(burn)[-1]])
        elif len(months) >= 2:
            span = _months_between(months[0], months[-1])
            monthly_burn = (_q(cash[months[0]]) - latest) / span if span else None
        if not burn:   # a reported burn is an input figure; only a derived burn is an output metric
            out["monthly_net_burn@LATEST"] = monthly_burn
        out["runway_months@LATEST"] = latest / monthly_burn if monthly_burn and monthly_burn > 0 else None
    return out


def _months_between(a: str, b: str) -> int:
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (yb - ya) * 12 + (mb - ma)


def close(actual: Optional[str], expected: Optional[Q], unit: str) -> bool:
    """Platform values are rounded half-up to the unit's precision; compare with a
    tolerance of half a unit in the last place (plus float noise)."""
    if expected is None or actual is None:
        return expected is None and actual is None
    step = {"ratio": Q(1, 10000), "percent_change": Q(1, 10000), "multiple": Q(1, 100), "currency": Q(1, 100),
            "count": Q(1, 100), "months": Q(1, 10)}.get(unit, Q(1, 10000))
    return abs(Q(actual) - expected) <= step / 2 + Q(1, 10**9)
