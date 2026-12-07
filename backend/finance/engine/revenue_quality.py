"""Revenue quality: gross-to-net bridge, concentration, seasonality, repeat share and growth decomposition."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from finance.engine.core import Calc, D, Input, safe_div, unavailable

ZERO = Decimal(0)
DEDUCTIONS = ("discounts", "cancellations", "rto_value", "returns", "trade_schemes")


def gross_to_net(lines: dict[str, tuple[Decimal, dict]], period: str, currency: Optional[str]) -> list[Calc]:
    """Reconciles gross sales (or GMV) to reported net revenue through the deductions that were reported. GST/taxes
    are handled by the ingestion policy (facts are tax-treatment labelled)."""
    top_key = "gross_sales" if "gross_sales" in lines else ("gmv" if "gmv" in lines else None)
    if top_key is None or "net_revenue" not in lines:
        return [unavailable("gross_to_net_bridge", "table", "gross - deductions = net",
                            "gross sales/GMV or net revenue not reported", period=period, currency=currency)]
    gross, gsrc = lines[top_key]
    net, nsrc = lines["net_revenue"]
    present = {k: abs(lines[k][0]) for k in DEDUCTIONS if k in lines}
    computed = gross - sum(present.values(), ZERO)
    diff = net - computed
    inputs = [Input(top_key, gross, gsrc), Input("net_revenue", net, nsrc)] + \
             [Input(k, v, lines[k][1]) for k, v in present.items()]
    bridge = Calc("gross_to_net_bridge", {"top_line": top_key, "gross": gross, "deductions": present,
                                          "computed_net": computed, "reported_net": net, "unexplained": diff},
                  "table", f"{top_key} - reported deductions vs reported net revenue", inputs, period=period,
                  currency=currency)
    if gross and abs(diff) > abs(gross) * Decimal("0.01"):
        bridge.status = "warning"
        bridge.issues.append(f"{diff} of the gap between {top_key} and net revenue is not explained by reported "
                             "deductions (taxes, unreported deductions or a definition difference)")
    out = [bridge]
    if gross:
        out.append(Calc("net_to_gross_ratio", net / gross, "ratio", f"net revenue / {top_key}", inputs, period=period))
        for k, v in present.items():
            out.append(Calc(f"{k}_pct_of_gross", v / gross, "ratio", f"{k} / {top_key}", inputs, period=period))
    return out


def concentration(shares_by_party: dict[str, object], kind: str, period: str) -> list[Calc]:
    """kind: channel | customer | sku | geography. Values are revenue per party."""
    vals = {k: D(v, f"{kind} revenue") for k, v in shares_by_party.items() if v is not None}
    total = sum(vals.values(), ZERO)
    if total <= 0:
        return [unavailable(f"{kind}_concentration", "table", "share of revenue", f"no {kind} split", period=period)]
    shares = sorted(((k, v / total) for k, v in vals.items()), key=lambda x: x[1], reverse=True)
    hhi = sum((s * s for _, s in shares), ZERO)
    c = Calc(f"{kind}_concentration", {"shares": dict(shares), "top1": shares[0][1],
                                       "top3": sum((s for _, s in shares[:3]), ZERO), "hhi": hhi},
             "table", "party revenue / total; HHI = sum of squared shares", [Input(f"{kind}_revenue", vals)],
             period=period)
    if shares[0][1] > Decimal("0.4"):
        c.status = "warning"
        c.issues.append(f"{shares[0][0]} is {shares[0][1]:.0%} of revenue: high {kind} concentration")
    return [c]


def seasonality(monthly: list[tuple[str, object]]) -> Calc:
    """monthly: [(YYYY-MM, revenue)], at least 12 months. Index = month revenue / average month of its year."""
    if len(monthly) < 12:
        return unavailable("seasonality_index", "table", "month / average month of the year",
                           "at least 12 months of revenue are needed")
    by_year: dict[str, list] = {}
    for ym, v in monthly:
        by_year.setdefault(ym[:4], []).append((ym, D(v)))
    idx = {}
    for y, rows in by_year.items():
        avg = sum((v for _, v in rows), ZERO) / len(rows)
        for ym, v in rows:
            idx[ym] = safe_div(v, avg)
    peak = max(idx.items(), key=lambda kv: kv[1] or ZERO)
    return Calc("seasonality_index", {"index": idx, "peak_month": peak[0], "peak_index": peak[1]}, "table",
                "monthly revenue / average monthly revenue of the same year", [Input("months", len(monthly))])


def growth(series: list[tuple[str, object]], metric: str = "net_revenue") -> list[Calc]:
    """series: [(period label, value)] in order. Period-on-period growth and CAGR over the series."""
    vals = [(p, D(v)) for p, v in series if v is not None]
    if len(vals) < 2:
        return [unavailable(f"{metric}_growth", "table", "(v_t / v_t-1) - 1", "fewer than two periods")]
    yoy = {vals[i][0]: safe_div(vals[i][1] - vals[i - 1][1], vals[i - 1][1]) for i in range(1, len(vals))}
    out = [Calc(f"{metric}_growth", yoy, "table", "(v_t / v_t-1) - 1", [Input(metric, dict(vals))])]
    first, last, n = vals[0][1], vals[-1][1], len(vals) - 1
    if first > 0 and last > 0:
        cagr = (float(last / first) ** (1.0 / n)) - 1.0
        out.append(Calc(f"{metric}_cagr", Decimal(str(round(cagr, 10))), "rate", "(last / first)^(1/periods) - 1",
                        [Input(metric, dict(vals))], [f"{n} period(s) between {vals[0][0]} and {vals[-1][0]}"]))
    return out


def repeat_revenue_share(repeat_revenue, total_revenue, period: str, sources=None) -> Calc:
    if repeat_revenue is None or not total_revenue:
        return unavailable("repeat_revenue_share", "ratio", "repeat-customer revenue / revenue",
                           "repeat-customer revenue not reported", period=period)
    return Calc("repeat_revenue_share", D(repeat_revenue) / D(total_revenue), "ratio",
                "revenue from repeat customers / net revenue",
                [Input("repeat_revenue", D(repeat_revenue), (sources or {}).get("repeat_revenue", {})),
                 Input("net_revenue", D(total_revenue), (sources or {}).get("net_revenue", {}))], period=period)
