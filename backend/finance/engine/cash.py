"""Cash: reconciled cash bridge, burn, runway, free cash flow, cash conversion and working capital.

Cash movements are kept separate from accounting profit: burn and runway use cash flow statement or bank data, never
EBITDA. When cash-flow lines are missing the metric is unavailable, not approximated from profit.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from finance.engine.core import Calc, D, Input, safe_div, unavailable

ZERO = Decimal(0)
TOLERANCE = Decimal("0.005")       # 0.5% of opening + |flows| before a bridge difference is flagged


def cash_bridge(period: str, *, opening, cfo, cfi, cff, closing_reported, currency=None, sources=None) -> Calc:
    src = sources or {}
    vals = {}
    for name, v in (("opening_cash", opening), ("cfo", cfo), ("cfi", cfi), ("cff", cff),
                    ("closing_cash_reported", closing_reported)):
        if v is None:
            return unavailable("cash_bridge", "table", "opening + CFO + CFI + CFF = closing",
                               f"{name} is not available for {period}", period=period, currency=currency)
        vals[name] = D(v, name)
    computed = vals["opening_cash"] + vals["cfo"] + vals["cfi"] + vals["cff"]
    diff = vals["closing_cash_reported"] - computed
    scale = abs(vals["opening_cash"]) + abs(vals["cfo"]) + abs(vals["cfi"]) + abs(vals["cff"]) or Decimal(1)
    c = Calc("cash_bridge", {"opening": vals["opening_cash"], "cfo": vals["cfo"], "cfi": vals["cfi"],
                             "cff": vals["cff"], "closing_computed": computed,
                             "closing_reported": vals["closing_cash_reported"], "unexplained_difference": diff},
             "table", "opening + CFO + CFI + CFF = closing; difference = reported closing - computed",
             [Input(k, v, src.get(k, {"type": "analyst_input"})) for k, v in vals.items()], period=period,
             currency=currency)
    if abs(diff) > TOLERANCE * scale:
        c.status = "warning"
        c.issues.append(f"cash does not reconcile: {diff} unexplained ({(diff / scale):.1%} of gross movements); "
                        "check FX effects, restricted cash or omitted flows")
    return c


def burn_and_runway(*, cash_balance, monthly_net_cash_flows: list, as_of: str, currency=None, sources=None,
                    committed_inflows=None) -> list[Calc]:
    """monthly_net_cash_flows: most recent last (operating + investing, excluding financing). Runway uses the
    average of the last three months' net burn."""
    src = sources or {}
    if cash_balance is None or not monthly_net_cash_flows:
        return [unavailable("net_burn_monthly", "currency", "average of last 3 months' net cash outflow",
                            "cash balance or monthly cash flows not available", period=as_of),
                unavailable("runway_months", "months", "cash / average monthly net burn",
                            "cash balance or monthly cash flows not available", period=as_of)]
    cash = D(cash_balance, "cash")
    flows = [D(v, "monthly net cash flow") for v in monthly_net_cash_flows]
    last3 = flows[-3:]
    avg = sum(last3, ZERO) / len(last3)
    inputs = [Input("cash_balance", cash, src.get("cash_balance", {"type": "analyst_input"})),
              Input("monthly_net_cash_flows_last3", last3, src.get("flows", {"type": "analyst_input"}))]
    burn = Calc("net_burn_monthly", -avg if avg < 0 else ZERO, "currency",
                "-(average monthly net cash flow, last 3 months) when negative", inputs,
                ["net cash flow = operating + investing (financing excluded)"], period=as_of, currency=currency)
    out = [burn]
    if avg >= 0:
        out.append(Calc("runway_months", None, "months", "cash / average monthly net burn", inputs,
                        ["the company was cash generative over the last 3 months"], period=as_of,
                        status="valid", issues=["not burning cash: runway is not constrained by burn"]))
    else:
        extra = D(committed_inflows, "committed inflows") if committed_inflows is not None else ZERO
        months = (cash + extra) / (-avg)
        c = Calc("runway_months", months, "months", "(cash + committed inflows) / average monthly net burn",
                 inputs + [Input("committed_inflows", extra)], period=as_of)
        if len(last3) < 3:
            c.status = "warning"
            c.issues.append(f"only {len(last3)} month(s) of cash flow; runway is volatile")
        out.append(c)
    return out


