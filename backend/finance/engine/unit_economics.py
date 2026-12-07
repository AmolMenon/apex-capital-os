"""Unit economics with configurable, versioned contribution-margin definitions.

A definition says which cost lines are deducted at CM1, CM2 and CM3 for a business model. Calculations record the
definition id and version, and `compare` refuses to compare margins computed under different definitions.

Customer metrics: CAC, AOV, repeat rate, first-order and repeat-order contribution, observed LTV (from cohort data,
contribution basis), projected LTV (explicit retention and horizon assumptions), LTV/CAC and payback in months.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from finance.engine.core import Calc, D, EngineInputError, Input, safe_div, unavailable

ZERO = Decimal(0)


@dataclass(frozen=True)
class CMDefinition:
    id: str
    version: str
    label: str
    cm1: tuple[str, ...]          # deducted from net revenue to reach CM1 (product margin)
    cm2: tuple[str, ...]          # further deducted to reach CM2 (after variable fulfilment and channel costs)
    cm3: tuple[str, ...]          # further deducted to reach CM3 (after marketing)
    note: str = ""


_D2C_CM2 = ("packaging", "outbound_shipping", "rto_shipping", "return_shipping", "fulfilment", "payment_gateway",
            "cod_charges", "marketplace_commission", "marketplace_fees", "returns_writeoff")
_MARKETING = ("marketing", "performance_marketing", "brand_marketing", "platform_ads")

DEFINITIONS: dict[str, CMDefinition] = {d.id: d for d in (
    CMDefinition("d2c_standard", "1", "D2C / omnichannel brand", ("cogs",), _D2C_CM2, _MARKETING,
                 "CM1 = net revenue - COGS; CM2 = CM1 - packaging, shipping (forward, RTO, return), fulfilment, "
                 "payment gateway and COD, marketplace commission and fees, returns write-off; CM3 = CM2 - marketing"),
    CMDefinition("marketplace_take_rate", "1", "Marketplace (net revenue = take rate)",
                 ("payment_gateway",), ("fulfilment", "outbound_shipping", "return_shipping"), _MARKETING,
                 "CM1 = net revenue (commissions and fees) - payment processing; CM2 = CM1 - fulfilment and "
                 "logistics borne by the platform; CM3 = CM2 - marketing"),
    CMDefinition("subscription", "1", "Subscription / consumer subscription",
                 ("cogs",), ("packaging", "outbound_shipping", "fulfilment", "payment_gateway"), _MARKETING,
                 "CM1 = net revenue - product cost; CM2 = CM1 - delivery and payment costs; CM3 = CM2 - marketing"),
)}
MODEL_DEFAULT = {"d2c_brand": "d2c_standard", "omnichannel_brand": "d2c_standard", "retail": "d2c_standard",
                 "hardware": "d2c_standard", "marketplace": "marketplace_take_rate", "subscription": "subscription"}


def definition_for(business_model: Optional[str], override: Optional[str] = None) -> CMDefinition:
    key = override or MODEL_DEFAULT.get(business_model or "", "d2c_standard")
    if key not in DEFINITIONS:
        raise EngineInputError(f"unknown contribution-margin definition {key}")
    return DEFINITIONS[key]


# A reported total and its components are alternative presentations of the same cost: deduct one, never both.
TOTALS = {"marketing": ("performance_marketing", "brand_marketing", "platform_ads")}


def _resolve_items(items: tuple[str, ...], lines: dict) -> tuple[list[str], list[str], list[str]]:
    """(present, missing, notes) for a level's cost lines, applying TOTALS."""
    present, missing, notes, skip = [], [], [], set()
    for total, parts in TOTALS.items():
        if total not in items:
            continue
        got = [p for p in parts if p in lines]
        if total in lines:
            skip |= set(parts)
            if got:
                notes.append(f"{total} is reported as a total; {', '.join(got)} are treated as included in it and "
                             "not deducted again")
        elif got:
            skip.add(total)                   # the components stand in for the total; unreported parts are fine
            skip |= set(parts) - set(got)
    for i in items:
        if i in skip:
            continue
        (present if i in lines else missing).append(i)
    return present, missing, notes


