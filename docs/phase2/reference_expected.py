"""TEST ORACLE: independent reference calculations for the Phase 2 synthetic financial packs.

This file is a test oracle, not application code. It is NEVER imported by production code (a static guard test
in the backend suite enforces that nothing under backend/ imports it). It imports nothing from the application.
It uses the Python standard library only:
  - fractions.Fraction for every arithmetic result that is rational (exact);
  - decimal.Decimal at 60 significant digits for the irrational ones (XIRR, Wilson intervals).

All companies, people, figures, rates and dates are fictional test parameters, not market data.
Running it regenerates docs/phase2/EXPECTED_RESULTS.md:

    python3 docs/phase2/reference_expected.py

Display rounding: ROUND_HALF_UP at the number of places shown. Comparisons in the golden tests are made
on the exact value (Fraction) or, for irrational outputs, to 1e-12 absolute; never on the display string.
"""
from __future__ import annotations

import itertools
import math
import pathlib
from datetime import date
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, getcontext
from fractions import Fraction as F

getcontext().prec = 60
OUT = pathlib.Path(__file__).with_name("EXPECTED_RESULTS.md")
ROWS: list[tuple[str, str, str, str, str]] = []  # (pack, id, metric, value, formula / note)


def D(x) -> Decimal:
    if isinstance(x, F):
        return Decimal(x.numerator) / Decimal(x.denominator)
    return Decimal(x)


def fmt(x, places=2, pct=False) -> str:
    v = D(x) * (100 if pct else 1)
    q = Decimal(1).scaleb(-places)
    s = f"{v.quantize(q, rounding=ROUND_HALF_UP):,}"
    return s + ("%" if pct else "")


def put(pack, rid, metric, value, note):
    ROWS.append((pack, rid, metric, value, note))


# =====================================================================================================
# P1 Tamarind Trail Foods: D2C snacks (own website and app), one month FM 2025-09 (FY2026, March FYE)
# =====================================================================================================
P = "P1"
placed, cancelled, dispatched = 20000, 800, 19200
rto_prepaid, rto_cod = 240, 1200
rto = rto_prepaid + rto_cod
delivered_prepaid, delivered_cod = 9360, 8400
delivered = delivered_prepaid + delivered_cod
returned = 360
kept = delivered - returned
assert dispatched == placed - cancelled and delivered == dispatched - rto
list_net, disc_net, gst = 600, 100, F(18, 100)
price_net = list_net - disc_net
gmv_list = placed * list_net
discounts = placed * disc_net
canc_val = cancelled * price_net
rto_val = rto * price_net
ret_val = returned * price_net
net_rev = gmv_list - discounts - canc_val - rto_val - ret_val
assert net_rev == kept * price_net
gmv_incl_gst = placed * list_net * (1 + gst)
put(P, "P1-01", "GMV at list price, ex GST (₹)", fmt(gmv_list), "orders placed × list price ex GST")
put(P, "P1-02", "GMV at list price, incl. GST (₹) (deck metric, not revenue)", fmt(gmv_incl_gst),
    "must never be compared with net revenue (different metric and tax basis)")
put(P, "P1-03", "Net revenue (₹)", fmt(net_rev), "GMV − discounts − cancellations − RTO − returns")
for rid, name, v in (("P1-04", "Discount rate (of GMV)", F(discounts, gmv_list)),
                     ("P1-05", "Cancellation rate (of orders placed)", F(cancelled, placed)),
                     ("P1-06", "RTO rate (of orders dispatched)", F(rto, dispatched)),
                     ("P1-07", "RTO rate, COD orders", F(rto_cod, 9600)),
                     ("P1-08", "RTO rate, prepaid orders", F(rto_prepaid, 9600)),
                     ("P1-09", "Customer return rate (of orders delivered)", F(returned, delivered)),
                     ("P1-10", "Net realisation (net revenue ÷ GMV ex GST)", F(net_rev, gmv_list))):
    put(P, rid, name, fmt(v, 4, pct=True), "")
cogs_unit = 200
cogs = kept * cogs_unit
return_writeoff = returned * cogs_unit * F(1, 2)
gp = net_rev - cogs - return_writeoff
pack_c, fwd_ship, rto_ship, ret_ship, fulfil = 15 * dispatched, 60 * dispatched, 45 * rto, 60 * returned, 20 * dispatched
pg_fee = F(2, 100) * delivered_prepaid * price_net * (1 + gst)
cod_fee = 25 * delivered_cod
var_costs = pack_c + fwd_ship + rto_ship + ret_ship + fulfil + pg_fee + cod_fee
cm2 = gp - var_costs
perf_mkt, brand_mkt = 2200000, 300000
cm3 = cm2 - perf_mkt - brand_mkt
put(P, "P1-11", "Gross profit (CM1) (₹)", fmt(gp), "net revenue − COGS of kept orders − 50% write-off on customer returns")
put(P, "P1-12", "Gross margin", fmt(F(gp, net_rev), 4, True), "CM1 ÷ net revenue")
put(P, "P1-13", "Variable fulfilment, shipping, payment costs (₹)", fmt(var_costs),
    "packaging + forward shipping + RTO reverse + return reverse + pick-pack + gateway fee + COD fee")
