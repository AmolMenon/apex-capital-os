"""Cap table, priced rounds, option pool top-ups, SAFEs and convertible notes, pro-rata and dilution.

Conventions (stated on every Calc):
- Fully diluted (FD) shares = issued shares of every class + granted options + unallocated pool.
- Priced round: price per share = pre-money valuation / pre-money FD shares, where pre-money FD shares include any
  option-pool top-up (the "pre-money pool shuffle") and the shares issued on conversion of SAFEs and notes. The
  circular dependency (conversion shares depend on the price, the price on conversion shares, the top-up on the
  post-money total) is solved by fixed-point iteration to a tolerance of 1e-9 shares.
- Pre-money-cap SAFE / note: conversion price = min(cap / pre-round FD shares (before top-up and conversions),
  round price x (1 - discount)).
- Post-money-cap SAFE (YC 2018 form): the holder receives purchase amount / post-money cap of the "company
  capitalisation" (all shares, options, pool including top-up, and all converting securities; new money excluded),
  unless the discount price gives more shares.
- Convertible note: principal plus simple interest accrued to the conversion date.
Shares are reported unrounded (Decimal); a real closing rounds per holder.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Optional

from finance.engine.core import Calc, D, EngineInputError, Input

ZERO = Decimal(0)


@dataclass(frozen=True)
class ShareClass:
    name: str
    seniority: int = 0                       # higher is paid first; equal seniority is pari passu
    liq_pref_multiple: Decimal = ZERO        # 0 for common
    participating: bool = False
    participation_cap: Optional[Decimal] = None   # total return cap as a multiple of invested (participating only)
    is_common: bool = False


@dataclass
class Holding:
    holder: str
    share_class: str
    shares: Decimal
    invested: Decimal = ZERO


@dataclass
class CapTable:
    classes: dict[str, ShareClass]
    holdings: list[Holding]
    options_granted: Decimal = ZERO
    options_strike: Decimal = ZERO           # weighted average strike of granted options
    pool_unallocated: Decimal = ZERO

    def issued(self) -> Decimal:
        return sum((h.shares for h in self.holdings), ZERO)

    def fully_diluted(self) -> Decimal:
        return self.issued() + self.options_granted + self.pool_unallocated

    def by_holder(self) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for h in self.holdings:
            out[h.holder] = out.get(h.holder, ZERO) + h.shares
        return out

    def ownership(self) -> dict[str, Decimal]:
        fd = self.fully_diluted()
        if fd <= 0:
            raise EngineInputError("the cap table has no shares")
        out = {k: v / fd for k, v in self.by_holder().items()}
        if self.options_granted:
            out["Options granted"] = self.options_granted / fd
        if self.pool_unallocated:
            out["Unallocated pool"] = self.pool_unallocated / fd
        return out

    def copy(self) -> "CapTable":
        return CapTable(dict(self.classes), [replace(h) for h in self.holdings], self.options_granted,
                        self.options_strike, self.pool_unallocated)


@dataclass
class Convertible:
    holder: str
    kind: str                                # safe_post_money | safe_pre_money | note
    amount: Decimal                          # purchase amount or note principal
    valuation_cap: Optional[Decimal] = None
    discount: Decimal = ZERO                 # e.g. 0.20 for a 20% discount
    interest_rate: Decimal = ZERO            # notes: simple annual interest
    issue_date: Optional[date] = None


@dataclass
class RoundResult:
    table: CapTable
    price_per_share: Decimal
    pre_money_fd_shares: Decimal
    post_money: Decimal
    pool_topup: Decimal
    new_money_shares: dict[str, Decimal]
    conversion_shares: dict[str, Decimal]
    conversion_prices: dict[str, Decimal]
    calcs: list[Calc] = field(default_factory=list)


def parse_cap_table(data: dict) -> CapTable:
    classes = {}
    for c in data.get("classes") or []:
        sc = ShareClass(name=c["name"], seniority=int(c.get("seniority", 0)),
                        liq_pref_multiple=D(c.get("liq_pref_multiple", 0), "liq_pref_multiple"),
                        participating=bool(c.get("participating", False)),
                        participation_cap=D(c["participation_cap"], "participation_cap")
                        if c.get("participation_cap") not in (None, "") else None,
                        is_common=bool(c.get("is_common", False)))
        if sc.liq_pref_multiple < 0:
            raise EngineInputError(f"class {sc.name}: liquidation preference cannot be negative")
        classes[sc.name] = sc
    if not any(c.is_common for c in classes.values()):
        classes.setdefault("Common", ShareClass("Common", is_common=True))
    holdings = []
    for h in data.get("holdings") or []:
        if h["share_class"] not in classes:
            raise EngineInputError(f"holding of {h['holder']}: unknown share class {h['share_class']}")
        shares = D(h["shares"], "shares")
        if shares < 0:
            raise EngineInputError("shares cannot be negative")
        holdings.append(Holding(h["holder"], h["share_class"], shares, D(h.get("invested", 0), "invested")))
    t = CapTable(classes, holdings, D(data.get("options_granted", 0), "options_granted"),
                 D(data.get("options_strike", 0), "options_strike"), D(data.get("pool_unallocated", 0), "pool"))
    if t.fully_diluted() <= 0:
        raise EngineInputError("the cap table has no shares")
    return t


def _accrued(c: Convertible, on: Optional[date]) -> Decimal:
    if c.kind != "note" or not c.interest_rate:
        return c.amount
    if c.issue_date is None or on is None:
        raise EngineInputError(f"note of {c.holder}: issue date and round close date are needed to accrue interest")
    years = Decimal((on - c.issue_date).days) / Decimal(365)
    return c.amount * (1 + c.interest_rate * years)


def priced_round(table: CapTable, *, pre_money, investments: dict[str, object], new_class: ShareClass,
                 pool_target_post_pct=None, convertibles: tuple[Convertible, ...] = (),
                 close_date: Optional[date] = None) -> RoundResult:
    pre = D(pre_money, "pre-money valuation")
    if pre <= 0:
        raise EngineInputError("pre-money valuation must be positive")
    money = {k: D(v, f"investment of {k}") for k, v in investments.items()}
    if any(v <= 0 for v in money.values()) or not money:
        raise EngineInputError("each investment must be positive")
    new_money = sum(money.values(), ZERO)
    target = D(pool_target_post_pct, "pool target") if pool_target_post_pct not in (None, "") else None
    if target is not None and not (0 <= target < 1):
        raise EngineInputError("pool target must be a fraction between 0 and 1 (e.g. 0.10)")
    base_fd = table.fully_diluted()
    amounts = {c.holder: _accrued(c, close_date) for c in convertibles}

    topup, conv = ZERO, {c.holder: ZERO for c in convertibles}
    price = pre / base_fd
    for _ in range(500):
        pre_fd = base_fd + topup + sum(conv.values(), ZERO)
        price = pre / pre_fd
        new_conv = {}
        for c in convertibles:
            amt = amounts[c.holder]
            disc_price = price * (1 - c.discount) if c.discount else price
            if c.kind == "safe_post_money":
                capitalisation = pre_fd
                cap_shares = amt / c.valuation_cap * capitalisation if c.valuation_cap else ZERO
                new_conv[c.holder] = max(cap_shares, amt / disc_price)
            elif c.kind in ("safe_pre_money", "note"):
                cap_price = c.valuation_cap / base_fd if c.valuation_cap else None
                conv_price = min(p for p in (cap_price, disc_price) if p is not None)
                new_conv[c.holder] = amt / conv_price
            else:
                raise EngineInputError(f"unknown convertible kind {c.kind}")
        new_shares_money = new_money / price
        post_fd = pre_fd + new_shares_money
        if target is not None:
            needed = target * post_fd - table.pool_unallocated
            new_topup = max(ZERO, needed)
        else:
            new_topup = ZERO
        delta = abs(new_topup - topup) + sum((abs(new_conv[k] - conv[k]) for k in conv), ZERO)
        topup, conv = new_topup, new_conv
        if delta < Decimal("1e-9"):
            break
    else:
        raise EngineInputError("the round did not converge; check the pool target and convertible terms")

    pre_fd = base_fd + topup + sum(conv.values(), ZERO)
    price = pre / pre_fd
    out = table.copy()
    out.classes[new_class.name] = new_class
    out.pool_unallocated += topup
    conv_prices = {}
    for c in convertibles:
        out.holdings.append(Holding(c.holder, new_class.name, conv[c.holder], amounts[c.holder]))
        conv_prices[c.holder] = amounts[c.holder] / conv[c.holder]
    new_shares = {}
    for k, v in money.items():
        new_shares[k] = v / price
        out.holdings.append(Holding(k, new_class.name, new_shares[k], v))
    post_money = price * out.fully_diluted()

    conventions = ["price per share = pre-money / pre-money FD shares (incl. pool top-up and conversions)",
                   "fully diluted = issued shares + granted options + unallocated pool"]
    if target is not None:
        conventions.append(f"unallocated pool topped up pre-money to {target:%} of post-money FD")
    inputs = [Input("pre_money_valuation", pre), Input("new_money", new_money),
              Input("pre_round_fd_shares", base_fd, {"type": "calculation", "note": "cap table"})]
    calcs = [
        Calc("price_per_share", price, "currency", "pre_money / pre_money_fd_shares", inputs, conventions),
        Calc("post_money_valuation", post_money, "currency", "price_per_share x post-round FD shares",
             inputs, conventions),
        Calc("option_pool_topup_shares", topup, "count", "max(0, target x post FD - existing unallocated pool)",
             inputs, conventions),
        Calc("post_round_ownership", {k: v for k, v in out.ownership().items()}, "table",
             "holder shares / post-round FD shares", inputs, conventions),
    ]
    before = table.ownership()
    after = out.ownership()
    calcs.append(Calc("dilution_by_holder", {k: (before[k] - after.get(k, ZERO)) / before[k] for k in before
                                             if before[k] and k not in ("Unallocated pool",)},
                      "table", "(pre-round FD % - post-round FD %) / pre-round FD %", inputs, conventions))
    for c in convertibles:
        calcs.append(Calc(f"conversion:{c.holder}", {"shares": conv[c.holder], "price": conv_prices[c.holder],
                                                     "amount_converted": amounts[c.holder]},
                          "table", f"{c.kind}: shares = amount / min(cap price, discounted round price)"
                          if c.kind != "safe_post_money" else
                          "post-money SAFE: max(amount / post-money cap x company capitalisation, amount / discount price)",
                          inputs + [Input("valuation_cap", c.valuation_cap), Input("discount", c.discount)],
                          conventions))
    return RoundResult(out, price, pre_fd, post_money, topup, new_shares, conv, conv_prices, calcs)


def pro_rata_entitlement(table: CapTable, holder: str, round_new_money) -> Calc:
    own = table.ownership().get(holder)
    if own is None:
        raise EngineInputError(f"{holder} is not on the cap table")
    nm = D(round_new_money, "round size")
    return Calc("pro_rata_entitlement", own * nm, "currency", "holder FD ownership before the round x new money",
                [Input("fd_ownership", own, {"type": "calculation"}), Input("round_new_money", nm)],
                ["pro-rata measured on fully diluted ownership before the round"])