def contribution_margins(lines: dict[str, tuple[Decimal, dict]], definition: CMDefinition, period: str,
                         currency: Optional[str]) -> list[Calc]:
    """lines: line_item -> (value, source). Costs are positive amounts. Missing cost lines are reported, not zero-
    filled silently: a level whose lines are all missing is unavailable; partially missing lines give a warning."""
    tag = f"{definition.id}@{definition.version}"
    if "net_revenue" not in lines:
        return [unavailable(f"cm{i}", "currency", f"definition {tag}", "net revenue is not available for "
                            f"{period}", period=period, currency=currency) for i in (1, 2, 3)]
    rev, rev_src = lines["net_revenue"]
    out, running, inputs = [], rev, [Input("net_revenue", rev, rev_src)]
    for level, items in (("cm1", definition.cm1), ("cm2", definition.cm2), ("cm3", definition.cm3)):
        present, missing, notes = _resolve_items(items, lines)
        if not present:
            out.append(unavailable(level, "currency", f"previous level - ({' + '.join(items)})",
                                   f"none of the {level.upper()} cost lines ({', '.join(items)}) is available for "
                                   f"{period}", period=period, currency=currency, formula_version=tag))
            # later levels cannot be computed without this one
            for later in ("cm2", "cm3")[("cm1", "cm2", "cm3").index(level):]:
                if later != level:
                    out.append(unavailable(later, "currency", f"definition {tag}",
                                           f"{level.upper()} is unavailable", period=period, currency=currency,
                                           formula_version=tag))
            break
        for i in present:
            running -= abs(lines[i][0])
            inputs.append(Input(i, lines[i][0], lines[i][1]))
        deducted = [x.name for x in inputs[1:]]
        c = Calc(level, running, "currency", f"net_revenue - ({' + '.join(deducted)})",
                 list(inputs), [definition.note] + notes, period=period, currency=currency, formula_version=tag)
        if missing:
            c.status = "warning"
            c.issues.append(f"not reported for {period} and therefore not deducted: {', '.join(missing)}")
        out.append(c)
        pct = Calc(f"{level}_pct", safe_div(running, rev), "ratio", f"{level} / net_revenue", list(inputs),
                   [definition.note] + notes, period=period, formula_version=tag, status=c.status,
                   issues=list(c.issues))
        out.append(pct)
    return out


def compare(a: Calc, b: Calc) -> Calc:
    """Difference between two margin calcs; refuses incompatible definitions."""
    if a.metric != b.metric:
        raise EngineInputError("cannot compare different metrics")
    if a.formula_version != b.formula_version:
        raise EngineInputError(f"{a.metric} computed under {a.formula_version} cannot be compared with "
                               f"{b.formula_version}: the cost lines included differ")
    if a.value is None or b.value is None:
        return unavailable(f"{a.metric}_change", a.unit, "b - a", "one of the values is unavailable")
    return Calc(f"{a.metric}_change", b.value - a.value, a.unit, "b - a", [Input("a", a.value), Input("b", b.value)],
                formula_version=a.formula_version)


# ------------------------------------------------------------------------------------- customer economics
def customer_metrics(*, marketing_spend=None, new_customers=None, net_revenue=None, orders=None,
                     repeat_customers=None, active_customers=None, cm2=None, period: str = "",
                     sources: Optional[dict] = None, currency: Optional[str] = None) -> list[Calc]:
    src = sources or {}
    out = []

    def inp(name, v):
        return Input(name, v, src.get(name, {"type": "analyst_input"}))

    def num(v, name):
        return None if v is None else D(v, name)

    mkt, newc, rev, ords = num(marketing_spend, "marketing"), num(new_customers, "new customers"), \
        num(net_revenue, "net revenue"), num(orders, "orders")
    rep, act, cm2v = num(repeat_customers, "repeat customers"), num(active_customers, "active customers"), \
        num(cm2, "cm2")
    if mkt is not None and newc:
        out.append(Calc("cac", mkt / newc, "currency", "marketing spend / new customers",
                        [inp("marketing_spend", mkt), inp("new_customers", newc)],
                        ["blended CAC: all marketing attributed to new customers (no split between acquisition "
                         "and retention marketing is available)"], period=period, currency=currency))
    else:
        out.append(unavailable("cac", "currency", "marketing spend / new customers",
                               "marketing spend or new customers not available", period=period))
    if rev is not None and ords:
        out.append(Calc("aov", rev / ords, "currency", "net revenue / orders", [inp("net_revenue", rev),
                        inp("orders", ords)], period=period, currency=currency))
    else:
        out.append(unavailable("aov", "currency", "net revenue / orders", "net revenue or orders not available",
                               period=period))
    if rep is not None and act:
        out.append(Calc("repeat_customer_rate", rep / act, "ratio", "repeat customers / active customers",
                        [inp("repeat_customers", rep), inp("active_customers", act)], period=period))
    else:
        out.append(unavailable("repeat_customer_rate", "ratio", "repeat customers / active customers",
                               "repeat or active customers not available", period=period))
    if cm2v is not None and ords:
        out.append(Calc("contribution_per_order", cm2v / ords, "currency", "CM2 / orders",
                        [inp("cm2", cm2v), inp("orders", ords)], period=period, currency=currency))
    return out


