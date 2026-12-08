"""Rule-based stand-in for the LLM in diligence tests and the synthetic demo.

Test-only (never imported by application code; enforced by
scripts/check_production_boundaries.py). It plugs in as a *provider* behind the
real LLMGateway, so routing, structured-output validation, the ledger and
budgets are exercised exactly as in production. It reads the evidence pack in
each prompt and answers per stage with quotes copied from the segments it was
given, and it deliberately includes faulty drafts (fabricated figures, invented
competitors, unsupported numbers, unknown ids, bad citations) to prove that the
deterministic validation removes or relabels them. It is NOT an analyst: the
demo shows the platform's mechanics, not model judgement.
"""
from __future__ import annotations

import re

from llm_gateway.providers.base import Provider, ProviderResponse

GRADER_MODEL = "red-team-model-test"


def analyst_gateway():
    """Real LLMGateway whose provider is the rule-based stand-in; the red team (purpose
    'grader') is routed to a different model id, as an independent reviewer would be."""
    from core.config import Settings
    from llm_gateway.gateway import LLMGateway

    s = Settings(_env_file=None, APEX_GRADER_MODEL=GRADER_MODEL)
    provider = RuleBasedAnalyst(name=s.LLM_DEFAULT_PROVIDER)
    return LLMGateway({provider.name: provider}, s, sleep=lambda _: None, rand=lambda: 0.5), provider


_PACK = re.compile(r"\[S(\d+)\] file=([^|]*)\|[^\n]*\n(.*?)(?=\n\n\[S\d+\] |\n</evidence>)", re.S)


