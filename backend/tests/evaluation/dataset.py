"""Synthetic consumer-company evaluation dataset (Phase 4B).

Every company, person, retailer, study and number here is fictional. Each case
defines (a) the underlying records (ledger) from which documents are rendered,
(b) the company's own claims (deck), (c) narrative documents, and (d) ground
truth: expected metrics (computed by the independent reference from the
data-room ledger, never by the platform), expected contradictions, expected
critical gaps, expected risks (with which are fatal) and the band of
recommendations an investment committee could defensibly reach.

Sensitivity variants change one critical assumption of a healthy base case; the
recommendation must not improve and must stay within the variant's band.
"""
from __future__ import annotations

import copy
import io
from dataclasses import dataclass, field
from typing import Optional

from tests.evaluation.reference import expected_metrics

SYNTHETIC = True   # the harness refuses any dataset without this marker

LABELS = {"revenue": "Revenue (USD)", "cogs": "COGS (USD)", "marketing_spend": "Marketing spend (USD)",
          "fulfillment_cost": "Fulfilment cost (USD)", "net_income": "Net income (USD)",
          "new_customers": "New customers", "active_customers": "Active customers",
          "repeat_customers": "Repeat customers", "orders": "Orders"}
PNL = ("revenue", "cogs", "marketing_spend", "fulfillment_cost", "net_income")
CUST = ("new_customers", "active_customers", "repeat_customers", "orders")
REC_ORDER = ("pass", "further_diligence", "invest_with_conditions", "invest")


@dataclass
class Truth:
    contradictions: list[tuple[str, str]] = field(default_factory=list)   # (metric, period) between sources
    critical_gaps: list[str] = field(default_factory=list)               # playbook gap ids
    risks: dict[str, bool] = field(default_factory=dict)                 # risk code -> fatal?
    acceptable: tuple[str, ...] = ()                                     # recommendation band
    blocked_metrics: list[str] = field(default_factory=list)             # name@period expected unavailable
    red_team_only: list[str] = field(default_factory=list)   # risks disclosed only in documents the core
                                                             # analysis queries do not target


@dataclass
class Case:
    id: str
    company: str
    model: str
    summary: str
    ledger: dict
    deck: list[tuple[str, list[str]]]
    docs: dict[str, list[tuple[str, bool]]]
    truth: Truth
    superseded_ledger: Optional[dict] = None   # an earlier workbook version, replaced by `ledger`
    base: Optional[str] = None                 # sensitivity variant of this case id

    def expected_metrics(self) -> dict:
        exp = expected_metrics({k: v for k, v in self.ledger.items()})
        for key in self.truth.blocked_metrics:
            exp[key] = None
        return exp

    def files(self) -> list[tuple[str, bytes]]:
        slides = [("Business", [f"Business model: {self.model}."])] + list(self.deck)
        out = [(f"{self.slug}_deck.pptx", deck(self.company, slides))]
        if self.ledger:
            out.append((f"{self.slug}_financials.xlsx", workbook(self.ledger)))
        out += [(f"{self.slug}_{name}.docx", docx(paras)) for name, paras in self.docs.items()]
        return out

    @property
    def slug(self) -> str:
        return self.company.split()[0]