def fcf(cfo, capex, period: str, currency=None, sources=None) -> Calc:
    if cfo is None or capex is None:
        return unavailable("free_cash_flow", "currency", "CFO - capex", "CFO or capex not available", period=period)
    a, b = D(cfo), abs(D(capex))
    src = sources or {}
    return Calc("free_cash_flow", a - b, "currency", "CFO - |capex|",
                [Input("cfo", a, src.get("cfo", {})), Input("capex", b, src.get("capex", {}))],
                period=period, currency=currency)


def cash_conversion(cfo, ebitda, period: str, sources=None) -> Calc:
    if cfo is None or ebitda is None:
        return unavailable("cash_conversion", "ratio", "CFO / EBITDA", "CFO or EBITDA not available", period=period)
    e = D(ebitda)
    c = Calc("cash_conversion", safe_div(D(cfo), e), "ratio", "CFO / EBITDA",
             [Input("cfo", D(cfo), (sources or {}).get("cfo", {})), Input("ebitda", e, (sources or {}).get("ebitda", {}))],
             period=period)
    if e <= 0:
        c.status = "warning"
        c.issues.append("EBITDA is not positive; the ratio is not meaningful")
    return c


def working_capital(*, revenue, cogs, receivables, inventory, payables, days: int = 365, period: str,
                    sources=None) -> list[Calc]:
    src = sources or {}
    out = []

    def calc(metric, num, den, formula, names):
        if num is None or den in (None, 0):
            out.append(unavailable(metric, "days", formula, f"{' or '.join(names)} not available", period=period))
            return None
        v = D(num) / D(den) * days
        out.append(Calc(metric, v, "days", formula, [Input(n, D(x), src.get(n, {})) for n, x in
                                                      zip(names, (num, den))], [f"{days}-day period, period-end balances"],
                        period=period))
        return v
    dso = calc("dso", receivables, revenue, f"receivables / revenue x {days}", ("receivables", "net_revenue"))
    dio = calc("dio", inventory, cogs, f"inventory / COGS x {days}", ("inventory", "cogs"))
    dpo = calc("dpo", payables, cogs, f"payables / COGS x {days}", ("payables", "cogs"))
    if None not in (dso, dio, dpo):
        out.append(Calc("cash_conversion_cycle", dso + dio - dpo, "days", "DSO + DIO - DPO",
                        [Input("dso", dso, {"type": "calculation"}), Input("dio", dio, {"type": "calculation"}),
                         Input("dpo", dpo, {"type": "calculation"})], period=period))
    else:
        out.append(unavailable("cash_conversion_cycle", "days", "DSO + DIO - DPO", "a component is unavailable",
                               period=period))
    if inventory not in (None, 0) and cogs is not None:
        out.append(Calc("inventory_turns", D(cogs) / D(inventory), "multiple", "COGS / inventory",
                        [Input("cogs", D(cogs), src.get("cogs", {})), Input("inventory", D(inventory),
                                                                             src.get("inventory", {}))],
                        ["period-end inventory (no average balance available)"], period=period))
    return out


def inventory_ageing(buckets: dict, *, expiry_risk_days: Optional[int] = None) -> Calc:
    """buckets: {"0-30": value, "31-90": value, "91-180": value, "181-365": value, "365+": value} (inventory at cost)."""
    vals = {k: D(v, f"bucket {k}") for k, v in buckets.items()}
    total = sum(vals.values(), ZERO)
    if total <= 0:
        return unavailable("inventory_ageing", "table", "share of inventory by age bucket", "no inventory value")
    shares = {k: v / total for k, v in vals.items()}
    old = sum((v for k, v in vals.items() if k.startswith(("181", "365", ">180", ">365"))), ZERO)
    c = Calc("inventory_ageing", {"buckets": vals, "shares": shares, "older_than_180_days": old,
                                  "older_than_180_days_share": old / total}, "table",
             "inventory value by age bucket / total", [Input("buckets", vals)])
    if old / total > Decimal("0.2"):
        c.status = "warning"
        c.issues.append(f"{old / total:.0%} of inventory is older than 180 days: dead-stock or expiry risk")
    return c
