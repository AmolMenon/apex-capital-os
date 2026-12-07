"""Exit scenarios and the fund's returns: ownership after future dilution, proceeds (pro rata or through the
liquidation-preference waterfall), gross MOIC and XIRR per scenario, and the probability-weighted expectation.

Gross returns only: management fees, carry, taxes and FX on distribution are not modelled (stated on every Calc).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from finance.engine import returns as R
from finance.engine import waterfall as W
from finance.engine.captable import CapTable
from finance.engine.core import Calc, D, EngineInputError, Input

ZERO = Decimal(0)
GROSS = "gross of fees, carry and taxes"


def ownership_after_dilution(entry_ownership, future_rounds: list[dict]) -> Calc:
    """future_rounds: [{"name", "dilution"}] where dilution is the fraction of the company sold (incl. pool top-up),
    applied multiplicatively; or [{"name", "dilution", "pro_rata": true}] where the fund keeps its ownership."""
    own = D(entry_ownership, "entry ownership")
    if not (0 < own <= 1):
        raise EngineInputError("entry ownership must be a fraction between 0 and 1")
    path = [{"round": "entry", "ownership": own}]
    for r in future_rounds:
        dil = D(r.get("dilution"), f"dilution of {r.get('name')}")
        if not (0 <= dil < 1):
            raise EngineInputError("dilution must be a fraction between 0 and 1")
        if not r.get("pro_rata"):
            own = own * (1 - dil)
        path.append({"round": r.get("name", "round"), "ownership": own, "dilution": dil,
                     "pro_rata": bool(r.get("pro_rata"))})
    return Calc("ownership_path", path, "table", "ownership_t = ownership_t-1 x (1 - dilution_t) unless pro rata is "
                "taken", [Input("entry_ownership", D(entry_ownership)), Input("future_rounds", future_rounds,
                                                                             {"type": "assumption"})],
                ["future dilution is an assumption", "pro-rata follow-on cost is entered as an investment"])


def scenario_returns(*, investments: list[dict], exit_scenarios: list[dict], ownership_at_exit=None,
                     cap_table: Optional[CapTable] = None, fund_holder: Optional[str] = None,
                     currency: Optional[str] = None) -> list[Calc]:
    """investments: [{"date": date, "amount": n}] (the fund's cash out, incl. follow-ons).
    exit_scenarios: [{"name", "exit_value", "exit_date": date, "probability"?, "debt"?, "transaction_costs"?}].
    Proceeds: through the waterfall when cap_table and fund_holder are given, else ownership_at_exit x exit value."""
    if not investments:
        raise EngineInputError("at least one investment is required")
    inv = [(i["date"], D(i["amount"], "investment")) for i in investments]
    if any(a <= 0 for _, a in inv):
        raise EngineInputError("investments must be positive amounts")
    total_in = sum((a for _, a in inv), ZERO)
    if cap_table is None and ownership_at_exit is None:
        raise EngineInputError("give ownership at exit or a cap table with the fund's holder name")
    if cap_table is not None and fund_holder not in cap_table.by_holder():
        raise EngineInputError(f"{fund_holder!r} is not a holder on the cap table")
    out, weighted, prob_total = [], ZERO, ZERO
    rows = []
    for s in exit_scenarios:
        ev = D(s["exit_value"], f"exit value of {s.get('name')}")
        when: date = s["exit_date"]
        if when <= max(d for d, _ in inv):
            raise EngineInputError(f"exit date of {s.get('name')} must be after the last investment")
        if cap_table is not None:
            wf = W.waterfall(cap_table, ev, s.get("debt", 0), s.get("transaction_costs", 0))
            proceeds = wf.value["by_holder"][fund_holder]
            basis = "waterfall"
        else:
            own = D(ownership_at_exit, "ownership at exit")
            proceeds = own * max(ZERO, ev - D(s.get("debt", 0)) - D(s.get("transaction_costs", 0)))
            basis = "pro rata"
        flows = [-a for _, a in inv] + [proceeds]
        dates = [d for d, _ in inv] + [when]
        moic = proceeds / total_in
        if proceeds > 0:
            x = R.xirr(flows, dates)
            irr_val, irr_status = x.value, x.status
        else:
            irr_val, irr_status = Decimal(-1), "valid"          # total loss
        row = {"scenario": s.get("name"), "exit_value": ev, "exit_date": when, "proceeds": proceeds,
               "invested": total_in, "moic": moic, "irr": irr_val, "basis": basis, "irr_status": irr_status,
               "probability": D(s["probability"]) if s.get("probability") is not None else None}
        rows.append(row)
        if row["probability"] is not None:
            weighted += row["probability"] * moic
            prob_total += row["probability"]
    c = Calc("exit_scenarios", rows, "table",
             "proceeds = waterfall payout to the fund (or ownership x net exit value); MOIC = proceeds / invested; "
             "IRR = XIRR of investments and proceeds",
             [Input("investments", [{"date": d.isoformat(), "amount": a} for d, a in inv]),
              Input("exit_scenarios", exit_scenarios, {"type": "assumption"})], [GROSS], currency=currency)
    if any(r["irr_status"] == "warning" for r in rows):
        c.status = "warning"
        c.issues.append("an IRR has multiple roots; see MOIC")
    out.append(c)
    if prob_total:
        e = Calc("expected_moic", weighted / prob_total if prob_total else None, "multiple",
                 "sum(probability x MOIC) / sum(probability)",
                 [Input("probabilities", {r["scenario"]: r["probability"] for r in rows})], [GROSS])
        if abs(prob_total - 1) > Decimal("0.001"):
            e.status = "warning"
            e.issues.append(f"scenario probabilities sum to {prob_total}, not 1; normalised")
        out.append(e)
    return out