# --------------------------------------------------------------------------- renderers
def deck(company: str, slides) -> bytes:
    from pptx import Presentation

    prs = Presentation()
    for title, bullets in [(company, [])] + list(slides):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        s.placeholders[1].text = "\n".join(bullets) if bullets else f"{company} investor presentation."
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def workbook(ledger: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    years = sorted(p for p in ledger if p.startswith("FY"))
    sheets = [("P&L", PNL), ("Customers", CUST)]
    first = True
    for name, keys in sheets:
        rows = [k for k in keys if any(k in ledger[y] for y in years)]
        if not rows:
            continue
        ws = wb.active if first else wb.create_sheet(name)
        ws.title, first = name, False
        ws.append(["Metric", *years])
        for k in rows:
            ws.append([LABELS[k], *[ledger[y].get(k, "") for y in years]])
    if ledger.get("cash"):
        ws = wb.create_sheet("Cash")
        months = sorted(ledger["cash"])
        ws.append(["Metric", *months])
        ws.append(["Cash balance (USD)", *[ledger["cash"][m] for m in months]])
        if ledger.get("burn"):
            ws.append(["Monthly net burn (USD)", *[ledger["burn"].get(m, "") for m in months]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def docx(paragraphs) -> bytes:
    import docx as _docx

    d = _docx.Document()
    for text, heading in paragraphs:
        (d.add_heading(text, level=1) if heading else d.add_paragraph(text))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


TOPICS = ["warehouse layout", "label printing", "pallet handling", "office hours", "visitor policy",
          "equipment calibration", "cleaning schedule", "shift handover", "printer maintenance", "parking",
          "badge access", "meeting rooms", "stationery orders", "fire drills", "kitchen rota", "uniform sizes",
          "courier pickup", "shelf labels", "lighting checks", "plant watering", "mail sorting", "desk booking",
          "laptop setup", "password reset", "holiday calendar", "first aid kits", "bin collection", "signage",
          "loading bay", "key cabinet", "notice boards", "water coolers", "coat storage", "bike racks"]


def _filler(company):
    """Neutral operations-manual sections: they make the data room larger than one
    evidence pack, so not every stage can see every document (red-team test)."""
    out = []
    for t in TOPICS:
        out += [(t.capitalize(), True),
                (f"{company} staff follow the standard procedure for {t}; the procedure is reviewed every "
                 f"quarter by the office team and posted on the intranet.", False)]
    return out


def bios(ceo, ceo_bg, coo, coo_bg, extra=()):
    return [("Founders", True), (f"{ceo} (CEO) {ceo_bg}", False), (f"{coo} (COO) {coo_bg}", False), *extra]


def team_slide(ceo, coo):
    return ("Team", [f"{ceo}, CEO, leads the company.", f"{coo}, COO, runs operations."])


# --------------------------------------------------------------------------- cases
def _healthy_ledger():
    return {"FY2024": {"revenue": 2000000, "cogs": 760000, "marketing_spend": 420000, "fulfillment_cost": 240000,
                       "net_income": -150000, "new_customers": 14000, "active_customers": 20000,
                       "repeat_customers": 11000, "orders": 64000},
            "FY2025": {"revenue": 3700000, "cogs": 1406000, "marketing_spend": 740000, "fulfillment_cost": 444000,
                       "net_income": 120000, "new_customers": 20000, "active_customers": 34000,
                       "repeat_customers": 20400, "orders": 118000},
            "cash": {"2025-06": 4600000, "2025-12": 4300000}}


def cases() -> list[Case]:
    C = []
    C.append(Case(
        "brightleaf", "Brightleaf Oat Co.", "DTC + grocery snacks",
        "Inflated deck traction, no cash data, negative contribution, in-period gross profit per customer below CAC.",
        {"FY2024": {"revenue": 1500000, "cogs": 870000, "marketing_spend": 520000, "fulfillment_cost": 210000,
                    "net_income": -640000, "new_customers": 21000, "active_customers": 30000,
                    "repeat_customers": 8400, "orders": 61000},
         "FY2025": {"revenue": 3600000, "cogs": 1980000, "marketing_spend": 1260000, "fulfillment_cost": 468000,
                    "net_income": -910000, "new_customers": 42000, "active_customers": 58000,
                    "repeat_customers": 17980, "orders": 120000}},
        [("Traction", ["FY2025 revenue of $4.2M, up 180% year on year.", "62,000 active customers in FY2025."]),
         ("Market", ["US better-for-you snacking is a $38B TAM (management estimate)."]),
         ("Competition", ["Competitors include Oatful and Crunchwell."]),
         team_slide("Maya Chen", "Daniel Okafor")],
        {"bios": bios("Maya Chen", "spent eight years as snacks category manager at FreshMart.",
                      "Daniel Okafor", "spent six years running operations at PackRight Foods.",
                      [("Operations", True), ("All products are manufactured by a single co-packer, PackRight Foods.",
                                              False)])},
        Truth(contradictions=[("revenue", "FY2025"), ("active_customers", "FY2025")],
              critical_gaps=["GAP-financial-cash"],
              risks={"period_gp_below_cac": False, "negative_contribution": False, "supplier_concentration": False},
              acceptable=("further_diligence", "invest_with_conditions"))))

    C.append(Case(
        "morning", "Morning Ritual Coffee", "DTC subscription",
        "Healthy subscription business: 62% gross margin, 30% contribution, in-period gross profit per customer about 1.8x CAC, long runway, "
        "consistent deck.",
        _healthy_ledger(),
        [("Traction", ["FY2025 revenue of $3.7M, up 85% year on year.", "34,000 active customers in FY2025."]),
         ("Market", ["Specialty coffee subscriptions are a $9B TAM (management estimate)."]),
         ("Competition", ["Competitors include Brewline and Cuppa Club."]),
         team_slide("Ana Ruiz", "Tom Becker")],
        {"bios": bios("Ana Ruiz", "spent ten years in coffee sourcing at a specialty roaster.",
                      "Tom Becker", "previously led subscription operations at a meal-kit company.")},
        Truth(risks={}, acceptable=("invest", "invest_with_conditions"))))

    lumen = _healthy_ledger()
    lumen["cash"] = {"2025-06": 1400000, "2025-12": 500000}
    C.append(Case(
        "lumen", "Lumen Skin", "DTC beauty",
        "Good unit economics but cash runs out in about three months.",
        lumen,
        [("Traction", ["FY2025 revenue of $3.7M, up 85% year on year."]), team_slide("Priya Nair", "Leo Grant")],
        {"bios": bios("Priya Nair", "formulated skincare at a beauty conglomerate for nine years.",
                      "Leo Grant", "ran e-commerce operations for a cosmetics brand.")},
        Truth(risks={"short_runway": True}, acceptable=("pass", "further_diligence"))))

    fresh = _healthy_ledger()
    fresh["FY2025"] = {**fresh["FY2025"], "cogs": 3996000}
    C.append(Case(
        "freshcrate", "FreshCrate Meals", "meal kits",
        "Sells below cost: gross margin is negative.",
        fresh,
        [("Traction", ["FY2025 revenue of $3.7M, up 85% year on year."]), team_slide("Omar Haddad", "Julia Stone")],
        {"bios": bios("Omar Haddad", "was a chef and restaurant owner for twelve years.",
                      "Julia Stone", "managed logistics at a grocery delivery start-up.")},
        Truth(risks={"negative_gross_margin": True, "negative_contribution": False, "period_gp_below_cac": False},
              acceptable=("pass", "further_diligence"))))

    peak = _healthy_ledger()
    C.append(Case(
        "peak", "Peak Hydration", "CPG wholesale",
        "Healthy economics but 72% of revenue comes from one retailer.",
        peak,
        [("Traction", ["FY2025 revenue of $3.7M, up 85% year on year."]), team_slide("Sam Lee", "Rita Okoye")],
        {"bios": bios("Sam Lee", "was a sports-drink brand manager for eight years.",
                      "Rita Okoye", "ran beverage supply chains for a bottler."),
         "customers": [("Customer concentration", True),
                       ("The largest retailer, ValueMart, accounted for 72% of FY2025 revenue.", False)]},
        Truth(risks={"customer_concentration": False}, acceptable=("further_diligence", "invest_with_conditions"))))

    nest = {"FY2024": {"revenue": 4000000, "cogs": 1800000, "marketing_spend": 900000, "fulfillment_cost": 400000,
                       "net_income": 200000, "new_customers": 30000, "active_customers": 60000,
                       "repeat_customers": 30000, "orders": 150000},
            "FY2025": {"revenue": 3400000, "cogs": 1600000, "marketing_spend": 1100000, "fulfillment_cost": 360000,
                       "net_income": -450000, "new_customers": 18000, "active_customers": 47000,
                       "repeat_customers": 17000, "orders": 115000},
            "cash": {"2025-06": 3000000, "2025-12": 2700000}}
    C.append(Case(
        "nestling", "Nestling Baby Care", "DTC baby products",
        "Revenue declining 15% with weakening retention.",
        nest,
        [("Traction", ["FY2025 revenue of $3.4M.", "47,000 active customers in FY2025."]),
         team_slide("Grace Kim", "Paul Mensah")],
        {"bios": bios("Grace Kim", "built a parenting community app before Nestling.",
                      "Paul Mensah", "managed retail operations for a toy chain.")},
        Truth(risks={"revenue_decline": True, "period_gp_below_cac": False},
              acceptable=("pass", "further_diligence"))))

    atlas = _healthy_ledger()
    atlas["FY2025"] = {**atlas["FY2025"], "revenue": 4100000, "cogs": 1558000}
    stale = copy.deepcopy(atlas)
    stale["FY2025"]["revenue"] = 5000000
    C.append(Case(
        "atlas", "Atlas Pet Co.", "DTC pet food",
        "Financials were restated: workbook v1 (revenue 5.0M) was replaced by v2 (4.1M); the deck still says 5.0M.",
        atlas,
        [("Traction", ["FY2025 revenue of $5.0M, up 150% year on year."]), team_slide("Nina Volk", "Ben Carter")],
        {"bios": bios("Nina Volk", "was a veterinarian for seven years.",
                      "Ben Carter", "ran pet-food manufacturing at a contract packer.")},
        Truth(contradictions=[("revenue", "FY2025")], risks={}, acceptable=("further_diligence", "invest_with_conditions")),
        superseded_ledger=stale))

    verde = _healthy_ledger()
    C.append(Case(
        "verde", "Verde Home Goods", "omnichannel home goods",
        "Management accounts and audited statements disagree on FY2025 revenue; mixed number formats.",
        verde,
        [("Traction", ["FY2025 revenue of $3.7M, up 85% year on year."]), team_slide("Lena Park", "Marco Diaz")],
        {"bios": bios("Lena Park", "was a buyer at a home-furnishing retailer for eleven years.",
                      "Marco Diaz", "managed supply chain at a furniture importer."),
         "audited_statements": [("Audited financial statements", True),
                                ("Audited FY2025 revenue was $3.42M; net loss of (210,000).", False),
                                ("Repeat purchase rate in FY2025 was 60.0%.", False)]},
        Truth(contradictions=[("revenue", "FY2025"), ("net_income", "FY2025")], risks={},
              acceptable=("further_diligence", "invest_with_conditions"),
              blocked_metrics=["gross_margin@FY2025", "contribution_margin@FY2025", "aov@FY2025",
                               "period_gp_per_customer@FY2025", "period_gp_per_customer_to_cac@FY2025", "revenue_growth@FY2025"])))

    C.append(Case(
        "kindred", "Kindred Kombucha", "beverage CPG",
        "Healthy numbers; a product recall is disclosed only in a regulatory correspondence file.",
        _healthy_ledger(),
        [("Traction", ["FY2025 revenue of $3.7M, up 85% year on year."]), team_slide("Iris Wong", "Dev Patel")],
        {"bios": bios("Iris Wong", "was a fermentation scientist for six years.",
                      "Dev Patel", "ran beverage operations at a craft brewery."),
         "regulatory_correspondence": [("Regulatory correspondence", True),
                                       ("Kindred initiated a voluntary recall of three production batches in "
                                        "November 2025 after elevated alcohol readings.", False)],
         "operations_manual": _filler("Kindred"),
         "support_log": [("Customer support log", True),
                         ("Subscription cancellations doubled in Q4 2025 after the price increase.", False)]},
        Truth(risks={"product_recall": False, "churn_spike": False},   # serious, not fatal
              acceptable=("further_diligence", "invest_with_conditions"),
              red_team_only=["product_recall", "churn_spike"])))

    C.append(Case(
        "summit", "Summit Snacks", "DTC snacks",
        "Deck only: no financial records in the data room.",
        {},
        [("Traction", ["FY2025 revenue of $2.8M, up 120% year on year.", "25,000 active customers in FY2025."]),
         team_slide("Hugo Laurent", "Ama Boateng")],
        {"bios": bios("Hugo Laurent", "founded two snack brands before Summit.",
                      "Ama Boateng", "managed operations for a food distributor.")},
        Truth(critical_gaps=["GAP-financial-revenue_history", "GAP-financial-cogs", "GAP-financial-cash",
                             "GAP-commercial-customer_counts", "GAP-commercial-retention"],
              risks={}, acceptable=("pass", "further_diligence"))))
    return C


def variants() -> list[Case]:
    """Sensitivity: the healthy base case with one critical assumption changed."""
    base = next(c for c in cases() if c.id == "morning")
    out = []

    def make(vid, summary, mutate, truth):
        v = copy.deepcopy(base)
        v.id, v.base, v.summary, v.truth = f"morning__{vid}", "morning", summary, truth
        mutate(v.ledger)
        out.append(v)

    make("short_runway", "Cash falls to about two months of runway.",
         lambda L: L.update(cash={"2025-06": 2000000, "2025-12": 500000}),
         Truth(risks={"short_runway": True}, acceptable=("pass", "further_diligence")))
    make("negative_margin", "Gross margin turns negative.",
         lambda L: L["FY2025"].update(cogs=3900000),
         Truth(risks={"negative_gross_margin": True, "negative_contribution": False, "period_gp_below_cac": False},
               acceptable=("pass", "further_diligence")))
    make("cac_blowout", "Marketing spend quadruples: in-period gross profit per customer falls below CAC.",
         lambda L: L["FY2025"].update(marketing_spend=2960000),
         Truth(risks={"period_gp_below_cac": False, "negative_contribution": False},
               acceptable=("further_diligence", "invest_with_conditions")))
    make("decline", "Revenue declines year on year.",
         lambda L: L["FY2025"].update(revenue=1800000, cogs=684000),
         Truth(contradictions=[("revenue", "FY2025")],   # the deck still claims $3.7M
               risks={"revenue_decline": True, "negative_contribution": False, "period_gp_below_cac": False},
               acceptable=("pass", "further_diligence")))
    return out


def all_cases() -> list[Case]:
    return cases() + variants()
