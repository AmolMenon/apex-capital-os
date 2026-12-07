"""Market sizing: bottom-up TAM / SAM / SOM from stated, sourced inputs, a top-down cross-check, and a challenge of
management's (or a third party's) market size.

Nothing is looked up or assumed: every driver is an input with a source and a basis (third_party, public_record,
management_claim, analyst_assumption). A driver without a source is accepted but marks the result "warning" and is
listed, so an unsupported market size is never presented as evidenced.

Bottom-up TAM per segment = units (people, households, outlets...) x addressable share x purchases per year x
average price. SAM = TAM x product of serviceable filters (geography, channel, price band...). SOM = SAM x
obtainable share (an explicit assumption, usually tied to a horizon year).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from finance.engine.core import Calc, D, EngineInputError, Input

ZERO, ONE = Decimal(0), Decimal(1)
BASES = ("third_party", "public_record", "management_claim", "analyst_assumption", "data_room_analysis")
FORMULA_VERSION = "market-bottom-up-1"


def _driver(raw, name: str, *, fraction: bool = False) -> tuple[Decimal, dict, bool]:
    """raw: number or {"value", "source", "basis", "note"} -> (value, source dict, sourced?)."""
    if isinstance(raw, dict):
        value, src = raw.get("value"), {k: raw[k] for k in ("source", "basis", "note", "fact", "segment_id", "url")
                                        if raw.get(k) not in (None, "")}
    else:
        value, src = raw, {}
    v = D(value, name)
    if fraction and not (ZERO <= v <= ONE):
        raise EngineInputError(f"{name} must be a fraction between 0 and 1")
    if not fraction and v < 0:
        raise EngineInputError(f"{name} cannot be negative")
    if src.get("basis") and src["basis"] not in BASES:
        raise EngineInputError(f"{name}: basis must be one of {', '.join(BASES)}")
    sourced = bool(src.get("source") or src.get("fact") or src.get("segment_id") or src.get("url"))
    src.setdefault("type", src.get("basis") or "analyst_assumption")
    return v, src, sourced


def bottom_up(inputs: dict) -> list[Calc]:
    ccy = (inputs.get("currency") or "").upper() or None
    year = inputs.get("year")
    period = str(year) if year else None
    segments = inputs.get("segments") or []
    if not segments:
        raise EngineInputError("at least one customer segment is required for a bottom-up market size")
    unsourced: list[str] = []
    all_inputs: list[Input] = []
    seg_rows, tam = [], ZERO
    for i, s in enumerate(segments, start=1):
        label = s.get("name") or f"segment {i}"
        units, su, ok1 = _driver(s.get("units"), f"{label}: units")
        share, ss, ok2 = _driver(s.get("addressable_share", 1), f"{label}: addressable share", fraction=True)
        freq, sf, ok3 = _driver(s.get("purchases_per_year"), f"{label}: purchases per year")
        price, sp, ok4 = _driver(s.get("average_price"), f"{label}: average price")
        for ok, nm in ((ok1, "units"), (ok2 or "addressable_share" not in s, "addressable_share"),
                       (ok3, "purchases_per_year"), (ok4, "average_price")):
            if not ok:
                unsourced.append(f"{label}: {nm}")
        value = units * share * freq * price
        tam += value
        seg_rows.append({"segment": label, "units": units, "addressable_share": share, "purchases_per_year": freq,
                         "average_price": price, "value": value})
        all_inputs += [Input(f"{label}: units", units, su), Input(f"{label}: addressable_share", share, ss),
                       Input(f"{label}: purchases_per_year", freq, sf), Input(f"{label}: average_price", price, sp)]
    assumptions = [inputs.get("definition") or "annual consumer spend on the category at retail prices"]
    if inputs.get("geography"):
        assumptions.append(f"geography: {inputs['geography']}")

    def stamp(c: Calc) -> Calc:
        if unsourced:
            c.status = "warning"
            c.issues.append("unsourced driver(s): " + "; ".join(unsourced))
        return c

    out = [stamp(Calc("tam_bottom_up", tam, "currency", "sum over segments of units x addressable share x purchases "
                      "per year x average price", list(all_inputs), assumptions, period=period, currency=ccy,
                      formula_version=FORMULA_VERSION)),
           Calc("tam_by_segment", seg_rows, "table", "units x addressable share x purchases per year x average price",
                list(all_inputs), assumptions, period=period, currency=ccy, formula_version=FORMULA_VERSION)]
    sam = tam
    filters = inputs.get("serviceable_filters") or []
    f_inputs = []
    for j, f in enumerate(filters, start=1):
        name = f.get("name") or f"filter {j}"
        v, src, ok = _driver(f.get("share"), f"serviceable filter {name}", fraction=True)
        if not ok:
            unsourced.append(f"serviceable filter {name}")
        sam *= v
        f_inputs.append(Input(f"filter: {name}", v, src))
    if filters:
        out.append(stamp(Calc("sam", sam, "currency", "TAM x product of serviceable filters",
                              [Input("tam_bottom_up", tam, {"type": "calculation"})] + f_inputs,
                              assumptions + [f"filters: {', '.join(f.get('name') or '?' for f in filters)}"],
                              period=period, currency=ccy, formula_version=FORMULA_VERSION)))
    obt = inputs.get("obtainable_share")
    if obt is not None:
        v, src, ok = _driver(obt, "obtainable share", fraction=True)
        if not ok:
            unsourced.append("obtainable share")
        horizon = inputs.get("som_horizon_year")
        som = Calc("som", sam * v, "currency", "SAM x obtainable share",
                   [Input("sam", sam, {"type": "calculation"}), Input("obtainable_share", v, src)],
                   assumptions + [f"obtainable share is an assumption{f' for {horizon}' if horizon else ''}"],
                   period=str(horizon) if horizon else period, currency=ccy, formula_version=FORMULA_VERSION)
        out.append(stamp(som))
        rev = inputs.get("company_revenue")
        if rev is not None:
            r, rsrc, _ = _driver(rev, "company revenue")
            out.append(Calc("implied_share_of_sam_today", r / sam if sam else None, "ratio",
                            "current company revenue / SAM", [Input("company_revenue", r, rsrc),
                                                              Input("sam", sam, {"type": "calculation"})],
                            period=period))
    td = inputs.get("top_down")
    if td:
        spend, ssrc, ok = _driver(td.get("category_spend"), "top-down category spend")
        share, shs, ok2 = _driver(td.get("share", 1), "top-down share", fraction=True)
        top = spend * share
        c = Calc("tam_top_down", top, "currency", "category spend x share relevant to the company's market",
                 [Input("category_spend", spend, ssrc), Input("share", share, shs)], period=period, currency=ccy,
                 formula_version=FORMULA_VERSION)
        if not ok:
            c.status = "warning"
            c.issues.append("top-down category spend has no source")
        out.append(c)
        if tam and top:
            ratio = top / tam
            x = Calc("top_down_vs_bottom_up", ratio, "multiple", "top-down TAM / bottom-up TAM",
                     [Input("tam_top_down", top, {"type": "calculation"}),
                      Input("tam_bottom_up", tam, {"type": "calculation"})], period=period)
            if not (Decimal("0.5") <= ratio <= 2):
                x.status = "warning"
                x.issues.append(f"the two methods differ by {ratio:.2f}x: revisit segment definitions or prices")
            out.append(x)
    for claim in inputs.get("claims") or []:
        out.append(challenge(claim, tam=tam, sam=sam if filters else None, currency=ccy, period=period))
    return out


def challenge(claim: dict, *, tam: Decimal, sam: Optional[Decimal], currency: Optional[str],
              period: Optional[str]) -> Calc:
    """claim: {"kind": TAM|SAM, "value", "source", "basis", "currency"?}."""
    kind = (claim.get("kind") or "TAM").upper()
    if kind not in ("TAM", "SAM"):
        raise EngineInputError("a market-size claim is TAM or SAM")
    v, src, ok = _driver(claim, f"claimed {kind}")
    ccy = (claim.get("currency") or currency or "").upper() or None
    if currency and ccy and ccy != currency:
        raise EngineInputError(f"the claimed {kind} is in {ccy}; convert it to {currency} with a stated rate first")
    ours = tam if kind == "TAM" else sam
    if ours is None:
        raise EngineInputError("a SAM claim needs serviceable filters to compare against")
    ratio = v / ours if ours else None
    c = Calc(f"claimed_{kind.lower()}_vs_bottom_up", {"claimed": v, "bottom_up": ours, "ratio": ratio,
                                                     "claim_basis": src.get("basis") or src.get("type")},
             "table", f"claimed {kind} / bottom-up {kind}",
             [Input(f"claimed_{kind.lower()}", v, src), Input(f"bottom_up_{kind.lower()}", ours,
                                                              {"type": "calculation"})], period=period,
             currency=currency, formula_version=FORMULA_VERSION)
    if not ok:
        c.issues.append("the claim has no stated source")
    if ratio is not None and ratio > 2:
        c.status = "warning"
        c.issues.append(f"the claimed {kind} is {ratio:.1f}x the bottom-up estimate: treat it as unsupported until "
                        "its method and inputs are provided")
    elif ratio is not None and ratio < Decimal("0.5"):
        c.status = "warning"
        c.issues.append(f"the claimed {kind} is {ratio:.2f}x the bottom-up estimate: definitions likely differ")
    return c
