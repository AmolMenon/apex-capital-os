"""Exit waterfall: liquidation preferences by seniority, participation (with caps) and conversion decisions.

Algorithm:
1. Net proceeds = exit equity value - debt repaid - transaction costs (inputs).
2. Preference: classes that do not convert receive liq_pref_multiple x invested, senior tiers first; within a tier
   claims are paid pro rata to their size.
3. Residual: shared pro rata by as-converted shares among common, converted preferred, participating preferred
   (subject to each participating class's total cap) and exercised options.
4. Granted options exercise only when the residual value per share exceeds their strike; their payout is net of the
   strike.
5. Every non-participating (or capped participating) class converts to common when that pays it more. Decisions
   are iterated until stable (each class's choice is the better of convert / not convert given the others).
"""
from __future__ import annotations

from decimal import Decimal
from itertools import product

from finance.engine.captable import CapTable
from finance.engine.core import Calc, D, EngineInputError, Input

ZERO = Decimal(0)


def _class_totals(t: CapTable) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for h in t.holdings:
        c = out.setdefault(h.share_class, {"shares": ZERO, "invested": ZERO})
        c["shares"] += h.shares
        c["invested"] += h.invested
    return out


def _distribute(t: CapTable, proceeds: Decimal, converted: frozenset) -> tuple[dict[str, Decimal], Decimal, dict]:
    totals = _class_totals(t)
    pay = {k: ZERO for k in totals}
    remaining = proceeds
    trace = {"preferences": [], "residual": None, "options_exercised": False}
    # 2. preferences by seniority tier
    prefs = {k: t.classes[k].liq_pref_multiple * totals[k]["invested"] for k in totals
             if not t.classes[k].is_common and k not in converted and t.classes[k].liq_pref_multiple > 0}
    for tier in sorted({t.classes[k].seniority for k in prefs}, reverse=True):
        claims = {k: v for k, v in prefs.items() if t.classes[k].seniority == tier}
        total = sum(claims.values(), ZERO)
        paid = min(remaining, total)
        for k, v in claims.items():
            share = paid * v / total if total else ZERO
            pay[k] += share
        remaining -= paid
        trace["preferences"].append({"seniority": tier, "claims": claims, "paid": paid})
    # 3./4. residual among participants (iterate for caps and option exercise)
    participants = {k for k in totals if t.classes[k].is_common or k in converted or t.classes[k].participating}
    capped_out: set[str] = set()
    options_in = t.options_granted > 0
    for _ in range(50):
        sh = {k: totals[k]["shares"] for k in participants - capped_out}
        opt_shares = t.options_granted if options_in else ZERO
        denom = sum(sh.values(), ZERO) + opt_shares
        if denom <= 0:
            break
        strike_cash = t.options_strike * opt_shares        # exercise proceeds go back into the pot
        pot = remaining + strike_cash
        pps = pot / denom
        if options_in and pps <= t.options_strike:
            options_in = False
            continue
        changed = False
        for k in list(sh):
            c = t.classes[k]
            if c.participating and k not in converted and c.participation_cap is not None:
                cap_total = c.participation_cap * totals[k]["invested"]
                if pay[k] + pps * sh[k] > cap_total and k not in capped_out:
                    capped_out.add(k)
                    extra = max(ZERO, cap_total - pay[k])
                    pay[k] += extra
                    remaining -= extra
                    changed = True
        if changed:
            continue
        for k in sh:
            pay[k] += pps * sh[k]
        options_pay = (pps - t.options_strike) * opt_shares if options_in else ZERO
        remaining = ZERO
        trace["residual"] = {"per_share": pps, "participating_shares": denom}
        trace["options_exercised"] = options_in
        return pay, options_pay, trace
    trace["residual"] = {"per_share": ZERO, "participating_shares": ZERO}
    return pay, ZERO, trace


def waterfall(t: CapTable, exit_equity_value, debt=0, transaction_costs=0) -> Calc:
    ev = D(exit_equity_value, "exit value")
    if ev < 0:
        raise EngineInputError("exit value cannot be negative")
    proceeds = max(ZERO, ev - D(debt, "debt") - D(transaction_costs, "transaction costs"))
    convertible = [k for k, c in t.classes.items() if not c.is_common and any(h.share_class == k for h in t.holdings)
                   and (not c.participating or c.participation_cap is not None)]
    if len(convertible) > 12:
        raise EngineInputError("too many preferred classes for an exhaustive conversion check")
    best = None
    # Stable choice: a conversion set where no class gains by switching alone (Nash equilibrium). With few classes,
    # check every set; prefer the one found from "nobody converts" by best-response iteration.
    converted: frozenset = frozenset()
    for _ in range(2 ** max(1, len(convertible)) + 1):
        pay, _, _ = _distribute(t, proceeds, converted)
        switched = False
        for k in convertible:
            alt = converted ^ {k}
            alt_pay, _, _ = _distribute(t, proceeds, frozenset(alt))
            if alt_pay[k] > pay[k] + Decimal("1e-9"):
                converted = frozenset(alt)
                switched = True
                break
        if not switched:
            best = converted
            break
    if best is None:                       # no pure equilibrium from best response: pick the max-total-to-preferred set
        options = [frozenset(k for k, on in zip(convertible, bits) if on)
                   for bits in product((False, True), repeat=len(convertible))]
        best = max(options, key=lambda s: sum(_distribute(t, proceeds, s)[0][k] for k in convertible))
    pay, options_pay, trace = _distribute(t, proceeds, best)
    totals = _class_totals(t)
    by_holder: dict[str, Decimal] = {}
    for h in t.holdings:
        cls_shares = totals[h.share_class]["shares"]
        by_holder[h.holder] = by_holder.get(h.holder, ZERO) + (pay[h.share_class] * h.shares / cls_shares
                                                               if cls_shares else ZERO)
    if options_pay:
        by_holder["Option holders (net of strike)"] = options_pay
    result = {
        "net_proceeds": proceeds, "by_class": pay, "by_holder": by_holder,
        "converted_classes": sorted(best),
        "moic_by_class": {k: (pay[k] / totals[k]["invested"]) if totals[k]["invested"] else None for k in pay},
        "trace": trace,
    }
    paid = sum(pay.values(), ZERO) + options_pay
    c = Calc("exit_waterfall", result, "table",
             "preferences by seniority (pro rata within a tier) then residual pro rata by as-converted shares; "
             "each preferred class converts when that pays more",
             [Input("exit_equity_value", ev), Input("debt", D(debt)), Input("transaction_costs", D(transaction_costs))],
             ["gross proceeds to shareholders; no fees, carry or taxes",
              "granted options exercise only if the residual value per share exceeds the strike"],
             method="best-response conversion search")
    unallocated = abs(paid - proceeds)
    if unallocated > Decimal("0.01"):
        c.status = "invalid"
        c.issues.append(f"payouts do not sum to net proceeds (difference {unallocated})")
    return c
