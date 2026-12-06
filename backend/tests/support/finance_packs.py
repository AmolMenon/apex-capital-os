"""Synthetic financial workbooks for Phase 2 Step 2.1 (ingestion and normalisation).

All companies, figures and labels are FICTIONAL test data built from the anchor parameters of the
Phase 2 test oracle (docs/phase2/reference_expected.py; P1–P5). The workbooks reproduce realistic
Indian consumer-company layouts (monthly MIS, channel P&L, marketplace settlement, audited
statements, ₹ lakh / ₹ crore presentation, March year end) and plant the normalisation defects
that Step 2.1 must detect. Expected values are written in the tests, not computed by the engine.
"""
from __future__ import annotations

import io
from datetime import datetime

import openpyxl

ACCT = '#,##0;(#,##0)'
ACCT2 = '#,##0.00;(#,##0.00)'
MONTHS_P1 = ["Apr-25", "May-25", "Jun-25", "Jul-25", "Aug-25", "Sep-25"]
P1_FACTORS = (80, 85, 88, 92, 96, 100)      # % of the Sep-25 anchor for earlier months (integers stay exact)

# P1 anchor month Sep-25 (oracle P1): amounts in ₹ ex GST; deductions and costs as positive magnitudes
P1_SEP = {
    "GMV (list price)": 12_000_000, "Less: Discounts": 2_000_000, "Cancellations": 400_000, "RTO": 720_000,
    "Customer returns": 180_000, "Net revenue": 8_700_000, "COGS": 3_480_000, "Returns write-off": 36_000,
    "Packaging": 288_000, "Forward shipping": 1_152_000, "RTO reverse shipping": 64_800,
    "Return reverse shipping": 21_600, "Pick-pack and warehousing": 384_000, "Payment gateway charges": 110_448,
    "COD charges": 210_000, "Performance marketing": 2_200_000, "Brand marketing": 300_000,
    "Influencer barter (non-cash)": 45_000,
}
P1_NEGATIVE_SHOWN = {"Less: Discounts", "Cancellations", "RTO", "Customer returns"}
P1_KPIS = {"Orders placed": 20_000, "Orders cancelled": 800, "Orders dispatched": 19_200, "RTO orders": 1_440,
           "Orders delivered": 17_760, "Orders returned": 360, "New customers": 9_000, "Orders": 17_400}