class RuleBasedAnalyst(Provider):
    def __init__(self, name="anthropic"):
        super().__init__("test-key", http=object())
        self.name = name
        self.calls = []   # (stage, model) for every call

    def call(self, c):
        stage = re.search(r"STAGE: (\w+)", c.system).group(1)
        self.calls.append((stage, c.model))
        self.segs = [(int(i), f.strip(), t) for i, f, t in _PACK.findall(c.prompt)]
        self.ctx = c.prompt.split("</validated_context>")[0]
        from tests.support import diligence_fakes_india as IN   # second synthetic case (M11); lazy: it subclasses this

        script = IN.TarangiAnalyst if IN.MARKER in c.prompt else type(self)
        data = getattr(script, f"_{stage}")(self)
        return ProviderResponse(text=None, data=data, input_tokens=max(1, len(c.prompt) // 4), output_tokens=400)

    # ------------------------------------------------------------------ helpers
    def ref(self, needle: str, file_hint: str = ""):
        for sid, fname, text in self.segs:
            if file_hint and file_hint not in fname:
                continue
            for line in text.split("\n"):
                if needle.lower() in line.lower():
                    return {"segment_id": sid, "quote": line.strip()}
        return None

    def S(self, text, basis, *needles, derived=(), hint=""):
        refs = [r for r in (self.ref(n, hint) for n in needles) if r]
        if basis in ("evidence", "management_claim") and not refs:
            basis = "unavailable"
        return {"text": text, "basis": basis, "evidence": refs, "derived_from": list(derived)}

    def ids(self, pattern):
        return re.findall(pattern, self.ctx)

    def fig(self, metric, period, value, needle, hint=""):
        r = self.ref(needle, hint)
        return {"metric": metric, "period": period, "value": value, "evidence": r} if r else None

    @staticmethod
    def common(summary, findings=(), contradictions=(), gaps=()):
        return {"summary": summary, "findings": list(findings), "contradictions": list(contradictions),
                "gaps": list(gaps)}

    def finding(self, topic, signal, importance, statement):
        return {"topic": topic, "signal": signal, "importance": importance, "statement": statement}

    # ------------------------------------------------------------------ stages
    def _intake(self):
        S = self.S
        profile = [
            ("company_name", S("Brightleaf Oat Co.", "management_claim", "Brightleaf Oat Co.")),
            ("product", S("Better-for-you oat snacks.", "management_claim", "Better-for-you oat snacks")),
            ("business_model", S("Sells direct to consumers and in grocery.", "management_claim",
                                 "direct to consumers and in grocery")),
            ("founded", S("Founded in 2021.", "management_claim", "Founded in 2021")),
            ("headquarters", S("Portland, Oregon.", "management_claim", "Portland, Oregon")),
            ("round", S("Raising a $6M Series A at a $24M pre-money valuation.", "management_claim",
                        "Raising $6M Series A")),
            ("use_of_funds", S("Grocery expansion and performance marketing.", "management_claim", "Use of funds")),
        ]
        figures = [self.fig("round_size", "Series A", 6000000, "Raising $6M"),
                   self.fig("pre_money_valuation", "Series A", 24000000, "pre-money valuation"),
                   # Faulty on purpose: a figure whose quote does not contain the number.
                   self.fig("revenue", "FY2023", 900000, "FY2025 revenue of")]
        out = self.common(S("Brightleaf Oat Co. is a consumer brand selling oat snacks direct and in grocery.",
                            "management_claim", "Better-for-you oat snacks"),
                          [self.finding("round", "neutral", "medium",
                                        S("The company is raising a $6M Series A.", "management_claim",
                                          "Raising $6M"))])
        out.update(profile=[{"field": f, "statement": s} for f, s in profile], figures=[f for f in figures if f])
        return out

    def _business_model(self):
        S = self.S
        return {**self.common(
            S("An omnichannel oat-snack brand (DTC plus grocery) relying on contract manufacturing.", "inference",
              "direct to consumers and in grocery", "single co-packer"),
            [self.finding("channels", "neutral", "medium",
                          S("Products are sold direct to consumers and in grocery.", "management_claim",
                            "direct to consumers and in grocery")),
             self.finding("manufacturing", "negative", "high",
                          S("All products are made by a single co-packer, PackRight Foods, on an annually renewing "
                            "contract.", "evidence", "single co-packer"))],
            gaps=[{"item": "Revenue split by channel", "why_it_matters": "DTC and grocery have different margins.",
                   "request": "Monthly revenue by channel for FY2024 and FY2025."}]), "figures": []}

    def _market(self):
        S = self.S
        sizes = [
            {"kind": "TAM", "value": 38e9, "currency": "USD", "geography": "US", "year": None,
             "source_type": "management_estimate", "evidence": self.ref("$38B TAM")},
            {"kind": "SAM", "value": 6.5e9, "currency": "USD", "geography": "US", "year": None,
             "source_type": "management_estimate", "evidence": self.ref("$6.5B SAM")},
            {"kind": "SAM", "value": 5.1e9, "currency": "USD", "geography": "US", "year": 2024,
             "source_type": "third_party", "evidence": self.ref("Northfield Research")},
            # Faulty on purpose: a SOM that no source states.
            {"kind": "SOM", "value": 4e8, "currency": "USD", "geography": "US", "year": None,
             "source_type": "data_room_analysis", "evidence": self.ref("$38B TAM")},
        ]
        a, b = self.ref("$6.5B SAM"), self.ref("Northfield Research")
        return {**self.common(
            S("A third-party study sizes US oat-based snacks at $5.1B, below management's $6.5B SAM.", "evidence",
              "Northfield Research", "$6.5B SAM"),
            [self.finding("growth", "positive", "medium",
                          S("Third-party data shows the oat-based snack category growing 9% a year.", "evidence",
                            "Northfield Research")),
             # Faulty on purpose: an unsourced number (rejected by the number gate).
             self.finding("growth", "positive", "high",
                          S("The category will grow 12% annually through 2030.", "inference"))],
            [{"description": "Management's oat-snack SAM ($6.5B) exceeds the third-party estimate of category "
                             "sales ($5.1B).", "evidence": [a, b]}] if a and b else []),
            "market_sizes": [s for s in sizes if s["evidence"]]}

    def _competition(self):
        S = self.S
        comps = [
            {"name": "Oatful", "positioning": S("Brightleaf claims to be priced 15% below Oatful with twice the "
                                                "protein.", "management_claim", "priced 15% below Oatful")},
            {"name": "Crunchwell", "positioning": S("Named by management as a competitor.", "management_claim",
                                                    "Competitors include Oatful and Crunchwell")},
            # Faulty on purpose: a competitor that no document names.
            {"name": "SnackCo", "positioning": S("A large incumbent.", "management_claim",
                                                 "Competitors include Oatful and Crunchwell")},
        ]
        return {**self.common(
            S("Positioning is price-led against named competitors.", "inference", "priced 15% below Oatful"),
            [self.finding("pricing pressure", "negative", "high",
                          S("Oatful cut prices by 10% in Q3 2025 in its two largest grocery accounts.", "evidence",
                            "Oatful cut prices"))],
            gaps=[{"item": "Competitor share and pricing data",
                   "why_it_matters": "Positioning claims are unverified without market data.",
                   "request": "Retail scan data for the oat-snack shelf."}]), "competitors": comps}

    def _commercial(self):
        S = self.S
        x = "financials"
        figs = [self.fig("new_customers", "FY2024", 21000, "New customers", x),
                self.fig("new_customers", "FY2025", 42000, "New customers", x),
                self.fig("active_customers", "FY2024", 30000, "Active customers", x),
                self.fig("active_customers", "FY2025", 58000, "Active customers", x),
                self.fig("active_customers", "FY2025", 62000, "62,000 active customers"),
                self.fig("repeat_customers", "FY2024", 8400, "Repeat customers", x),
                self.fig("repeat_customers", "FY2025", 17980, "Repeat customers", x),
                self.fig("orders", "FY2024", 61000, "Orders", x),
                self.fig("orders", "FY2025", 120000, "Orders", x),
                self.fig("repeat_rate", "FY2025", 45, "45% of customers buy again")]
        a, b = self.ref("45% of customers"), self.ref("Repeat customers", x)
        return {**self.common(
            S("Customer base doubled in FY2025 but measured repeat purchasing is well below the deck's claim.",
              "inference", "New customers", "45% of customers"),
            [self.finding("retention", "negative", "high",
                          S("Repeat customers were 17,980 of 58,000 active customers in FY2025 (31%).", "evidence",
                            "Repeat customers", "Active customers", hint=x, derived=["M-repeat_rate-FY2025"])),
             self.finding("quality", "negative", "medium",
                          S("Returns and refunds were 4.1% of orders in FY2025; the top complaint is crumbled "
                            "product.", "evidence", "Returns and refunds")),
             self.finding("demand", "negative", "medium",
                          S("38% of surveyed customers cite price as the main reason they buy.", "evidence",
                            "cite price"))],
            [{"description": "The deck claims 45% of customers buy again within 90 days; the workbook shows "
                             "17,980 repeat customers out of 58,000 active in FY2025.", "evidence": [a, b]}]
            if a and b else []), "figures": [f for f in figs if f]}

    def _financial(self):
        S = self.S
        x = "financials"
        rows = [("revenue", "Revenue (USD)", 1500000, 3600000), ("cogs", "COGS (USD)", 870000, 1980000),
                ("gross_profit", "Gross profit (USD)", 630000, 1620000),
                ("marketing_spend", "Marketing spend (USD)", 520000, 1260000),
                ("fulfillment_cost", "Fulfilment cost (USD)", 210000, 468000),
                ("net_income", "Net income (USD)", -640000, -910000)]
        figs = []
        for metric, label, fy24, fy25 in rows:
            figs += [self.fig(metric, "FY2024", fy24, label, x), self.fig(metric, "FY2025", fy25, label, x)]
        figs.append(self.fig("revenue", "FY2025", 4200000, "FY2025 revenue of $4.2M"))
        return {**self.common(
            S("Revenue grew to 3,600,000 in FY2025 at a 45% gross margin, with a net loss of 910,000.", "evidence",
              "Revenue (USD)", "Gross profit (USD)", "Net income (USD)", hint=x),
            [self.finding("growth", "negative", "high",
                          S("The deck's FY2025 revenue ($4.2M, up 180%) exceeds the workbook's 3,600,000, which "
                            "implies 140% growth.", "inference", "FY2025 revenue of $4.2M", "Revenue (USD)",
                            derived=["M-revenue_growth-FY2025"])),
             self.finding("unit economics", "negative", "high",
                          S("Contribution after marketing and fulfilment was negative in FY2025 (-3.0% of revenue).",
                            "inference", derived=["M-contribution_margin-FY2025"])),
             self.finding("margin", "positive", "medium",
                          S("Gross margin was 45.0% in FY2025.", "inference", derived=["M-gross_margin-FY2025"]))],
            gaps=[{"item": "Cash balance and monthly burn", "why_it_matters": "Runway cannot be assessed.",
                   "request": "Latest bank statements and a monthly cash-flow statement."}]),
            "figures": [f for f in figs if f]}

    def _founders(self):
        S = self.S
        b = "bios"
        people = [{"name": "Maya Chen", "role": "CEO", "background": S(
                      "Eight years as snacks category manager at FreshMart.", "management_claim", "Maya Chen", hint=b)},
                  {"name": "Daniel Okafor", "role": "COO", "background": S(
                      "Six years running operations at PackRight Foods.", "management_claim", "Daniel Okafor",
                      hint=b)}]
        return {**self.common(
            S("Founders bring grocery category and contract-manufacturing experience.", "management_claim",
              "Maya Chen", "Daniel Okafor", hint=b),
            [self.finding("founder-market fit", "positive", "medium",
                          S("The CEO's category-management background is relevant to grocery expansion.",
                            "inference", "Maya Chen", hint=b)),
             self.finding("related party", "negative", "high",
                          S("The COO previously ran operations at PackRight Foods, the company's sole co-packer.",
                            "evidence", "Daniel Okafor", "single co-packer", hint=b))],
            gaps=[{"item": "Founder references and background checks", "why_it_matters": "Bios are self-reported.",
                   "request": "Two references per founder."}]), "people": people}

    def _risks(self):
        S = self.S
        contradictions = self.ids(r"- (\S+) CONTRADICTION: Sources disagree on revenue")
        risks = [
            {"title": "Single co-packer dependency", "category": "supply_chain", "severity": "high",
             "likelihood": "medium", "description": S("All production depends on PackRight Foods under an "
                                                      "annually renewing contract.", "evidence", "single co-packer"),
             "linked_ids": [], "mitigants": []},
            {"title": "Price competition", "category": "competition", "severity": "medium", "likelihood": "high",
             "description": S("A competitor cut prices by 10% while customers report buying mainly on price.",
                              "evidence", "Oatful cut prices", "cite price"), "linked_ids": [], "mitigants": []},
            {"title": "Traction overstated in the deck", "category": "data_integrity", "severity": "high",
             "likelihood": "high", "description": S("Deck revenue and customer counts exceed the financial "
                                                     "workbook.", "inference", derived=contradictions),
             "linked_ids": contradictions, "mitigants": []},
            # Faulty on purpose: no evidence and no links (dropped).
            {"title": "Labelling regulation", "category": "regulatory", "severity": "medium", "likelihood": "low",
             "description": S("New labelling rules may raise costs.", "unverified"), "linked_ids": [],
             "mitigants": []},
        ]
        return {**self.common(S("Key risks are supply concentration, price competition and overstated traction.",
                                "inference", "single co-packer", "Oatful cut prices")), "risks": risks}

    def _red_team(self):
        S = self.S
        x = "financials"
        objections = [
            {"target_id": "M-revenue_growth-FY2025", "severity": "high",
             "objection": S("The workbook shows 140% growth, not the 180% in the deck; traction claims are "
                            "overstated.", "evidence", "FY2025 revenue of $4.2M", "Revenue (USD)", hint=""),
             "requested_action": "Reconcile deck and workbook revenue with management accounts."},
            {"target_id": "M-period_gp_per_customer_to_cac-FY2025", "severity": "high",
             "objection": S("In-period gross profit per customer is 0.93x acquisition cost: acquisition does not yet pay back.", "inference",
                            derived=["M-period_gp_per_customer_to_cac-FY2025"]),
             "requested_action": "Cohort contribution by acquisition channel over 24 months."},
            {"target_id": "thesis", "severity": "medium",
             "objection": S("Price-led demand plus a competitor's 10% price cut threatens retention and margin.",
                            "evidence", "cite price", "Oatful cut prices"),
             "requested_action": "Price elasticity data and FY2026 promotional plan."},
            # Faulty on purpose: unknown target and a citation to a segment that does not exist.
            {"target_id": "FIN-F99", "severity": "low", "objection": S("Unsupported.", "inference"),
             "requested_action": "n/a"},
            {"target_id": "thesis", "severity": "medium",
             "objection": {"text": "Survey sample may be biased toward loyal customers.", "basis": "evidence",
                           "evidence": [{"segment_id": 999999999, "quote": "Survey of 1,200 Brightleaf customers"}],
                           "derived_from": []},
             "requested_action": "Survey methodology and response rate."},
        ]
        return {**self.common(S("The analysis relies on deck traction that the records do not support.",
                                "evidence", "FY2025 revenue of $4.2M", "Revenue (USD)")), "objections": objections}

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
        if "MKT-S2" in by_target:
            responses.append({"objection_id": by_target["MKT-S2"], "stance": "accept",
                              "response": S("Agreed: the only independent source sizes oat-based snack sales "
                                            "lower, at $5.1B.", "evidence", "Northfield Research")})
        if "BIZ-F2" in by_target:
            responses.append({"objection_id": by_target["BIZ-F2"], "stance": "rebut",
                              "response": S("The co-packer relationship is corroborated by a second section "
                                            "describing the COO's role at PackRight Foods.", "evidence",
                                            "Daniel Okafor")})
        if "M-period_gp_per_customer_to_cac-FY2025" in by_target:
            responses.append({"objection_id": by_target["M-period_gp_per_customer_to_cac-FY2025"], "stance": "rebut",
                              "response": S("Retention will improve after the round.", "unverified")})
        return {"thesis": [S("Real demand: the customer base doubled in FY2025.", "inference", "New customers",
                             hint="financials"),
                           S("Gross margin of 45.0% gives room to fund retail expansion if acquisition costs fall.",
                             "inference", derived=["M-gross_margin-FY2025"])],
                "recommendation": "invest", "conviction": "medium",
                "rationale": S("Growing brand with healthy gross margin, but unit economics after marketing are "
                               "negative and the deck overstates traction.", "inference",
                               derived=["M-gross_margin-FY2025", "M-contribution_margin-FY2025"]),
                "conditions": ["Reconciled FY2025 revenue and customer counts",
                               "Bank-verified cash balance and 12-month cash forecast before closing",
                               "Qualification of a second co-packer"],
                "open_questions": ["What is retention by acquisition channel?"],
                "responses": responses}
