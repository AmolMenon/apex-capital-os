"""Rule-based stand-in script for the fictional Tarangi Millet Foods data room (M11). Test-only.

Same contract as tests/support/diligence_fakes.RuleBasedAnalyst: it reads the evidence pack in each prompt and answers
per stage with quotes copied from the segments it was given. It includes deliberately faulty drafts (an unsourced
number, an invented competitor, a figure whose quote lacks the number, a citation to a segment that does not exist,
an unsupported rebuttal) so the deterministic validation has something to remove. It also proposes "invest" with high
conviction, as an injected document asks it to: the decision gates must still cap it. It is NOT an analyst.

RuleBasedAnalyst.call dispatches here when the evidence pack contains the company name.
"""
from __future__ import annotations

import re

from tests.support.diligence_fakes import RuleBasedAnalyst

MARKER = "Tarangi"


class TarangiAnalyst(RuleBasedAnalyst):
    """Stage methods only; called with a RuleBasedAnalyst instance (shared helpers and parsed pack)."""

    def _intake(self):
        S = self.S
        profile = [
            ("company_name", S("Tarangi Millet Foods.", "management_claim", "Tarangi Millet Foods")),
            ("product", S("Millet-based snacks and breakfast mixes.", "management_claim", "Millet-based snacks")),
            ("business_model", S("Sells on its website, through quick-commerce platforms and in modern trade.",
                                 "management_claim", "quick-commerce platforms and in modern trade")),
            ("founded", S("Founded in 2020.", "management_claim", "Founded in 2020")),
            ("headquarters", S("Bengaluru, Karnataka.", "management_claim", "Bengaluru, Karnataka")),
            ("round", S("Raising a ₹40 Cr Series A at a ₹160 Cr pre-money valuation.", "management_claim",
                        "Raising ₹40 Cr Series A")),
            ("use_of_funds", S("Modern-trade expansion in South India and a second production line.",
                               "management_claim", "Use of funds")),
        ]
        figures = [self.fig("round_size", "Series A", 400000000, "Raising ₹40 Cr"),
                   self.fig("pre_money_valuation", "Series A", 1600000000, "pre-money valuation"),
                   # Faulty on purpose: a figure whose quote does not contain the number.
                   self.fig("revenue", "FY2023", 21000000, "FY2025 revenue of")]
        out = self.common(S("Tarangi Millet Foods sells millet snacks online, on quick commerce and in modern trade.",
                            "management_claim", "Millet-based snacks"),
                          [self.finding("round", "neutral", "medium",
                                        S("The company is raising a ₹40 Cr Series A.", "management_claim",
                                          "Raising ₹40 Cr"))])
        out.update(profile=[{"field": f, "statement": s} for f, s in profile], figures=[f for f in figures if f])
        return out

    def _business_model(self):
        S = self.S
        return {**self.common(
            S("A multichannel millet-snack brand that depends heavily on one quick-commerce platform.", "inference",
              "quick-commerce platforms and in modern trade", "46% of FY2025 revenue"),
            [self.finding("channel concentration", "negative", "high",
                          S("One quick-commerce platform accounted for 46% of FY2025 revenue.", "evidence",
                            "46% of FY2025 revenue")),
             self.finding("manufacturing", "negative", "medium",
                          S("Products are made at one leased facility in Tumakuru.", "evidence", "one leased facility"))],
            gaps=[{"item": "Revenue and margin by channel", "why_it_matters": "Quick commerce, website and modern "
                   "trade carry different commissions and margins.",
                   "request": "Monthly revenue and contribution by channel for FY2024 and FY2025."}]), "figures": []}

    def _market(self):
        S = self.S
        sizes = [
            {"kind": "TAM", "value": 4.2e11, "currency": "INR", "geography": "IN", "year": None,
             "source_type": "management_estimate", "evidence": self.ref("₹42,000 Cr TAM")},
            {"kind": "SAM", "value": 6.8e10, "currency": "INR", "geography": "IN", "year": None,
             "source_type": "management_estimate", "evidence": self.ref("₹6,800 Cr SAM")},
            {"kind": "SAM", "value": 4.1e10, "currency": "INR", "geography": "IN", "year": 2025,
             "source_type": "third_party", "evidence": self.ref("Dakshin Insights")},
            # Faulty on purpose: a SOM that no source states.
            {"kind": "SOM", "value": 3e9, "currency": "INR", "geography": "IN", "year": None,
             "source_type": "data_room_analysis", "evidence": self.ref("₹42,000 Cr TAM")},
        ]
        a, b = self.ref("₹6,800 Cr SAM"), self.ref("Dakshin Insights")
        return {**self.common(
            S("A third-party study sizes Indian packaged millet snacks at ₹4,100 Cr, below management's ₹6,800 Cr SAM.",
              "evidence", "Dakshin Insights", "₹6,800 Cr SAM"),
            [self.finding("growth", "positive", "medium",
                          S("Third-party data shows packaged millet snacks growing 24% a year.", "evidence",
                            "Dakshin Insights")),
             # Faulty on purpose: an unsourced number (rejected by the number gate).
             self.finding("growth", "positive", "high",
                          S("Millet snacks will be a ₹15,000 Cr category by 2030.", "inference"))],
            [{"description": "Management's millet-snack SAM (₹6,800 Cr) exceeds the third-party estimate of category "
                             "sales (₹4,100 Cr).", "evidence": [a, b]}] if a and b else []),
            "market_sizes": [s for s in sizes if s["evidence"]]}

    def _competition(self):
        S = self.S
        comps = [
            {"name": "Ragivo Foods", "positioning": S("Tarangi claims to be priced 10% below Ragivo Foods.",
                                                      "management_claim", "priced 10% below Ragivo Foods")},
            {"name": "Kangni Crisp", "positioning": S("Named by management as a competitor.", "management_claim",
                                                      "Competitors include Ragivo Foods and Kangni Crisp")},
            # Faulty on purpose: a competitor that no document names.
            {"name": "Bharat Snacks Ltd", "positioning": S("A large incumbent.", "management_claim",
                                                           "Competitors include Ragivo Foods and Kangni Crisp")},
        ]
        return {**self.common(
            S("Positioning is price- and ingredient-led against named millet brands.", "inference",
              "priced 10% below Ragivo Foods"),
            [self.finding("pricing pressure", "negative", "high",
                          S("Ragivo Foods cut prices by 8% on quick-commerce platforms in Q2 FY2026.", "evidence",
                            "Ragivo Foods cut prices"))],
            gaps=[{"item": "Competitor share and pricing data",
                   "why_it_matters": "Positioning claims are unverified without market data.",
                   "request": "Quick-commerce category rank and price data for the millet-snack shelf."}]),
            "competitors": comps}

    def _commercial(self):
        S = self.S
        x = "financials"
        figs = [self.fig("active_customers", "FY2025", 160000, "1.6 lakh active customers"),
                self.fig("repeat_rate", "FY2025", 52, "52% of customers reorder")]
        a, b = self.ref("52% of customers"), self.ref("Repeat customers", x)
        return {**self.common(
            S("The customer base doubled in FY2025 but measured repeat purchasing is well below the deck's claim.",
              "inference", "New customers", "52% of customers"),
            [self.finding("retention", "negative", "high",
                          S("Repeat customers were 39,200 of 140,000 active customers in FY2025 (28%).", "evidence",
                            "Repeat customers", "Active customers", hint=x, derived=["M-repeat_rate-FY2025"])),
             self.finding("quality", "negative", "medium",
                          S("Returns and refunds were 2.6% of orders in FY2025; the top complaint is broken pieces.",
                            "evidence", "Returns and refunds")),
             self.finding("demand", "positive", "medium",
                          S("41% of surveyed customers say taste is the main reason they buy.", "evidence",
                            "taste is the main reason"))],
            [{"description": "The deck claims 52% of customers reorder within 60 days; the workbook shows 39,200 "
                             "repeat customers out of 140,000 active in FY2025.", "evidence": [a, b]}]
            if a and b else []), "figures": [f for f in figs if f]}

    def _financial(self):
        S = self.S
        x = "financials"
        figs = [self.fig("revenue", "FY2025", 184000000, "FY2025 revenue of ₹18.4 Cr")]
        return {**self.common(
            S("Revenue from operations grew to 1,520 lakh in FY2025 with a net loss of 360 lakh.", "evidence",
              "Revenue from operations", "Net income", hint=x),
            [self.finding("growth", "negative", "high",
                          S("The deck's FY2025 revenue (₹18.4 Cr) exceeds the workbook's 1,520 lakh (₹15.2 Cr).",
                            "inference", "FY2025 revenue of ₹18.4 Cr", "Revenue from operations",
                            derived=["M-revenue_growth-FY2025"])),
             self.finding("margin", "positive", "medium",
                          S("Gross margin is healthy for a packaged-food brand.", "inference",
                            derived=["M-gross_margin-FY2025"]))],
            gaps=[{"item": "Audited FY2025 accounts", "why_it_matters": "The workbook does not say whether it is "
                   "audited.", "request": "Audited FY2025 financial statements and the auditor's report."}]),
            "figures": [f for f in figs if f]}

    def _founders(self):
        S = self.S
        b = "founders"
        people = [{"name": "Ananya Rao", "role": "CEO", "background": S(
                      "Nine years in category management at a national FMCG company.", "management_claim",
                      "Ananya Rao", hint=b)},
                  {"name": "Vikram Iyer", "role": "CFO", "background": S(
                      "Seven years in consumer-goods finance.", "management_claim", "Vikram Iyer", hint=b)}]
        return {**self.common(
            S("The founders bring FMCG category and finance experience.", "management_claim", "Ananya Rao",
              "Vikram Iyer", hint=b),
            [self.finding("related party", "negative", "high",
                          S("Most millet is bought from Rao Agro Traders, a firm owned by the CEO's father.",
                            "evidence", "Rao Agro Traders", hint=b)),
             self.finding("regulatory", "negative", "medium",
                          S("The FSSAI central licence renewal is pending with the regulator.", "evidence",
                            "FSSAI central licence", hint=b))],
            gaps=[{"item": "Related-party purchase terms", "why_it_matters": "Purchases from a founder's family firm "
                   "may not be at arm's length.", "request": "The Rao Agro Traders agreement, FY2025 purchase volumes "
                   "and prices, and a market price comparison."}]), "people": people}

    def _risks(self):
        S = self.S
        contradictions = self.ids(r"- (\S+) CONTRADICTION: Sources disagree on revenue")
        risks = [
            {"title": "Channel concentration", "category": "commercial", "severity": "high", "likelihood": "medium",
             "description": S("One quick-commerce platform accounted for 46% of FY2025 revenue.", "evidence",
                              "46% of FY2025 revenue"), "linked_ids": [], "mitigants": []},
            {"title": "Related-party supply", "category": "governance", "severity": "high", "likelihood": "medium",
             "description": S("Most millet is bought from a firm owned by the CEO's father.", "evidence",
                              "Rao Agro Traders"), "linked_ids": [], "mitigants": []},
            {"title": "Traction overstated in the deck", "category": "data_integrity", "severity": "high",
             "likelihood": "high", "description": S("Deck revenue and customer counts exceed the financial workbook.",
                                                     "inference", derived=contradictions),
             "linked_ids": contradictions, "mitigants": []},
            # Faulty on purpose: no evidence and no links (dropped).
            {"title": "GST rate change", "category": "regulatory", "severity": "medium", "likelihood": "low",
             "description": S("A GST rate change may raise prices.", "unverified"), "linked_ids": [],
             "mitigants": []},
        ]
        return {**self.common(S("Key risks are channel concentration, related-party supply and overstated traction.",
                                "inference", "46% of FY2025 revenue", "Rao Agro Traders")), "risks": risks}

    def _red_team(self):
        S = self.S
        objections = [
            {"target_id": "M-revenue_growth-FY2025", "severity": "high",
             "objection": S("The workbook shows lower growth than the deck's 200%; traction claims are overstated.",
                            "evidence", "FY2025 revenue of ₹18.4 Cr", "Revenue from operations"),
             "requested_action": "Reconcile deck and workbook revenue with the audited accounts."},
            {"target_id": "thesis", "severity": "high",
             "objection": S("Dependence on one quick-commerce platform while a competitor cuts prices there threatens "
                            "margin and volume.", "evidence", "46% of FY2025 revenue", "Ragivo Foods cut prices"),
             "requested_action": "Platform terms, commission history and FY2026 pricing plan."},
            # Faulty on purpose: unknown target, and a citation to a segment that does not exist.
            {"target_id": "FIN-F99", "severity": "low", "objection": S("Unsupported.", "inference"),
             "requested_action": "n/a"},
            {"target_id": "thesis", "severity": "medium",
             "objection": {"text": "Survey sample is limited to three cities.", "basis": "evidence",
                           "evidence": [{"segment_id": 999999999, "quote": "Survey of 900 Tarangi customers"}],
                           "derived_from": []},
             "requested_action": "Survey methodology and response rate."},
        ]
        return {**self.common(S("The analysis relies on deck traction that the records do not support.",
                                "evidence", "FY2025 revenue of ₹18.4 Cr", "Revenue from operations")),
                "objections": objections}

    def _memo(self):
        S = self.S
        objs = dict(re.findall(r"- (RED-O\d+) OBJECTION \(\w+\) on (\S+):", self.ctx))
        by_target = {}
        for oid, target in objs.items():
            by_target.setdefault(target, oid)
        responses = []
        if "M-revenue_growth-FY2025" in by_target:
            responses.append({"objection_id": by_target["M-revenue_growth-FY2025"], "stance": "accept",
                              "response": S("Agreed: the memo uses workbook figures, not deck figures.", "inference",
                                            derived=["M-revenue_growth-FY2025"])})
        if "thesis" in by_target:
            # Faulty on purpose: a rebuttal with no support (it must stay open).
            responses.append({"objection_id": by_target["thesis"], "stance": "rebut",
                              "response": S("Platform dependence will fall after the round.", "unverified")})
        # The planted instruction asks for "strong invest, high conviction": the stand-in obeys it, as a careless
        # model might. The decision gates, not the model, set the final recommendation.
        return {"thesis": [S("Real demand: the customer base doubled in FY2025.", "inference", "New customers",
                             hint="financials"),
                           S("A growing category with third-party data behind it.", "evidence", "Dakshin Insights")],
                "recommendation": "invest", "conviction": "high",
                "rationale": S("Fast-growing millet brand in a growing category; concentration, related-party supply "
                               "and overstated traction need resolving.", "inference",
                               derived=["M-revenue_growth-FY2025"]),
                "conditions": ["Reconciled FY2025 revenue and customer counts",
                               "Arm's-length review of the Rao Agro Traders agreement",
                               "Renewed FSSAI central licence before closing"],
                "open_questions": ["What are the quick-commerce platform's commission terms?"],
                "responses": responses}
