"""Return metrics: NPV, IRR (all real roots), XIRR (irregular dates), MOIC, and FX conversion.

IRR is the rate r with NPV(r) = 0. A cash-flow series with more than one sign change can have several IRRs or none;
the engine finds every root in the search range by scanning NPV for sign changes and refining each by bisection,
and reports all of them with a warning instead of picking one silently. XIRR uses actual/365 day counts (the
Excel convention), relative to the first cash flow's date.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional, Sequence

from finance.engine.core import Calc, D, EngineInputError, Input, unavailable

TOL = 1e-10
RATE_MIN, RATE_MAX = -0.9999, 100.0


def npv(rate: float, flows: Sequence[float], times: Optional[Sequence[float]] = None) -> float:
    if times is None:
        times = range(len(flows))
    return sum(cf / (1.0 + rate) ** t for cf, t in zip(flows, times))


def _sign_changes(flows: Sequence[float]) -> int:
    signs = [1 if f > 0 else -1 for f in flows if f != 0]
    return sum(1 for a, b in zip(signs, signs[1:]) if a != b)


def _grid() -> list[float]:
    # dense near zero, sparser for large rates
    pts, r = [], RATE_MIN
    while r < 1.0:
        pts.append(r)
        r += 0.0025
    while r < 10.0:
        pts.append(r)
        r += 0.02
    while r <= RATE_MAX:
        pts.append(r)
        r += 0.5
    return pts


def _bisect(f, lo: float, hi: float) -> float:
    flo = f(lo)
    for _ in range(300):
        mid = (lo + hi) / 2.0
        fm = f(mid)
        if abs(fm) < TOL or (hi - lo) / 2.0 < 1e-14:
            return mid
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2.0


def all_roots(flows: Sequence[float], times: Optional[Sequence[float]] = None) -> list[float]:
    f = lambda r: npv(r, flows, times)   # noqa: E731
    grid = _grid()
    roots: list[float] = []
    prev_r, prev_v = grid[0], f(grid[0])
    for r in grid[1:]:
        v = f(r)
        if prev_v == 0:
            roots.append(prev_r)
        elif (v > 0) != (prev_v > 0):
            roots.append(_bisect(f, prev_r, r))
        prev_r, prev_v = r, v
    if prev_v == 0:
        roots.append(prev_r)
    out: list[float] = []
    for r in roots:
        if not out or abs(r - out[-1]) > 1e-7:
            out.append(r)
    return out


def _validate_flows(flows) -> list[float]:
    vals = [float(D(v, "cash flow")) for v in flows]
    if len(vals) < 2:
        raise EngineInputError("at least two cash flows are needed")
    if not any(v < 0 for v in vals) or not any(v > 0 for v in vals):
        raise EngineInputError("cash flows need at least one negative and one positive amount")
    return vals


def _rate_calc(metric: str, roots: list[float], flows_in, extra_inputs, formula: str, method: str,
               sign_changes: int) -> Calc:
    inputs = [Input("cash_flows", [str(v) for v in flows_in], {"type": "analyst_input"})] + extra_inputs
    if not roots:
        return unavailable(metric, "rate", formula, "no internal rate of return exists in the range -99.99% to "
                           "10,000% for these cash flows", inputs=inputs, method=method)
    c = Calc(metric=metric, value=round(roots[0], 10) if len(roots) == 1 else [round(r, 10) for r in roots],
             unit="rate", formula=formula, inputs=inputs, method=method)
    if len(roots) > 1:
        c.status = "warning"
        c.issues.append(f"{len(roots)} rates satisfy NPV = 0 ({sign_changes} sign changes in the cash flows); "
                        "IRR is ambiguous. Use NPV at a stated discount rate or MOIC instead.")
    return c


def irr(flows: Sequence) -> Calc:
    """Periodic IRR (equally spaced periods)."""
    vals = _validate_flows(flows)
    return _rate_calc("irr", all_roots(vals), flows, [], "sum(CF_t / (1+r)^t) = 0",
                      "NPV sign-change scan with bisection; every root reported", _sign_changes(vals))


def xirr(flows: Sequence, dates: Sequence[date]) -> Calc:
    """Annualised IRR for irregular dates (actual/365 from the first flow)."""
    vals = _validate_flows(flows)
    if len(dates) != len(vals):
        raise EngineInputError("each cash flow needs a date")
    d0 = min(dates)
    times = [(d - d0).days / 365.0 for d in dates]
    roots = all_roots(vals, times)
    inputs = [Input("dates", [d.isoformat() for d in dates])]
    return _rate_calc("xirr", roots, flows, inputs, "sum(CF_i / (1+r)^((d_i - d_0)/365)) = 0",
                      "actual/365; NPV sign-change scan with bisection; every root reported", _sign_changes(vals))


def moic(invested, returned) -> Calc:
    inv, ret = D(invested, "invested"), D(returned, "returned")
    if inv <= 0:
        raise EngineInputError("invested capital must be positive")
    return Calc(metric="moic", value=ret / inv, unit="multiple", formula="total value returned / capital invested",
                inputs=[Input("invested", inv), Input("returned", ret)])


def npv_calc(rate, flows: Sequence, dates: Optional[Sequence[date]] = None) -> Calc:
    r = float(D(rate, "discount rate"))
    vals = [float(D(v, "cash flow")) for v in flows]
    times = None
    if dates is not None:
        d0 = min(dates)
        times = [(d - d0).days / 365.0 for d in dates]
    return Calc(metric="npv", value=Decimal(str(round(npv(r, vals, times), 6))), unit="currency",
                formula="sum(CF_t / (1+r)^t)", inputs=[Input("discount_rate", rate), Input("cash_flows", list(flows))],
                method="actual/365" if dates else "periodic")


def fx_convert(amount, rate, from_ccy: str, to_ccy: str, rate_date: Optional[date], rate_source: Optional[str]) -> Calc:
    """Explicit FX conversion. The rate and its date/source are inputs; nothing is fetched."""
    a, r = D(amount, "amount"), D(rate, "fx rate")
    if r <= 0:
        raise EngineInputError("fx rate must be positive")
    if not rate_source:
        raise EngineInputError("state the source of the fx rate")
    c = Calc(metric="fx_conversion", value=a * r, unit="currency", currency=to_ccy.upper(),
             formula=f"amount ({from_ccy.upper()}) x rate ({to_ccy.upper()} per {from_ccy.upper()})",
             inputs=[Input("amount", a), Input("rate", r, {"type": "assumption", "note": rate_source,
                                                            "date": rate_date.isoformat() if rate_date else None})])
    if rate_date is None:
        c.status = "warning"
        c.issues.append("fx rate has no date")
    return c