def cohort_ltv(cohort: dict, *, cac=None, contribution_margin_pct, horizon_months: int = 24,
               monthly_retention_decay=None, currency: Optional[str] = None, source: Optional[dict] = None) -> list[Calc]:
    """cohort: {"label", "customers": N, "revenue_by_month": [m0, m1, ...]} (net revenue from the cohort in each month
    since acquisition). Observed LTV uses only observed months. Projected LTV extends to the horizon using the
    stated monthly decay of revenue (an assumption, never inferred silently)."""
    n = D(cohort.get("customers"), "cohort customers")
    if n <= 0:
        raise EngineInputError("cohort size must be positive")
    revs = [D(v, "cohort revenue") for v in cohort.get("revenue_by_month") or []]
    if not revs:
        raise EngineInputError("cohort revenue by month is required")
    cm = D(contribution_margin_pct, "contribution margin %")
    if not (-1 <= cm <= 1):
        raise EngineInputError("contribution margin must be a fraction (e.g. 0.35)")
    srcs = source or {"type": "analyst_input"}
    label = cohort.get("label", "cohort")
    cum, curve = ZERO, []
    for r in revs:
        cum += r * cm / n
        curve.append(cum)
    inputs = [Input("customers", n, srcs), Input("revenue_by_month", revs, srcs),
              Input("contribution_margin_pct", cm, {"type": "assumption", "note": "applied to cohort revenue"})]
    out = [Calc("ltv_observed", curve[-1], "currency", "sum(cohort revenue_m x CM%) / customers over observed months",
                inputs, [f"{len(revs)} months observed; contribution basis"], period=label, currency=currency),
           Calc("cumulative_contribution_curve", curve, "table", "running sum of contribution per acquired customer",
                inputs, period=label, currency=currency)]
    first = revs[0] * cm / n
    repeat = (curve[-1] - first)
    out.append(Calc("first_order_contribution", first, "currency", "month-0 revenue x CM% / customers", inputs,
                    ["month 0 approximates the first order"], period=label, currency=currency))
    out.append(Calc("repeat_contribution", repeat, "currency", "observed LTV - first-order contribution", inputs,
                    period=label, currency=currency))
    projected = None
    if monthly_retention_decay is not None:
        decay = D(monthly_retention_decay, "monthly decay")
        if not (0 <= decay < 1):
            raise EngineInputError("monthly decay must be a fraction between 0 and 1")
        last = revs[-1]
        proj, months = curve[-1], len(revs)
        while months < horizon_months:
            last = last * (1 - decay)
            proj += last * cm / n
            months += 1
        projected = proj
        out.append(Calc("ltv_projected", proj, "currency",
                        f"observed LTV + last month revenue decaying at {decay:%} a month to month {horizon_months}",
                        inputs + [Input("monthly_revenue_decay", decay, {"type": "assumption"}),
                                  Input("horizon_months", horizon_months, {"type": "assumption"})],
                        [f"revenue from the cohort declines {decay:%} a month after the last observed month",
                         f"horizon {horizon_months} months; no discounting"], period=label, currency=currency,
                        status="warning", issues=["projection: depends on the stated decay assumption"]))
    else:
        out.append(unavailable("ltv_projected", "currency", "observed LTV + projected tail",
                               "no retention decay assumption was given; projected LTV is not estimated", period=label))
    if cac is not None:
        cacv = D(cac, "cac")
        if cacv > 0:
            out.append(Calc("ltv_to_cac_observed", curve[-1] / cacv, "multiple", "observed LTV / CAC",
                            [Input("ltv_observed", curve[-1], {"type": "calculation"}), Input("cac", cacv)],
                            period=label))
            if projected is not None:
                out.append(Calc("ltv_to_cac_projected", projected / cacv, "multiple", "projected LTV / CAC",
                                [Input("ltv_projected", projected, {"type": "calculation"}), Input("cac", cacv)],
                                period=label, status="warning", issues=["uses projected LTV"]))
            payback = next((i for i, v in enumerate(curve) if v >= cacv), None)
            if payback is None:
                out.append(unavailable("cac_payback_months", "months", "first month where cumulative contribution "
                                       ">= CAC", f"CAC not recovered within the {len(curve)} observed months",
                                       period=label))
            else:
                out.append(Calc("cac_payback_months", Decimal(payback + 1), "months",
                                "first month (1-based) where cumulative contribution per customer >= CAC",
                                [Input("cac", cacv), Input("curve", curve, {"type": "calculation"})], period=label))
    return out


def retention_matrix(cohorts: list[dict]) -> Calc:
    """cohorts: [{"label", "customers", "active_by_month": [...]}] -> customer retention % by month since acquisition,
    with the weighted average curve over cohorts that reached each month."""
    rows, avg = [], []
    max_len = max((len(c.get("active_by_month") or []) for c in cohorts), default=0)
    if not max_len:
        raise EngineInputError("cohort activity by month is required")
    for c in cohorts:
        n = D(c["customers"], "customers")
        if n <= 0:
            raise EngineInputError("cohort size must be positive")
        rows.append({"label": c["label"], "customers": n,
                     "retention": [D(a, "active") / n for a in c.get("active_by_month") or []]})
    for mth in range(max_len):
        reached = [(r["customers"], r["retention"][mth]) for r in rows if len(r["retention"]) > mth]
        tot = sum(w for w, _ in reached)
        avg.append({"month": mth, "cohorts": len(reached), "retention": sum(w * v for w, v in reached) / tot})
    c = Calc("cohort_retention", {"cohorts": rows, "weighted_average": avg}, "table",
             "active customers in month m / cohort size; average weighted by cohort size over cohorts observed at m",
             [Input("cohorts", [r["label"] for r in rows])])
    thin = [a["month"] for a in avg if a["cohorts"] < 3]
    if thin:
        c.status = "warning"
        c.issues.append(f"months {thin[0]}+ are observed in fewer than 3 cohorts; the tail is thinly supported")
    return c
