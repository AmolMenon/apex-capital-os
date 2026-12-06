"""Synthetic consumer-company data room for the Phase 4 diligence workflow.

"Brightleaf Oat Co." and every person, company, figure and study below are
fictional. Deliberate properties exercised by the tests and the demo:
* the pitch deck overstates FY2025 revenue (4.2M) and active customers (62,000)
  versus the financial workbook (3,600,000 and 58,000): figure contradictions;
* the deck's 45% repeat claim versus 17,980 / 58,000 repeat customers (31%);
* the deck's SAM (6.5B, management estimate) versus a third-party category
  figure of 5.1B;
* no cash balance anywhere: runway cannot be computed (critical gap);
* single co-packer dependency, and the COO previously worked at that co-packer.
Test-only module.
"""
from __future__ import annotations

import io

COMPANY = "Brightleaf Oat Co."

DECK_SLIDES = [
    ("Brightleaf Oat Co.", ["Better-for-you oat snacks sold direct to consumers and in grocery.",
                            "Founded in 2021, headquartered in Portland, Oregon."]),
    ("Traction", ["FY2025 revenue of $4.2M, up 180% year on year.",
                  "62,000 active customers in FY2025.",
                  "45% of customers buy again within 90 days."]),
    ("Market", ["US better-for-you snacking is a $38B TAM (management estimate).",
                "Oat-based snacks are a $6.5B SAM (management estimate)."]),
    ("Competition", ["Competitors include Oatful and Crunchwell.",
                     "Brightleaf is priced 15% below Oatful with twice the protein per serving."]),
    ("Team", ["Maya Chen, CEO: eight years as snacks category manager at FreshMart.",
              "Daniel Okafor, COO: six years running operations at PackRight Foods."]),
    ("The round", ["Raising $6M Series A at a $24M pre-money valuation.",
                   "Use of funds: grocery expansion and performance marketing."]),
    ("Product range", ["Oat snacks, plus two oat drinks launched in 2025: Brightleaf Barista and Oat Milk Original.",
                       "In oat drinks we compete with Avenly and PureGrain."]),
]

PNL = [("Metric", "FY2024", "FY2025"),
       ("Revenue (USD)", 1500000, 3600000),
       ("COGS (USD)", 870000, 1980000),
       ("Gross profit (USD)", 630000, 1620000),
       ("Marketing spend (USD)", 520000, 1260000),
       ("Fulfilment cost (USD)", 210000, 468000),
       ("Net income (USD)", -640000, -910000)]

CUSTOMERS = [("Metric", "FY2024", "FY2025"),
             ("New customers", 21000, 42000),
             ("Active customers", 30000, 58000),
             ("Repeat customers", 8400, 17980),
             ("Orders", 61000, 120000)]

BIOS = [
    ("Founders", True),
    ("Maya Chen (CEO) spent eight years as snacks category manager at FreshMart, a regional grocery chain.", False),
    ("Daniel Okafor (COO) spent six years running operations at PackRight Foods, a contract manufacturer.", False),
    ("Operations", True),
    ("All Brightleaf products are manufactured by a single co-packer, PackRight Foods, under a contract that "
     "renews annually.", False),
    ("The company has eleven employees and plans to hire a head of retail sales after the round.", False),
]

SURVEY = [
    ("Customer research 2025", True),
    ("Survey of 1,200 Brightleaf customers conducted in October 2025.", False),
    ("38% of respondents cite price as the main reason they buy Brightleaf.", False),
    ("Returns and refunds were 4.1% of orders in FY2025; the top complaint is product arriving crumbled.", False),
    ("Category context", True),
    ("Northfield Research (third-party category study, 2025): US oat-based snack sales were $5.1B in 2024, "
     "growing 9% a year.", False),
    ("Oatful cut prices by 10% in Q3 2025 in its two largest grocery accounts.", False),
]


def deck() -> bytes:
    from pptx import Presentation

    prs = Presentation()
    for title, bullets in DECK_SLIDES:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = "\n".join(bullets)
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def financials() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "P&L"
    for row in PNL:
        ws.append(list(row))
    ws2 = wb.create_sheet("Customers")
    for row in CUSTOMERS:
        ws2.append(list(row))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _docx(paragraphs) -> bytes:
    import docx

    d = docx.Document()
    for text, heading in paragraphs:
        if heading:
            d.add_heading(text, level=1)
        else:
            d.add_paragraph(text)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def files() -> list[tuple[str, bytes]]:
    return [("Brightleaf_pitch_deck.pptx", deck()),
            ("Brightleaf_financials_FY2024_FY2025.xlsx", financials()),
            ("Brightleaf_founder_bios.docx", _docx(BIOS)),
            ("Brightleaf_customer_research_2025.docx", _docx(SURVEY))]