put(P, "P1-14", "CM2 (₹)", fmt(cm2), "CM1 − variable costs (D2C definition, §6.2)")
put(P, "P1-15", "CM2 margin", fmt(F(cm2, net_rev), 4, True), "")
put(P, "P1-16", "CM3 (₹)", fmt(cm3), "CM2 − performance − brand marketing")
put(P, "P1-17", "CM3 margin", fmt(F(cm3, net_rev), 4, True), "")
put(P, "P1-18", "CM2 per kept order (₹)", fmt(F(cm2, kept)), "")
put(P, "P1-19", "Shipping + RTO + return logistics per kept order (₹)",
    fmt(F(fwd_ship + rto_ship + ret_ship, kept)), "RTO cost is borne by kept orders")
put(P, "P1-20", "Payment costs as % of net revenue", fmt(F(pg_fee + cod_fee, net_rev), 4, True), "")
new_cust, paid_new = 9000, 6000
cac = F(perf_mkt + brand_mkt, new_cust)
paid_cac = F(perf_mkt, paid_new)
put(P, "P1-21", "Blended CAC (₹)", fmt(cac), "all marketing ÷ all new customers")
put(P, "P1-22", "Paid CAC (₹)", fmt(paid_cac), "performance marketing ÷ paid-attributed new customers")
repeat_orders = kept - new_cust
put(P, "P1-23", "Repeat-customer revenue share", fmt(F(repeat_orders * price_net, net_rev), 4, True),
    "orders by customers with an earlier delivered order × price ÷ net revenue")
# cohort FM 2024-09 (n = 8,000), months 0..12 observed
cohort = [8000, 1760, 1360, 1200, 1120, 1040, 960, 920, 880, 840, 800, 760, 720]
cm_m0, cm_rep = 170, 210
cum, payback = F(0), None
for k, a in enumerate(cohort):
    cum += F(a * (cm_m0 if k == 0 else cm_rep), cohort[0])
    if payback is None and cum >= cac:
        payback = k
ltv12 = cum
put(P, "P1-24", "Retention month 1 / 3 / 12 (cohort 2024-09)",
    " / ".join(fmt(F(cohort[k], cohort[0]), 2, True) for k in (1, 3, 12)), "active in month k ÷ cohort size")
put(P, "P1-25", "Observed 12-month CM2 LTV per acquired customer (₹)", fmt(ltv12),
    "Σ_{k=0..12} active_k × CM2 per active_k ÷ cohort size; undiscounted; observed only")
put(P, "P1-26", "Observed 12-month LTV ÷ blended CAC", fmt(ltv12 / cac, 4), "both bases named in the output")
put(P, "P1-27", "Observed CAC payback (month index)", str(payback), "first k with cumulative CM2 per acquired ≥ CAC")
put(P, "P1-28", "Simple payback, no churn (months; overstates speed)", fmt(cac / cm_rep, 4),
    "CAC ÷ CM2 per active customer per month")
# projected LTV (assumption-dependent, kept separate)
H, churn, r_m = 24, F(3, 100), F(15, 1000)
act, pv = [F(a) for a in cohort], F(0)
while len(act) <= H:
    act.append(act[-1] * (1 - churn))
for k in range(H + 1):
    cmk = cm_m0 if k == 0 else cm_rep
    pv += act[k] * cmk / cohort[0] / (1 + r_m) ** k
put(P, "P1-29", "PROJECTED 24-month CM2 LTV, discounted (₹)", fmt(pv),
    "assumptions A1 horizon 24 m, A2 churn of retained base 3%/month after m12, A3 1.5%/month discount, "
    "A4 CM2 ₹210 held flat; labelled projected and assumption-dependent")
put(P, "P1-30", "PROJECTED LTV ÷ blended CAC", fmt(pv / cac, 4), "assumption-dependent")


def wilson(x, n, z=Decimal("1.96")):
    p, n_ = Decimal(x) / Decimal(n), Decimal(n)
    den = 1 + z * z / n_
    c = (p + z * z / (2 * n_)) / den
    h = z * ((p * (1 - p) / n_ + z * z / (4 * n_ * n_)).sqrt()) / den
    return c - h, c + h


lo, hi = wilson(720, 8000)
put(P, "P1-31", "m12 retention 95% Wilson interval, n = 8,000", f"{fmt(lo, 2, True)} – {fmt(hi, 2, True)}",
    "sample-size disclosure; no warning (n ≥ warning threshold)")
lo, hi = wilson(6, 60)
put(P, "P1-32", "m6 retention 95% Wilson interval, cohort 2025-08 n = 60 (6 active)",
    f"{fmt(lo, 2, True)} – {fmt(hi, 2, True)}",
    "n below the hard minimum (illustrative 100) → excluded from LTV; shown with SAMPLE_TOO_SMALL warning")