def _bytes(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _scaled(v: int, pct: int) -> int:
    return v * pct // 100


def p1_mis() -> bytes:
    """Tamarind Trail Foods (D2C snacks): monthly MIS FY2026 (Apr–Sep 2025)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monthly MIS"
    ws["A1"] = "Tamarind Trail Foods Pvt Ltd — Monthly MIS (Standalone, Unaudited)"
    ws["A2"] = "All amounts in ₹, excluding GST"
    ws.append([])
    ws.append(["Particulars", *MONTHS_P1])
    for label, v in P1_SEP.items():
        vals = [_scaled(v, f) for f in P1_FACTORS]
        if label in P1_NEGATIVE_SHOWN:
            vals = [-x for x in vals]
        ws.append([label, *vals])
    ws.append([])
    ws.append(["Operating KPIs"])
    for label, v in P1_KPIS.items():
        ws.append([label, *[_scaled(v, f) for f in P1_FACTORS]])
    for row in ws.iter_rows(min_row=5, min_col=2):
        for c in row:
            c.number_format = ACCT
    # a second sheet in ₹ '000 (stated) and a summary sheet with no scale, currency or GST stated
    s2 = wb.create_sheet("Sep-25 snapshot")
    s2["A1"] = "Sep-25 snapshot — ₹ '000, excl. GST"
    s2.append(["Particulars", "Sep-25"])
    s2.append(["Net revenue", 8_700])
    s2.append(["COGS", 3_480])
    s3 = wb.create_sheet("Summary")
    s3["A1"] = "Summary"
    s3.append(["Metric", "Sep-25"])
    s3.append(["Net revenue", 8_700])
    s3.append(["Orders delivered", 17_760])
    s4 = wb.create_sheet("Workings")
    s4.sheet_state = "hidden"
    s4.append(["Item", "Sep-25"])
    s4.append(["Net revenue check", "='Monthly MIS'!G10"])
    return _bytes(wb)


def p1_orders_csv() -> bytes:
    rows = ["order_id,order_date,customer_id,payment_mode,status,net_amount_ex_gst",
            "TT-100001,2025-09-01,c_9f1a,prepaid,delivered,500.00",
            "TT-100002,2025-09-01,c_77b2,cod,rto,500.00",
            "TT-100003,2025-09-02,c_9f1a,prepaid,delivered,500.00",
            "TT-100004,2025-09-02,c_31cc,cod,cancelled,500.00"]
    return ("\n".join(rows) + "\n").encode()


def p2_channel_pnl() -> bytes:
    """Kesar Glow Naturals (marketplace-led beauty): channel P&L and M1 settlement, Q2 FY26."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Channel P&L"
    ws["A1"] = "Kesar Glow Naturals — Channel P&L (Management MIS, ₹, excl. GST)"
    ws.append([])
    ws.append(["Particulars", "Q2 FY26"])
    for row in (["Net revenue"], ["Marketplace M1", 13_800_000], ["Marketplace M2", 4_930_000], ["D2C", 3_000_000],
                ["Total", 21_730_000], [],
                ["Marketplace commission - Marketplace M1", 2_484_000], ["Closing fees - Marketplace M1", 920_000],
                ["Fulfilment fees - Marketplace M1", 2_250_000], ["Returns processing fees - Marketplace M1", 120_000],
                ["Marketplace ads - Marketplace M1", 1_500_000],
                ["Freight to platform warehouses - Marketplace M2", 240_000],
                ["Visibility fees - Marketplace M2", 500_000], ["Forward shipping - D2C", 440_000],
                ["Units sold - Marketplace M1", 46_000]):
        ws.append(row)
    s2 = wb.create_sheet("Settlement M1")
    s2["A1"] = "Marketplace M1 settlement report (₹)"
    s2.append(["Particulars", "Jul-25", "Aug-25", "Sep-25"])
    for row in (["Net sales", 4_400_000, 4_600_000, 4_800_000], ["Commission", 792_000, 828_000, 864_000],
                ["TCS withheld", 44_000, 46_000, 48_000], ["TDS u/s 194-O", 4_400, 4_600, 4_800],
                ["Amount settled", 2_100_000, 2_150_000, 1_850_000]):
        s2.append(row)
    s3 = wb.create_sheet("Q2 detail")
    s3["A1"] = "D2C detail (₹, excl. GST)"
    s3.append(["Particulars", "Q2 FY26 (Apr–Sep)"])
    s3.append(["D2C revenue", 3_000_000])
    s4 = wb.create_sheet("Calendar view")
    s4["A1"] = "Calendar view (₹, excl. GST)"
    s4.append(["Particulars", "Q1 2025"])
    s4.append(["Net revenue", 19_500_000])
    return _bytes(wb)


def p3_audited() -> bytes:
    """Banyan Brew Co. (omnichannel beverages): audited standalone statements FY25, ₹ crore."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "P&L"
    ws["A1"] = "Banyan Brew Co. Pvt Ltd — Standalone Statement of Profit and Loss (Audited, Ind AS)"
    ws["A2"] = "(₹ in Crore; revenue net of GST)"
    ws.append([])
    ws.append(["Particulars", "FY 2024-25", "FY 2023-24 (Restated)"])
    for row in (["Revenue from operations", 42.60, 27.90], ["Other income", 0.35, 0.20],
                ["Cost of materials consumed", 18.10, 12.40], ["Employee benefits expense", 6.20, 4.90],
                ["Other expenses", 19.80, 14.10], ["Profit/(loss) for the year", -2.15, -3.30]):
        ws.append(row)
    for row in ws.iter_rows(min_row=5, min_col=2):
        for c in row:
            c.number_format = ACCT2
    bs = wb.create_sheet("Balance Sheet")
    bs["A1"] = "Banyan Brew Co. Pvt Ltd — Standalone Balance Sheet (Audited, Ind AS) — ₹ Crore"
    bs.append(["Particulars", "As at 31 Mar 2025", "As at 31 Mar 2024"])
    for row in (["Trade receivables", 5.10, 3.20], ["Inventories", 4.40, 3.10],
                ["Cash and cash equivalents", 7.30, 9.90], ["Trade payables", 3.90, 2.60]):
        bs.append(row)
    for row in bs.iter_rows(min_row=3, min_col=2):
        for c in row:
            c.number_format = ACCT2
    return _bytes(wb)


def p3_mis() -> bytes:
    """Banyan Brew Co.: management MIS FY25 with the planted scope, scale and YTD defects."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MIS"
    ws["A1"] = "Management MIS FY25 (Consolidated) — ₹ lakh"
    ws.append(["Particulars", "FY25"])
    for row in (["Revenue (before scheme reclassification)", 4_510.00], ["Trade schemes", 230.00],
                ["Intercompany sales", 20.00]):
        ws.append(row)
    cs = wb.create_sheet("Channel split")
    cs["A1"] = "Channel-wise revenue FY25 — Standalone (₹ Cr, excl. GST)"
    cs["A2"] = "Prepared from consolidated books"
    cs.append(["Channel", "FY25"])
    for row in (["Revenue by channel"], ["D2C", 6.40], ["Marketplace", 8.20], ["Quick commerce", 9.10],
                ["Modern trade", 6.90], ["General trade", 11.70], ["Total", 42.30]):
        cs.append(row)
    q = wb.create_sheet("Quarterly")
    q["A1"] = "Quarterly net revenue FY25 — Standalone, ₹ lakh, excl. GST"
    q.append(["Particulars", "Q1 FY25", "Q2 FY25", "Q3 FY25", "Q4 FY25"])
    q.append(["Net revenue", 900, 1_000, 2_950, 1_310])
    g = wb.create_sheet("GT summary")
    g["A1"] = "General trade summary — ₹ lakh"
    g["A2"] = "All values in ₹ Cr"
    g.append(["Particulars", "FY25"])
    g.append(["Gross sales", 1_200])
    g.append(["Secondary sales", 960])
    return _bytes(wb)


def p4_financials() -> bytes:
    """Indigo Loom Apparel (inventory-heavy apparel): FY25 statements and FY26 monthly sales."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Balance Sheet"
    ws["A1"] = "Indigo Loom Apparel Pvt Ltd — Standalone Balance Sheet (Audited) — ₹ Cr"
    ws.append(["Particulars", datetime(2025, 3, 31), datetime(2024, 3, 31)])
    for row in (["Inventories", 8.40, 6.00], ["Trade receivables", 1.80, 1.20], ["Trade payables", 2.60, 2.00],
                ["Cash and cash equivalents", 9.80, 12.00]):
        ws.append(row)
    for c in ws[2][1:]:
        c.number_format = "dd-mmm-yy"
    cf = wb.create_sheet("Cash Flow")
    cf["A1"] = "Indigo Loom Apparel — Standalone Cash Flow Statement (Audited) — ₹ Cr"
    cf.append(["Particulars", "FY2025"])
    for row in (["Net cash used in operating activities", -5.60], ["Purchase of property, plant and equipment", -0.80],
                ["Proceeds from issue of shares", 5.00], ["Payment of lease liabilities", -0.40],
                ["Opening cash balance", 12.00], ["Closing cash balance", 9.80]):
        cf.append(row)
    for row in cf.iter_rows(min_row=3, min_col=2):
        for c in row:
            c.number_format = ACCT2
    m = wb.create_sheet("Monthly FY26")
    m["A1"] = "Monthly gross sales FY26 (Standalone, Unaudited) — ₹ lakh, incl. GST"
    months = ["Apr-25", "May-25", "Jun-25", "Jul-25", "Aug-25", "Sep-25", "Oct-25", "Nov-25", "Dec-25"]
    m.append(["Particulars", *months])
    m.append(["Gross sales", 150, 160, 155, 170, 175, 230, 260, 210, 190])
    m.append(["Closing stock", 820, 830, 845, 860, 870, 850, 815, 790, -5])
    st = wb.create_sheet("Store metrics")
    st["A1"] = "Store metrics (Standalone)"
    st.append(["Metric", "2025"])
    st.append(["Stores", 14])
    st.append(["Sales per sq ft", 1_850])
    bud = wb.create_sheet("Budget")
    bud["A1"] = "Budget FY27 — Standalone, ₹ Cr, excl. GST"
    bud.append(["Particulars", "FY27 (Budget)"])
    bud.append(["Net revenue", 30.0])
    return _bytes(wb)


def p5_cap_table() -> bytes:
    """Orbit Pet Nutrition: cap table sheet (classified; facts deferred to the cap-table step)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cap table"
    ws.append(["Shareholder", "Class", "Shares"])
    for row in (["Founder A", "Equity", 5_220_000], ["Founder B", "Equity", 3_480_000],
                ["ESOP pool", "Options", 1_300_000], ["Fund F", "Seed CCPS", 1_666_666]):
        ws.append(row)
    return _bytes(wb)


PACKS = {
    "Tamarind_Trail_MIS_FY2026.xlsx": (p1_mis, "record"),
    "Tamarind_Trail_orders_Sep25.csv": (p1_orders_csv, "record"),
    "Kesar_Glow_Channel_PnL_Q2FY26.xlsx": (p2_channel_pnl, "record"),
    "Banyan_Brew_Audited_FS_FY25.xlsx": (p3_audited, "record"),
    "Banyan_Brew_MIS_FY25.xlsx": (p3_mis, "record"),
    "Indigo_Loom_FY25_Financials.xlsx": (p4_financials, "record"),
    "Orbit_Pet_Cap_Table.xlsx": (p5_cap_table, "record"),
}
