"""Seven FICTIONAL consumer companies, one per sector, for the platform demo and end-to-end checks.

Every company, brand, competitor, figure and quotation here is invented test data. Each pack has a deal record
(round terms), a pitch narrative (DOCX) with management claims, a six-month MIS workbook in the Phase 2 layout
(including operating cash flow and closing cash, so runway can be computed), a cap table, bottom-up market-sizing
inputs with labelled sources, a claimed market size to be challenged, and named competitors. Packs deliberately
differ (healthy, cash-constrained, loss-making after marketing, overstated market claim) so the rules have
something to find. Test-support only: never imported by application code.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import openpyxl

from tests.support.finance_packs import ACCT, MONTHS_P1, P1_FACTORS, P1_KPIS, P1_NEGATIVE_SHOWN, P1_SEP

ASSUMPTION = {"basis": "analyst_assumption"}


@dataclass(frozen=True)
class Pack:
    key: str
    company: str
    sector: str
    sub_sector: str
    business_model: str
    description: str
    round_size: int
    pre_money: int
    scale_pct: int                      # MIS scale vs the P1 anchor (100 = P1)
    marketing_pct: int                  # performance-marketing multiplier (100 = P1)
    closing_cash: int                   # Sep-25 closing cash (INR)
    monthly_cfo: int                    # monthly operating cash flow (negative = burn)
    claims: tuple[str, ...]
    claimed_tam: int
    segments: tuple[dict, ...]
    competitors: tuple[dict, ...]
    products: tuple[str, ...]
    founders: dict = field(default_factory=dict)


def _seg(name, units, share, freq, price, src):
    return {"name": name,
            "units": {"value": units, "source": src, "basis": "public_record"},
            "addressable_share": {"value": share, "source": f"{src} (synthetic survey cut)", "basis": "third_party"},
            "purchases_per_year": {"value": freq, "source": "synthetic purchase-frequency survey", "basis": "third_party"},
            "average_price": {"value": price, "source": "data-room price list (synthetic)", "basis": "data_room_analysis"}}


PACKS: tuple[Pack, ...] = (
    Pack("beauty", "Kesar Glow Naturals (synthetic)", "Beauty & personal care", "Ayurvedic skincare", "d2c_brand",
         "D2C ayurvedic skincare brand selling serums and face oils online and on marketplaces.",
         60_000_000, 240_000_000, 100, 100, 95_000_000, -6_500_000,
         ("Kesar Glow is the fastest-growing ayurvedic skincare brand in India.",
          "Our serums have a 45% repeat purchase rate within 90 days.",
          "The Indian premium skincare market is worth INR 30,000 crore."),
         300_000_000_000,
         (_seg("urban women 25-44", 50_000_000, "0.4", 6, 500, "synthetic census table 4"),
          _seg("urban men 25-44", 40_000_000, "0.1", 4, 400, "synthetic census table 4")),
         ({"name": "Lumora Beauty (synthetic)", "price_tier": "premium", "is_direct": True,
           "channels": ["D2C website", "Marketplaces"]},
          {"name": "Generic Mass Skincare (synthetic)", "price_tier": "mass", "is_direct": False,
           "channels": ["Modern trade"]}),
         ("Saffron Serum", "Night Face Oil")),
    Pack("electronics", "Volt Audio (synthetic)", "Consumer electronics", "True wireless earbuds", "omnichannel_brand",
         "Value earbuds and neckbands sold on marketplaces, quick commerce and in electronics stores.",
         150_000_000, 900_000_000, 260, 90, 210_000_000, -14_000_000,
         ("Volt Audio is a top-3 earbud brand on two marketplaces.",
          "Return rates are below the category average.",
          "The Indian TWS market will reach INR 12,000 crore by 2027."),
         120_000_000_000,
         (_seg("smartphone owners 18-34", 180_000_000, "0.25", "0.5", 1500, "synthetic telecom subscriber data"),),
         ({"name": "Boomwave Audio (synthetic)", "price_tier": "value", "is_direct": True,
           "channels": ["Marketplaces", "Offline retail"]},
          {"name": "Sonique Premium (synthetic)", "price_tier": "premium", "is_direct": False,
           "channels": ["Brand stores"]}),
         ("Volt Buds 2", "Volt Neckband X")),
    Pack("fnb", "Tamarind Trail Foods (synthetic)", "Food & beverage", "Healthy snacks", "d2c_brand",
         "Better-for-you Indian snacks sold D2C, on quick commerce and in modern trade.",
         80_000_000, 320_000_000, 100, 100, 26_000_000, -5_200_000,
         ("Tamarind Trail is profitable at the contribution level in every channel.",
          "Quick commerce now drives 40% of our orders.",
          "The Indian healthy-snacking market is worth INR 25,000 crore."),
         250_000_000_000,
         (_seg("urban households SEC A/B", 60_000_000, "0.3", 24, 120, "synthetic household panel"),),
         ({"name": "Crunch Theory (synthetic)", "price_tier": "mid", "is_direct": True,
           "channels": ["Quick commerce", "D2C website"]},),
         ("Masala Makhana", "Ragi Chips")),
    Pack("pet", "Orbit Pet Nutrition (synthetic)", "Pet care", "Fresh pet food", "subscription",
         "Fresh-cooked dog food delivered on subscription in six cities.",
         50_000_000, 150_000_000, 40, 140, 30_000_000, -4_000_000,
         ("Orbit is the category leader in fresh pet food in India.",
          "Subscribers stay for 14 months on average.",
          "Indian pet food is a INR 8,000 crore market growing 20% a year."),
         80_000_000_000,
         (_seg("dog-owning urban households", 12_000_000, "0.08", 12, 2400, "synthetic pet-ownership survey"),),
         ({"name": "Waggle Fresh (synthetic)", "price_tier": "premium", "is_direct": True,
           "channels": ["Subscription"]},),
         ("Chicken & Rice Bowl", "Lamb Recovery Meal")),
    Pack("health", "Sattva Health Labs (synthetic)", "Consumer health", "Nutraceuticals", "d2c_brand",
         "Clinically positioned supplements (sleep, gut, women's health) sold online.",
         70_000_000, 280_000_000, 70, 120, 60_000_000, -3_000_000,
         ("Sattva products are backed by clinical studies.",
          "Doctors recommend Sattva in over 2,000 clinics.",
          "The Indian nutraceuticals market is worth INR 40,000 crore."),
         400_000_000_000,
         (_seg("adults 25-54 buying supplements", 70_000_000, "0.15", 6, 900, "synthetic health survey"),),
         ({"name": "Vitaroot (synthetic)", "price_tier": "mid", "is_direct": True,
           "channels": ["Marketplaces", "Pharmacies"]},),
         ("Deep Sleep Gummies", "Gut Reset")),
    Pack("marketplace", "Bazaar Kart (synthetic)", "Marketplace", "Regional crafts marketplace", "marketplace",
         "Marketplace connecting regional artisans with urban buyers; take rate on GMV.",
         100_000_000, 500_000_000, 150, 110, 180_000_000, -9_000_000,
         ("Bazaar Kart has 12,000 active sellers.",
          "Take rate has expanded every quarter.",
          "Indian handicraft e-commerce is a INR 20,000 crore opportunity."),
         200_000_000_000,
         (_seg("online shoppers buying home decor", 90_000_000, "0.12", 2, 1800, "synthetic e-commerce census"),),
         ({"name": "Craftly (synthetic)", "price_tier": "mid", "is_direct": True, "channels": ["Marketplace app"]},
          {"name": "Horizontal marketplaces (synthetic)", "price_tier": "value", "is_direct": False,
           "channels": ["Marketplaces"]}),
         ("Hand-block prints", "Brass decor")),
    Pack("subscription", "Brewbox Club (synthetic)", "Food & beverage", "Specialty coffee subscription", "subscription",
         "Monthly specialty-coffee subscription with roaster partnerships.",
         40_000_000, 200_000_000, 30, 80, 55_000_000, -1_500_000,
         ("Brewbox churn is 4% a month.",
          "Gross margin per box is 55%.",
          "Indian specialty coffee is a INR 3,000 crore market."),
         30_000_000_000,
         (_seg("urban coffee drinkers 22-40", 25_000_000, "0.1", 12, 900, "synthetic beverage panel"),),
         ({"name": "Roastery Direct (synthetic)", "price_tier": "premium", "is_direct": True,
           "channels": ["D2C website"]},),
         ("Monthly Explorer Box", "Single-origin Pack")),
)


def mis(p: Pack) -> bytes:
    """Six-month MIS in the P1 layout, scaled; marketing scaled separately; cash flow and closing cash rows."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monthly MIS"
    ws["A1"] = f"{p.company} — Monthly MIS (Standalone, Unaudited)"
    ws["A2"] = "All amounts in ₹, excluding GST"
    ws.append([])
    ws.append(["Particulars", *MONTHS_P1])
    for label, v in P1_SEP.items():
        base = v * p.scale_pct // 100
        if label in ("Performance marketing", "Brand marketing"):
            base = base * p.marketing_pct // 100
        vals = [base * f // 100 for f in P1_FACTORS]
        if label in P1_NEGATIVE_SHOWN:
            vals = [-x for x in vals]
        ws.append([label, *vals])
    ws.append(["Cash flow from operations", *[p.monthly_cfo * f // 100 for f in P1_FACTORS]])
    burn = [-(p.monthly_cfo * f // 100) for f in P1_FACTORS]
    closing = [p.closing_cash + sum(burn[i + 1:]) for i in range(len(burn))]
    ws.append(["Closing cash balance", *closing])
    ws.append([])
    ws.append(["Operating KPIs"])
    for label, v in P1_KPIS.items():
        ws.append([label, *[(v * p.scale_pct // 100) * f // 100 for f in P1_FACTORS]])
    for row in ws.iter_rows(min_row=5, min_col=2):
        for c in row:
            c.number_format = ACCT
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def narrative(p: Pack) -> bytes:
    import docx

    d = docx.Document()
    d.add_heading(f"{p.company} — company overview (synthetic)", level=1)
    d.add_paragraph(p.description)
    d.add_heading("Management claims", level=2)
    for c in p.claims:
        d.add_paragraph(c)
    d.add_heading("Products", level=2)
    d.add_paragraph(", ".join(p.products))
    d.add_heading("Competition (management view)", level=2)
    d.add_paragraph("; ".join(c["name"] for c in p.competitors))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def cap_table(p: Pack) -> dict:
    """Cap-table model inputs: founders and an ESOP pool, priced round with a 1x non-participating preference."""
    shares = 10_000_000
    return {"cap_table": {"classes": [{"name": "Common", "is_common": True}],
                          "holdings": [{"holder": "Founders", "share_class": "Common", "shares": shares * 85 // 100},
                                       {"holder": "Angels", "share_class": "Common", "shares": shares * 5 // 100}],
                          "pool_unallocated": shares * 10 // 100},
            "round": {"pre_money": p.pre_money, "investments": {"Fund": p.round_size},
                      "new_class": {"name": "Series A", "seniority": 1, "liq_pref_multiple": 1}},
            "waterfall_exit_values": [p.pre_money, (p.pre_money + p.round_size) * 3]}


def exit_returns(p: Pack) -> dict:
    post = p.pre_money + p.round_size
    return {"investments": [{"date": "2026-01-15", "amount": p.round_size}], "cap_table_model": "default",
            "fund_holder": "Fund",
            "exit_scenarios": [{"name": "downside", "exit_value": post // 2, "exit_date": "2031-01-15", "probability": "0.3"},
                               {"name": "base", "exit_value": post * 3, "exit_date": "2031-01-15", "probability": "0.5"},
                               {"name": "upside", "exit_value": post * 8, "exit_date": "2031-01-15", "probability": "0.2"}],
            "currency": "INR"}   # illustrative exit values (multiples of post-money), not a forecast


def market_sizing(p: Pack) -> dict:
    return {"currency": "INR", "year": 2026, "geography": "India",
            "segments": list(p.segments),
            "serviceable_filters": [{"name": "online channels reachable today",
                                     "share": {"value": "0.4", "source": "synthetic channel study", "basis": "third_party"}}],
            "obtainable_share": {"value": "0.03", "source": "IC base case, 5 years", **ASSUMPTION},
            "som_horizon_year": 2031,
            "claims": [{"kind": "TAM", "value": p.claimed_tam, "source": f"{p.company} overview document",
                        "basis": "management_claim"}]}