# =====================================================================================================
# P2 Kesar Glow Naturals: marketplace-led beauty, quarter FQ2 FY2026 (Jul–Sep 2025, 92 days)
# =====================================================================================================
P = "P2"
# Marketplace M1 (seller model: brand owns inventory, marketplace charges fees and settles)
g_units, r_units, asp = 50000, 4000, 300
m1_net = (g_units - r_units) * asp
m1 = dict(comm=F(18, 100) * m1_net, closing=20 * (g_units - r_units), fulfil=45 * g_units, retproc=30 * r_units)
m1_ads = 1500000
m1_cogs = 90 * (g_units - r_units) + 90 * (r_units // 4)  # 25% of returned units unsaleable
m1_gp = m1_net - m1_cogs
m1_cm2 = m1_gp - sum(m1.values())
m1_cm3 = m1_cm2 - m1_ads
# Marketplace M2 (inventory / sell-in model: platform buys stock at transfer price)
si_units, rtv_units, tp = 30000, 1000, 170
m2_net = (si_units - rtv_units) * tp
m2_cogs = 90 * (si_units - rtv_units)
m2_gp = m2_net - m2_cogs
m2_freight = 8 * si_units
m2_cm2 = m2_gp - m2_freight
m2_vis = 500000
m2_cm3 = m2_cm2 - m2_vis
st_units = 22000
# D2C
d_disp, d_rto, d_ret = 8000, 400, 100
d_kept = d_disp - d_rto - d_ret
d_net = d_kept * 400
d_cogs = 90 * d_kept + 45 * d_ret
d_gp = d_net - d_cogs
d_var = 55 * d_disp + 12 * d_disp + 110000 + 45 * (d_rto + d_ret)
d_cm2 = d_gp - d_var
d_cm3 = d_cm2 - 900000
for ch, net, gp_, c2, c3 in (("M1 (seller marketplace)", m1_net, m1_gp, m1_cm2, m1_cm3),
                             ("M2 (sell-in marketplace)", m2_net, m2_gp, m2_cm2, m2_cm3),
                             ("D2C", d_net, d_gp, d_cm2, d_cm3)):
    put(P, f"P2-{ch[:2]}", f"{ch}: net revenue / CM1 % / CM2 % / CM3 %",
        f"{fmt(net)} / {fmt(F(gp_, net), 2, True)} / {fmt(F(c2, net), 2, True)} / {fmt(F(c3, net), 2, True)}",
        "channel-specific CM definition (§6.2)")
tot = m1_net + m2_net + d_net
shares = [F(x, tot) for x in (m1_net, m2_net, d_net)]
put(P, "P2-10", "Total net revenue (₹)", fmt(tot), "Σ channels (exhaustive split)")
put(P, "P2-11", "Channel shares M1 / M2 / D2C", " / ".join(fmt(s, 2, True) for s in shares), "")
put(P, "P2-12", "Channel HHI (0–10,000)", fmt(sum(s * s for s in shares) * 10000, 1), "Σ share² × 10,000")
put(P, "P2-13", "Brand CM3 (₹) and margin", f"{fmt(m1_cm3 + m2_cm3 + d_cm3)} / "
    f"{fmt(F(m1_cm3 + m2_cm3 + d_cm3, tot), 2, True)}", "Σ channel CM3")
put(P, "P2-14", "M1 CM3 per unit vs D2C CM3 per order (₹)",
    f"{fmt(F(m1_cm3, g_units - r_units))} vs {fmt(F(d_cm3, d_kept))}", "marketplace vs D2C unit economics")
put(P, "P2-15", "M1 marketplace fees as % of M1 net revenue (excl. ads)", fmt(F(sum(m1.values()), m1_net), 2, True),
    "commission + closing + fulfilment + returns processing")
put(P, "P2-16", "M1 return rate (units)", fmt(F(r_units, g_units), 2, True), "")
put(P, "P2-17", "M2 sell-in ÷ sell-through (units)", fmt(F(si_units - rtv_units, st_units), 4),
    "> 1.20 threshold (illustrative) → CHANNEL_STOCK_BUILD flag")
plat_open, plat_reported_close = 6000, 12600
plat_close = plat_open + si_units - rtv_units - st_units
put(P, "P2-18", "M2 implied platform closing stock vs reported (units)",
    f"{plat_close:,} vs {plat_reported_close:,} (difference {plat_close - plat_reported_close:,})",
    "opening + net sell-in − sell-through; difference → reconciliation item")
put(P, "P2-19", "M2 weeks of cover at platform", fmt(F(plat_close) / (F(st_units) / 13), 2),
    "implied closing units ÷ (sell-through per week, 13 weeks)")
# cash collection: M2 receivable roll-forward (60-day terms)
ar_open = 1100000 + 1200000
inv = 1500000 + 1600000 + 2000000
credit = 170000
coll = 1100000 + 1200000 + (1500000 - 170000)
ar_close = ar_open + inv - credit - coll
assert ar_close == 1600000 + 2000000
put(P, "P2-20", "M2 receivable roll-forward (₹)",
    f"{fmt(ar_open)} + {fmt(inv)} − {fmt(credit)} − {fmt(coll)} = {fmt(ar_close)}", "reconciles to Aug + Sep invoices")
put(P, "P2-21", "M2 cash conversion of net revenue", fmt(F(coll, m2_net), 2, True), "collections ÷ net revenue (quarter)")
put(P, "P2-22", "M2 DSO (days)", fmt(F(ar_open + ar_close, 2) / m2_net * 92, 2), "avg receivable ÷ revenue × 92")
m1_settle = m1_net - sum(m1.values()) - m1_ads
m1_open, m1_cash = 520000, 6100000
put(P, "P2-23", "M1 settlement due vs cash received (₹)",
    f"due {fmt(m1_settle)}; open {fmt(m1_open)} + due − received {fmt(m1_cash)} = close {fmt(m1_open + m1_settle - m1_cash)}",
    "reported closing receivable ₹9,46,000 → reconciles")

# =====================================================================================================
# P3 Banyan Brew Co.: omnichannel beverages, FY2025 (Apr 2024 – Mar 2025), amounts in ₹ crore
# =====================================================================================================
P = "P3"
ABS, PCT = F(25, 100), F(1, 100)  # illustrative materiality: ₹25 lakh = ₹0.25 Cr, 1%


def material(a, b):
    diff = abs(F(a) - F(b))
    pct = diff / abs(F(b))
    return diff, pct, diff >= ABS or pct >= PCT


aud = F("42.60")
for rid, label, other in (("P3-01", "Deck 'FY25 revenue ₹46 Cr' vs audited", F(46)),
                          ("P3-02", "Channel-split sheet total vs audited", F("42.30")),
                          ("P3-03", "Management accounts 42.6040 vs audited", F("42.6040"))):
    d_, p_, m_ = material(other, aud)
    put(P, rid, label, f"diff ₹{fmt(d_ * 100, 2)} lakh ({fmt(p_, 4, True)}) → {'MATERIAL' if m_ else 'immaterial'}",
        "material if |diff| ≥ ₹25 lakh OR |diff| ≥ 1% (either threshold)")
mis, schemes, ic = F("45.10"), F("2.30"), F("0.20")
put(P, "P3-04", "MIS → audited bridge (₹ Cr)", f"{fmt(mis)} − {fmt(schemes)} − {fmt(ic)} = {fmt(mis - schemes - ic)}; residual "
    f"{fmt(mis - schemes - ic - aud)}", "trade schemes reclassified to revenue deduction; intercompany eliminated")
lo_, hi_ = F("42.55"), F("42.65")
put(P, "P3-05", "Deck '₹42.6 Cr' (1-decimal precision) vs 42.60", f"interval [{fmt(lo_)}, {fmt(hi_)}) contains 42.60 → consistent",
    "precision-aware: within the stated precision of the less precise source")
fy24_orig, fy24_rest = F("28.40"), F("27.90")
put(P, "P3-06", "FY25 growth on restated FY24 (selected)", fmt(aud / fy24_rest - 1, 4, True), "restated comparative supersedes original")
put(P, "P3-07", "FY25 growth on original FY24 (superseded, shown for disclosure)", fmt(aud / fy24_orig - 1, 4, True),
    "never presented as the growth figure")
ch = dict(D2C=F("6.40"), Marketplace=F("8.20"), QuickCommerce=F("9.10"), ModernTrade=F("6.90"), GeneralTrade=F("12.00"))
assert sum(ch.values()) == aud
sh = {k: v / aud for k, v in ch.items()}
put(P, "P3-08", "Channel shares", "; ".join(f"{k} {fmt(v, 2, True)}" for k, v in sh.items()), "audited-basis split")
put(P, "P3-09", "Channel HHI", fmt(sum(v * v for v in sh.values()) * 10000, 1), "")
cust = [F("7.80"), F("4.10"), F("3.30"), F("2.20"), F("2.00")]
put(P, "P3-10", "Top-1 / top-5 customer share", f"{fmt(cust[0] / aud, 2, True)} / {fmt(sum(cust) / aud, 2, True)}", "")
gt_in, gt_sec, gt_stock = F("12.00"), F("9.60"), F("3.10")
put(P, "P3-11", "General trade sell-in ÷ secondary sales", fmt(gt_in / gt_sec, 4), "> 1.20 → CHANNEL_STOCK_BUILD flag")
put(P, "P3-12", "Distributor stock days (on secondary sales)", fmt(gt_stock / (gt_sec / 365), 2), "closing distributor stock ÷ daily secondary")

# =====================================================================================================
# P4 Indigo Loom Apparel: inventory-heavy apparel, FY2025, ₹ crore
# =====================================================================================================
P = "P4"
rev, cogs4 = F(18), F("8.1")
gross_sales, returns4 = F(23), F(5)
assert gross_sales - returns4 == rev
cats = {"Women's ethnic": (F(9), F("3.6")), "Menswear": (F("5.4"), F("2.7")), "Home": (F("3.6"), F("1.8"))}
assert sum(r for r, _ in cats.values()) == rev and sum(c for _, c in cats.values()) == cogs4
put(P, "P4-01", "Gross margin; category GM", f"{fmt((rev - cogs4) / rev, 2, True)}; " +
    "; ".join(f"{k} {fmt((r - c) / r, 2, True)}" for k, (r, c) in cats.items()), "")
put(P, "P4-02", "Return rate (of gross sales)", fmt(returns4 / gross_sales, 4, True), "")
put(P, "P4-03", "Markdown share of net sales", fmt(F("7.2") / rev, 2, True), "sales below full price ÷ net sales")
inv_o, inv_c, ar_o, ar_c, ap_o, ap_c = F(6), F("8.4"), F("1.2"), F("1.8"), F(2), F("2.6")
dio = (inv_o + inv_c) / 2 / cogs4 * 365
dso = (ar_o + ar_c) / 2 / rev * 365
dpo = (ap_o + ap_c) / 2 / cogs4 * 365
put(P, "P4-04", "DIO / DSO / DPO / CCC (days)", f"{fmt(dio)} / {fmt(dso)} / {fmt(dpo)} / {fmt(dio + dso - dpo)}",
    "average balances ÷ (COGS or revenue) × 365")
put(P, "P4-05", "Inventory turns", fmt(cogs4 / ((inv_o + inv_c) / 2), 4), "COGS ÷ average inventory")
age = [F("3.2"), F("2.4"), F("1.8"), F("1.0")]
assert sum(age) == inv_c
put(P, "P4-06", "Inventory > 180 days / > 365 days (share of closing, at cost)",
    f"{fmt((age[2] + age[3]) / inv_c, 2, True)} / {fmt(age[3] / inv_c, 2, True)}", "from the ageing report")
op_cash, ebitda = F(12), F("-3.2")
d_inv, d_ar, d_ap = -(inv_c - inv_o), -(ar_c - ar_o), ap_c - ap_o
cfo = ebitda + d_inv + d_ar + d_ap
capex = F("-0.8")
fcf = cfo + capex
eq, debt, intr = F(5), F("-0.5"), F("-0.3")
cff = eq + debt + intr
net_move = fcf + cff
close_cash = op_cash + net_move
put(P, "P4-07", "Cash bridge (₹ Cr)", f"open {fmt(op_cash)} + EBITDA {fmt(ebitda)} + ΔNWC {fmt(d_inv + d_ar + d_ap)} = CFO {fmt(cfo)}; "
    f"capex {fmt(capex)} → FCF {fmt(fcf)}; CFF {fmt(cff)} (equity {fmt(eq)}, debt {fmt(debt)}, interest {fmt(intr)}); "
    f"net movement {fmt(net_move)}; close {fmt(close_cash)}", "balance-sheet cash 9.80 → bridge residual 0.00")
put(P, "P4-08", "Monthly operating burn / FCF burn / net cash movement (FY average, ₹ Cr)",
    f"{fmt(-cfo / 12, 4)} / {fmt(-fcf / 12, 4)} / {fmt(net_move / 12, 4)}", "three distinct measures; net movement includes financing")
t3 = (F("0.70") + F("0.62") + F("0.66")) / 3
put(P, "P4-09", "Runway on trailing-3-month FCF burn (months)", fmt(close_cash / t3, 4), "9.80 ÷ 0.66")
put(P, "P4-10", "Runway on FY-average FCF burn (months)", fmt(close_cash / (-fcf / 12), 4), "")
put(P, "P4-11", "Unadjusted cash-balance 'runway' (months) — NOT reported as runway", fmt(close_cash / ((op_cash - close_cash) / 12), 4),
    "includes ₹5 Cr equity raised; engine flags FINANCING_IN_WINDOW and refuses this method")
put(P, "P4-12", "FY2026 revenue with 9 of 12 months present", "unavailable (missing FM 2026-01..03)", "YTD 9M shown as YTD only")

# =====================================================================================================
# P5 Orbit Pet Nutrition: cap table, rounds and returns (INR company, USD-reporting fund "Fund F")
# =====================================================================================================
P = "P5"
CR = 10 ** 7
price_q = Decimal("0.0001")  # price per share rounded half-up to 4 dp; shares rounded down; cash residual refunded


def price(pre, fd):
    return F(str((D(F(pre, fd))).quantize(price_q, rounding=ROUND_HALF_UP)))


def shares(amount, px):
    s = math.floor(F(amount) / px)
    return s, F(amount) - s * px


common = {"Founder A": 5220000, "Founder B": 3480000}
C = sum(common.values())
# Seed (2023-04-03): pre-money ₹60 Cr incl. new pool sized to 10% post (pool in pre-money);
# note ₹2 Cr, cap ₹40 Cr on the same pre-money FD base, 20% discount; investors Fund F ₹10 Cr, S2 ₹5 Cr.
pool_seed = F(13, 87) * C  # closed form: P = 0.10 × (C + P) × 1.3 (see design §6.7)
assert pool_seed.denominator == 1
pool_seed = int(pool_seed)
p_seed = price(60 * CR, C + pool_seed)
conv_px = min(price(40 * CR, C + pool_seed), F(str(D(p_seed * F(8, 10)).quantize(price_q, rounding=ROUND_HALF_UP))))
note_sh, note_res = shares(2 * CR, conv_px)
f_seed, f_res = shares(10 * CR, p_seed)
s2_seed, s2_res = shares(5 * CR, p_seed)
cap = dict(common)
cap.update({"ESOP pool": pool_seed, "Seed: Fund F": f_seed, "Seed: S2": s2_seed, "Seed: note holder": note_sh})
post_seed = sum(cap.values())
put(P, "P5-01", "Seed price / note conversion price (₹ per share)", f"{fmt(p_seed, 4)} / {fmt(conv_px, 4)}",
    "₹60 Cr ÷ (common + pool); cap price ₹40 Cr ÷ same base < 80% of round price")
put(P, "P5-02", "Seed shares: pool / Fund F / S2 / note", f"{pool_seed:,} / {f_seed:,} / {s2_seed:,} / {note_sh:,}",
    f"residual cash refunded: Fund F ₹{fmt(f_res)}, S2 ₹{fmt(s2_res)}, note ₹{fmt(note_res)}")
put(P, "P5-03", "Post-seed fully diluted shares; pool %", f"{post_seed:,}; {fmt(F(pool_seed, post_seed), 6, True)}",
    "pool target 10% met to within one share after rounding down investor shares")
put(P, "P5-04", "Post-seed ownership Fund F / Founder A", f"{fmt(F(f_seed, post_seed), 4, True)} / "
    f"{fmt(F(common['Founder A'], post_seed), 4, True)}", "")
# Series A (2024-10-01): pre ₹180 Cr; pool topped up to 12% post in the pre-money; new money ₹45 Cr:
# A1 ₹36 Cr, Fund F exercises pro-rata = FD% before round × round size (rounded down to ₹1), S3 takes the rest.
fd_pre = post_seed
ff_pct = F(f_seed, fd_pre)
ff_prorata = math.floor(ff_pct * 45 * CR)
# Solve pool top-up T: (pool_seed + T) = 12% × post, post = (fd_pre + T) + new shares, price = 180 Cr ÷ (fd_pre + T)
# new shares = 45 Cr ÷ price = (45/180)(fd_pre + T) → post = 1.25 (fd_pre + T)
T = F(12, 100) * F(5, 4) * fd_pre - pool_seed
T = T / (1 - F(12, 100) * F(5, 4))
T = math.ceil(T)  # round the top-up up so the pool is not below target
p_a = price(180 * CR, fd_pre + T)
a1, a1r = shares(36 * CR, p_a)
ffa, ffar = shares(ff_prorata, p_a)
s3, s3r = shares(45 * CR - 36 * CR - ff_prorata, p_a)
cap["ESOP pool"] += T
cap.update({"Series A: A1": a1, "Series A: Fund F": ffa, "Series A: S3": s3})
post_a = sum(cap.values())
put(P, "P5-05", "Series A pool top-up / price (₹)", f"{T:,} / {fmt(p_a, 4)}", "pool 12% of post, created in pre-money")
put(P, "P5-06", "Fund F pro-rata amount (₹) and shares", f"{fmt(ff_prorata)} → {ffa:,} shares (residual ₹{fmt(ffar)})",
    f"FD ownership before round {fmt(ff_pct, 6, True)} × ₹45 Cr")
put(P, "P5-07", "Post-A FD shares; Fund F ownership; pool %", f"{post_a:,}; "
    f"{fmt(F(f_seed + ffa, post_a), 4, True)}; {fmt(F(cap['ESOP pool'], post_a), 4, True)}", "")
# Assumed Series B (2026-07-01, projection, assumption-dependent): pre ₹500 Cr, ₹100 Cr from B1, no pool top-up,
# Fund F does not participate.
p_b = price(500 * CR, post_a)
b1, b1r = shares(100 * CR, p_b)
cap["Series B: B1 (assumed)"] = b1
post_b = sum(cap.values())
ff_sh = f_seed + ffa
put(P, "P5-08", "ASSUMED Series B price / Fund F ownership after B", f"{fmt(p_b, 4)} / {fmt(F(ff_sh, post_b), 4, True)}",
    "dilution path: seed → A → B (assumption)")
# Exit waterfall (2029-03-31). Classes: B 1x non-participating senior; A 1x non-participating; Seed (incl. note)
# 1x participating, capped at 3x OIP; common (founders + all options exercised at strike ₹10, proceeds added).
OIP = {"B": p_b, "A": p_a, "Seed": p_seed}
cls = {"B": b1, "A": a1 + ffa + s3, "Seed": f_seed + s2_seed + note_sh}
opts = cap["ESOP pool"]
common_sh = C + opts
strike = 10


def waterfall(equity):
    """Return payouts per class for the best-response conversion equilibrium (deterministic search)."""
    pot0 = equity + opts * strike

    def run(conv):
        pot = pot0
        pay = {k: F(0) for k in ("B", "A", "Seed", "Common")}
        for k in ("B", "A", "Seed"):  # preference seniority: B, then A, then Seed
            if not conv[k]:
                take = min(pot, cls[k] * OIP[k])
                pay[k] += take
                pot -= take
        # participation: common, converted non-participating classes, and Seed (participating either way)
        part = {"Common": common_sh, "Seed": cls["Seed"]}
        part.update({k: cls[k] for k in ("B", "A") if conv[k]})
        tot = sum(part.values())
        alloc = {k: pot * v / tot for k, v in part.items()}
        capv = 3 * cls["Seed"] * OIP["Seed"]
        if not conv["Seed"] and pay["Seed"] + alloc["Seed"] > capv:
            # cap binds: Seed takes exactly the cap; the rest of the pot goes to the other participants
            rest = pot - (capv - pay["Seed"])
            pay["Seed"] = F(capv)
            others = {k: v for k, v in part.items() if k != "Seed"}
            ot = sum(others.values())
            for k, v in others.items():
                pay[k] += rest * v / ot
        else:
            for k, v in alloc.items():
                pay[k] += v
        return pay

    best = None
    for combo in itertools.product((False, True), repeat=3):
        conv = dict(zip(("B", "A", "Seed"), combo))
        pay = run(conv)
        stable = True
        for k in ("B", "A", "Seed"):
            alt = dict(conv)
            alt[k] = not alt[k]
            if run(alt)[k] > pay[k]:
                stable = False
                break
        if stable:
            best = (conv, pay)
            break
    assert best is not None
    conv, pay = best
    assert sum(pay.values()) == pot0, (sum(pay.values()), pot0)
    return conv, pay


exits = {"Base": F(1200 * CR), "Downside": F(300 * CR), "Bust": F(60 * CR)}
net_debt = F(10 * CR)
fx = {date(2023, 4, 3): F(82), date(2024, 10, 1): F(84), date(2029, 3, 31): F(92)}  # ₹ per USD, test parameters
inv_dates = [(date(2023, 4, 3), -F(f_seed) * p_seed), (date(2024, 10, 1), -F(ffa) * p_a)]


SCAN_LO, SCAN_HI, SCAN_STEP = Decimal("-0.99"), Decimal(100), Decimal("0.005")
R_TOL = Decimal("1e-15")      # bracket width at which bisection stops
RESID_REL = Decimal("1e-20")  # |NPV(root)| must be <= RESID_REL * sum(|cf|)


def xirr_detail(flows):
    """Every real root of NPV(r) = sum cf/(1+r)^(days/365) on [-0.99, 100].

    1. sign-change scan on a fixed grid, each bracket bisected to R_TOL;
    2. touch-root search: interior local minima of |NPV| on the grid are refined by golden-section search and
       accepted when |NPV| <= RESID_REL * sum|cf| (roots of even multiplicity have no sign change);
    3. residual check on every root;
    4. Laguerre/Descartes rule of signs: roots found <= sign changes in the flow sequence, with the same parity
       counting multiplicity; otherwise the search is reported as incomplete.
    """
    t0 = flows[0][0]
    fl = [(Decimal((d - t0).days) / Decimal(365), D(cf)) for d, cf in flows]
    scale = sum(abs(cf) for _, cf in fl)

    def npv(r):
        lr = (1 + r).ln()
        return sum(cf * (-(t * lr)).exp() for t, cf in fl)

    n = int((SCAN_HI - SCAN_LO) / SCAN_STEP)
    grid = [SCAN_LO + SCAN_STEP * i for i in range(n + 1)]
    vals = [npv(g) for g in grid]
    roots = []
    for i in range(1, len(grid)):
        a, b, fa, fb = grid[i - 1], grid[i], vals[i - 1], vals[i]
        if fb == 0:
            roots.append((b, 1))
        elif fa * fb < 0:
            while b - a > R_TOL:
                m = (a + b) / 2
                fm = npv(m)
                if fa * fm <= 0:
                    b = m
                else:
                    a, fa = m, fm
            roots.append(((a + b) / 2, 1))
    gr = (Decimal(5).sqrt() - 1) / 2
    for i in range(1, len(grid) - 1):
        if vals[i] != 0 and abs(vals[i]) <= abs(vals[i - 1]) and abs(vals[i]) <= abs(vals[i + 1]) \
                and vals[i - 1] * vals[i] > 0 and vals[i] * vals[i + 1] > 0:
            a, b = grid[i - 1], grid[i + 1]
            while b - a > R_TOL:
                c, d = b - gr * (b - a), a + gr * (b - a)
                if abs(npv(c)) < abs(npv(d)):
                    b = d
                else:
                    a = c
            m = (a + b) / 2
            if abs(npv(m)) <= RESID_REL * scale:
                roots.append((m, 2))
    roots.sort()
    signs = [cf for _, cf in fl if cf != 0]
    changes = sum(1 for x, y in zip(signs, signs[1:]) if (x > 0) != (y > 0))
    mult = sum(k for _, k in roots)
    complete = mult <= changes and (changes - mult) % 2 == 0
    resid = [abs(npv(r)) / scale for r, _ in roots]
    return [r for r, _ in roots], changes, complete, resid


def xirr(flows):
    return xirr_detail(flows)[0]

for name, ev in exits.items():
    equity = max(ev - net_debt, F(0))
    conv, pay = waterfall(equity)
    ff_part = (pay["Seed"] * F(f_seed, cls["Seed"])) + (pay["A"] * F(ffa, cls["A"]))
    invested = -sum(cf for _, cf in inv_dates)
    moic = ff_part / invested
    flows = inv_dates + [(date(2029, 3, 31), ff_part)]
    irr = xirr(flows)
    usd_inv = sum(-cf / fx[d] for d, cf in inv_dates)
    usd_moic = (ff_part / fx[date(2029, 3, 31)]) / usd_inv
    irr_usd = xirr([(d, cf / fx[d]) for d, cf in flows])
    irr_s = lambda rs: (fmt(rs[0], 4, True) if len(rs) == 1 else  # noqa: E731
                        "unavailable: no sign change (total loss)" if not rs else f"ambiguous {rs}")
    put(P, f"P5-{name}", f"Exit {name}: EV ₹{fmt(ev / CR, 0)} Cr, net debt ₹10 Cr",
        f"conversions B/A/Seed = {conv['B']}/{conv['A']}/{conv['Seed']}; Fund F proceeds ₹{fmt(ff_part)}; "
        f"gross MOIC (INR) {fmt(moic, 4)}x; XIRR (INR) {irr_s(irr)}; "
        f"gross MOIC (USD) {fmt(usd_moic, 4)}x; XIRR (USD) {irr_s(irr_usd)}",
        "B 1x NP senior; A 1x NP; Seed 1x participating capped 3x; options exercised at ₹10; FX test parameters")

# Edge cases for the IRR solver
mr = xirr([(date(2021, 1, 1), F(-100)), (date(2022, 1, 1), F(230)), (date(2023, 1, 1), F(-132))])
put(P, "P5-20", "Multiple-root flows −100 / +230 / −132 (annual, 365-day years)",
    "roots: " + ", ".join(fmt(r, 4, True) for r in mr) + " → IRR NOT REPORTED (ambiguous); MOIC and NPV profile shown",
    "two sign changes; engine reports every root and refuses a single IRR")
nr = xirr([(date(2021, 1, 1), F(-100)), (date(2022, 1, 1), F(250)), (date(2023, 1, 1), F(-160))])
put(P, "P5-21", "No-root flows −100 / +250 / −160", "roots: none → IRR unavailable (NO_REAL_ROOT)", f"found {len(nr)}")
dbl, ch_, comp_, res_ = xirr_detail([(date(2021, 1, 1), F(-100)), (date(2022, 1, 1), F("224.68")),
                                     (date(2023, 1, 1), F("-126.202756"))])
put(P, "P5-23", "Double (touch) root −100 / +224.68 / −126.202756 (365-day years)",
    "root " + ", ".join(fmt(r, 4, True) for r in dbl) + f" found by the touch-root search (no sign change across it); "
    f"sign changes {ch_}, multiplicity 2 → search complete = {comp_}; relative residual {max(res_):.1E}",
    "a sign-change scan alone would report NO_REAL_ROOT; reported as a repeated root, IRR shown with REPEATED_ROOT note")
irreg = xirr([(date(2024, 1, 15), F(-1000)), (date(2024, 3, 1), F(-500)), (date(2025, 2, 28), F(300)),
              (date(2026, 6, 30), F(1800))])
put(P, "P5-22", "Irregular dates −1,000 (2024-01-15), −500 (2024-03-01), +300 (2025-02-28), +1,800 (2026-06-30)",
    "XIRR " + ", ".join(fmt(r, 6, True) for r in irreg), "actual/365, first flow date as t0")

# =====================================================================================================
# Parity anchors: legacy engine (diligence/financials.py) definitions on P1 inputs
# =====================================================================================================
P = "Parity"
put(P, "PA-01", "gross_margin (legacy (revenue − cogs) ÷ revenue) = CM1 % (new)",
    fmt(F(net_rev - cogs - return_writeoff, net_rev), 6, True), "same definition → must match exactly")
put(P, "PA-02", "cac (legacy marketing ÷ new customers) = blended CAC (new)", fmt(cac, 6), "same definition → must match")
put(P, "PA-03", "aov (legacy revenue ÷ orders) = AOV on kept orders (new)", fmt(F(net_rev, kept), 6),
    "matches only when 'orders' means kept orders; the engine records which")
legacy_cm = F(net_rev - (cogs + return_writeoff) - fulfil - (perf_mkt + brand_mkt), net_rev)
put(P, "PA-04", "contribution_margin (legacy: revenue − cogs − fulfillment_cost − marketing) with fulfillment_cost = pick-pack only",
    fmt(legacy_cm, 4, True) + f" vs new CM3 {fmt(F(cm3, net_rev), 4, True)}",
    "different definition → legacy metric retired from the memo, never shown beside CM3")

legacy_amt = net_rev - (cogs + return_writeoff) - fulfil - (perf_mkt + brand_mkt)
put(P, "PA-05", "Legacy contribution_margin amount (₹)", fmt(legacy_amt),
    "8,700,000 − cogs 3,516,000 − fulfillment_cost 384,000 − marketing_spend 2,500,000")
put(P, "PA-06", "v2 CM3 amount (₹)", fmt(cm3), "CM1 − every CM2 component − marketing (D2C profile)")
items = (("Packaging", pack_c), ("Forward shipping", fwd_ship), ("RTO reverse shipping", rto_ship),
         ("Customer-return reverse shipping", ret_ship), ("Payment gateway fees", pg_fee), ("COD fees", cod_fee))
for i, (nm, v) in enumerate(items, 7):
    put(P, f"PA-{i:02d}", f"Bridge item: {nm} (in v2 CM3, absent from legacy)", f"{fmt(v)} ({fmt(F(v, net_rev), 4, True)} of revenue)", "")
gap = legacy_amt - cm3
assert gap == sum(v for _, v in items)
put(P, "PA-13", "Bridge total = legacy − v2 (₹; margin points)", f"{fmt(gap)}; {fmt(F(gap, net_rev), 4, True)}",
    "exact: 26.4368% − 21.2281% = 5.2086% (each display rounded separately); residual 0.00")

lines = ["# Phase 2 synthetic packs: independently calculated expected results", "",
         "Generated by `docs/phase2/reference_expected.py` (standard library only; `Fraction` for exact results, "
         "60-digit `Decimal` for XIRR and confidence intervals). All companies, figures, rates and dates are fictional "
         "test parameters. Display values are rounded half-up; golden tests compare exact values.", ""]
cur = None
for pack, rid, metric, value, note in ROWS:
    if pack != cur:
        lines += ["", f"## {pack}", "", "| ID | Metric | Expected | Basis / note |", "|---|---|---|---|"]
        cur = pack
    lines.append(f"| {rid} | {metric} | {value} | {note} |")
OUT.write_text("\n".join(lines) + "\n")
print(OUT, len(ROWS), "rows")
