"""Projections: base / bull / bear scenarios, break-even, funding requirement and two-way sensitivity.

A scenario is a set of explicit monthly assumptions; nothing is inferred. The model is deliberately simple and fully
stated: revenue grows at a monthly rate (optionally decaying toward a terminal rate), gross margin and variable cost
percentages apply to revenue, fixed costs grow at a monthly rate, and marketing is a percentage of revenue. Net cash
flow = contribution - fixed costs - capex (working capital as days of revenue, optional).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from finance.engine.core import Calc, D, EngineInputError, Input

ZERO = Decimal(0)
ASSUMPTION_FIELDS = ("start_monthly_revenue", "monthly_growth", "terminal_monthly_growth", "growth_decay_months",
                     "gross_margin", "variable_cost_pct", "marketing_pct", "fixed_costs_monthly",
                     "fixed_cost_growth", "capex_monthly", "working_capital_days", "months", "opening_cash")


@dataclass
class Assumptions:
    start_monthly_revenue: Decimal
    monthly_growth: Decimal
    gross_margin: Decimal
    variable_cost_pct: Decimal
    marketing_pct: Decimal
    fixed_costs_monthly: Decimal
    opening_cash: Decimal
    months: int = 36
    terminal_monthly_growth: Optional[Decimal] = None
    growth_decay_months: int = 0
    fixed_cost_growth: Decimal = ZERO
    capex_monthly: Decimal = ZERO
    working_capital_days: Decimal = ZERO

    @classmethod
    def parse(cls, d: dict) -> "Assumptions":
        unknown = set(d) - set(ASSUMPTION_FIELDS)
        if unknown:
            raise EngineInputError(f"unknown scenario assumption(s): {', '.join(sorted(unknown))}")
        req = ("start_monthly_revenue", "monthly_growth", "gross_margin", "variable_cost_pct", "marketing_pct",
               "fixed_costs_monthly", "opening_cash")
        missing = [k for k in req if d.get(k) in (None, "")]
        if missing:
            raise EngineInputError(f"missing scenario assumption(s): {', '.join(missing)}")
        a = cls(**{k: D(d[k], k) for k in req},
                months=int(d.get("months") or 36),
                terminal_monthly_growth=D(d["terminal_monthly_growth"]) if d.get("terminal_monthly_growth") not in (None, "") else None,
                growth_decay_months=int(d.get("growth_decay_months") or 0),
                fixed_cost_growth=D(d.get("fixed_cost_growth") or 0), capex_monthly=D(d.get("capex_monthly") or 0),
                working_capital_days=D(d.get("working_capital_days") or 0))
        for k in ("gross_margin", "variable_cost_pct", "marketing_pct"):
            if not (-1 <= getattr(a, k) <= 1):
                raise EngineInputError(f"{k} must be a fraction (e.g. 0.45)")
        if not 1 <= a.months <= 120:
            raise EngineInputError("months must be between 1 and 120")
        return a


def project(a: Assumptions) -> dict:
    rows, cash, rev, fixed = [], a.opening_cash, a.start_monthly_revenue, a.fixed_costs_monthly
    min_cash, min_month, breakeven, prev_wc = cash, 0, None, rev * a.working_capital_days / 30
    for mth in range(1, a.months + 1):
        if mth > 1:
            g = a.monthly_growth
            if a.terminal_monthly_growth is not None and a.growth_decay_months:
                w = min(Decimal(mth - 1) / Decimal(a.growth_decay_months), Decimal(1))
                g = a.monthly_growth + (a.terminal_monthly_growth - a.monthly_growth) * w
            rev = rev * (1 + g)
            fixed = fixed * (1 + a.fixed_cost_growth)
        gp = rev * a.gross_margin
        contribution = gp - rev * a.variable_cost_pct - rev * a.marketing_pct
        ebitda = contribution - fixed
        wc = rev * a.working_capital_days / 30
        wc_change = wc - prev_wc
        prev_wc = wc
        net_cash = ebitda - a.capex_monthly - wc_change
        cash += net_cash
        if breakeven is None and ebitda >= 0:
            breakeven = mth
        if cash < min_cash:
            min_cash, min_month = cash, mth
        rows.append({"month": mth, "revenue": rev, "gross_profit": gp, "contribution": contribution,
                     "fixed_costs": fixed, "ebitda": ebitda, "net_cash_flow": net_cash, "cash": cash})
    return {"rows": rows, "breakeven_month": breakeven, "min_cash": min_cash, "min_cash_month": min_month,
            "cash_out_month": next((r["month"] for r in rows if r["cash"] < 0), None)}


def run_scenarios(scenarios: dict[str, dict], *, buffer_months: int = 6, currency: Optional[str] = None) -> list[Calc]:
    """scenarios: {"base": {...}, "bull": {...}, "bear": {...}} -> per scenario projection, break-even and funding
    requirement.

    Funding requirement (formula version 2) = max(0, buffer_months x fixed costs at the cash trough - minimum
    projected cash): the cash to add so that cash never falls below the buffer. It is reported only when the scenario
    reaches EBITDA break-even within the horizon. Otherwise it is unavailable, and the shortfall within the horizon is
    reported separately as funding_shortfall_within_horizon, explicitly a lower bound."""
    if "base" not in scenarios:
        raise EngineInputError("a base scenario is required")
    out = []
    for name, raw in scenarios.items():
        a = Assumptions.parse(raw)
        p = project(a)
        inputs = [Input(k, v, {"type": "assumption", "scenario": name}) for k, v in raw.items()]
        stated = [f"{name}: {k} = {v}" for k, v in raw.items()]
        out.append(Calc(f"projection:{name}", p["rows"], "table",
                        "revenue_t = revenue_t-1 x (1+g_t); EBITDA = revenue x (GM - variable% - marketing%) - fixed; "
                        "cash_t = cash_t-1 + EBITDA - capex - change in working capital",
                        inputs, stated, period=f"{a.months} months", currency=currency))
        be = p["breakeven_month"]
        out.append(Calc(f"breakeven_month:{name}", Decimal(be) if be else None, "months",
                        "first month with EBITDA >= 0", inputs, stated,
                        status="valid" if be else "warning",
                        issues=[] if be else [f"no EBITDA break-even within {a.months} months"]))
        trough = p["min_cash"]
        fixed_at_trough = next((r["fixed_costs"] for r in p["rows"] if r["month"] == p["min_cash_month"]),
                               a.fixed_costs_monthly)
        buffer_cash = fixed_at_trough * buffer_months
        # Cash to add so that cash never falls below the buffer (buffer_months of fixed costs at the trough).
        need = max(ZERO, buffer_cash - trough)
        last = p["rows"][-1]
        basis = [f"buffer: keep at least {buffer_months} months of fixed costs in cash "
                 f"({buffer_cash.normalize():f} at the trough, month {p['min_cash_month']})",
                 f"minimum projected cash: {trough.normalize():f}"]
        formula = (f"max(0, {buffer_months} x fixed costs at the cash trough - minimum projected cash); "
                   "defined only when the scenario reaches EBITDA break-even within the horizon")
        if be:
            out.append(Calc(f"funding_requirement:{name}", need, "currency", formula, inputs, stated + basis,
                            currency=currency, formula_version="2"))
        else:
            reason = (f"no EBITDA break-even within {a.months} months (EBITDA in month {a.months}: "
                      f"{last['ebitda'].normalize():f}; cash at month {a.months}: {last['cash'].normalize():f}): "
                      "the business is still burning cash at the end of the projection, so the funding needed to "
                      "reach break-even cannot be determined from this horizon. Extend the horizon or change the "
                      "assumptions.")
            out.append(Calc(f"funding_requirement:{name}", None, "currency", formula, inputs, stated + basis,
                            currency=currency, formula_version="2", status="unavailable", issues=[reason]))
            out.append(Calc(f"funding_shortfall_within_horizon:{name}", need, "currency",
                            f"max(0, {buffer_months} x fixed costs at the cash trough - minimum projected cash) "
                            f"within the first {a.months} months only", inputs, stated + basis,
                            currency=currency, formula_version="2", status="warning",
                            issues=[f"LOWER BOUND, not a funding requirement: the scenario has not broken even by "
                                    f"month {a.months}, and more funding is needed after the horizon"]))
    return out


def sensitivity(base: dict, *, row_var: str, row_values: list, col_var: str, col_values: list,
                output: str = "min_cash") -> Calc:
    """Two-way table of a projection output (min_cash | breakeven_month | final_cash | final_revenue)."""
    for v in (row_var, col_var):
        if v not in ASSUMPTION_FIELDS:
            raise EngineInputError(f"{v} is not a scenario assumption")
    if output not in ("min_cash", "breakeven_month", "final_cash", "final_revenue"):
        raise EngineInputError("unknown sensitivity output")
    grid = []
    for rv in row_values:
        row = []
        for cv in col_values:
            p = project(Assumptions.parse(base | {row_var: rv, col_var: cv}))
            val = {"min_cash": p["min_cash"], "breakeven_month": p["breakeven_month"],
                   "final_cash": p["rows"][-1]["cash"], "final_revenue": p["rows"][-1]["revenue"]}[output]
            row.append(val)
        grid.append(row)
    return Calc(f"sensitivity:{output}", {"row_var": row_var, "row_values": row_values, "col_var": col_var,
                                          "col_values": col_values, "grid": grid}, "table",
                f"{output} recomputed for each ({row_var}, {col_var}) pair, other assumptions at base",
                [Input(k, v, {"type": "assumption", "scenario": "base"}) for k, v in base.items()])
