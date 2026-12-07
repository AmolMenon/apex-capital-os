"""The 16 IC report sections: which evidence each subsection draws on, and what its absence implies.

A subsection with no supporting item is rendered as **Unavailable** with the investment implication of the
gap; it is never filled with generic text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

Item = dict
Sel = Callable[[Item], bool]


def sel(kinds=(), modules=(), key=(), metrics=(), origin=(), text=(), cls=()) -> Sel:
    rx = re.compile("|".join(text), re.I) if text else None

    def f(it: Item) -> bool:
        if origin and it.get("origin") not in origin:
            return False
        if kinds and it.get("kind") not in kinds:
            return False
        if modules and it.get("module") not in modules:
            return False
        if metrics and (it.get("metric") or "") not in metrics:
            return False
        if cls and it.get("classification") not in cls:
            return False
        if key and not any(k in (it.get("key") or "") for k in key):
            return False
        if rx and not rx.search(f"{it.get('key') or ''} {it.get('text') or ''}"):
            return False
        return True
    return f


def any_of(*fs: Sel) -> Sel:
    return lambda it: any(f(it) for f in fs)


@dataclass(frozen=True)
class Sub:
    title: str
    select: Sel
    missing: str            # investment implication when nothing supports this subsection
    limit: int = 8


@dataclass(frozen=True)
class Section:
    key: str
    number: int
    title: str
    subs: tuple[Sub, ...]
    guidance: str           # what the section must achieve (LLM mode)


UNIT_METRICS = ("cac", "aov", "gross_margin", "contribution_margin", "repeat_rate", "orders_per_customer",
                "period_gp_per_customer", "period_gp_per_customer_to_cac", "cac_payback_orders", "marketing_to_revenue")
FIN_FIGURES = ("revenue", "cogs", "gross_profit", "marketing_spend", "fulfillment_cost", "operating_expenses",
               "net_income", "cash_balance", "monthly_net_burn")
RISK_HIGH = sel(kinds=("risk",), text=(r"\b(critical|high)\b",))

SECTIONS: tuple[Section, ...] = (
    Section("executive_summary", 1, "Executive Summary", (
        Sub("Company overview", sel(kinds=("profile",)), "Company identity is not established from documents.", 5),
        Sub("Investment opportunity and thesis", sel(kinds=("thesis_pillar", "rationale")), "No thesis has been drafted from evidence."),
        Sub("Business model", sel(modules=("business",), kinds=("finding",)), "The business model is not evidenced.", 4),
        Sub("Major concerns", any_of(RISK_HIGH, sel(kinds=("contradiction",))), "No high or critical risk is recorded in the risk register or the analysis (check that risk analysis ran).", 6),
        Sub("Financial snapshot", any_of(sel(kinds=("metric",), text=(r"computed|=",)), sel(origin=("financial_fact",), metrics=("net_revenue", "gross_profit", "cash", "cfo"))),
            "No financial snapshot can be given: no computed metrics or ingested statements.", 6),
        Sub("Consumer evidence", sel(kinds=("consumer_sample", "consumer_sentiment")), "No consumer evidence collected.", 3),
        Sub("Proposed decision", sel(kinds=("recommendation",)), "No recommendation recorded by the diligence workflow.", 2),
    ), "Summarise the opportunity, highlights, concerns, financial snapshot and decision in under 400 words."),
    Section("company_overview", 2, "Company Overview", (
        Sub("Profile and milestones", sel(kinds=("profile",)), "Founding story and milestones are not documented."),
        Sub("Founders and management", sel(kinds=("person",)), "Founders and management are not identified in the data room."),
        Sub("Business model, products and distribution", sel(modules=("business", "company"), kinds=("finding",)),
            "Product portfolio and distribution are not evidenced."),
    ), "Describe the company factually from documents; mark management claims."),
    Section("problem_customer", 3, "Problem and Customer Proposition", (
        Sub("Customer problem and value proposition", sel(modules=("business", "commercial"), kinds=("finding",),
                                                         text=(r"customer|consumer|proposition|problem|need",)),
            "The customer problem and proposition are asserted only, not evidenced."),
        Sub("Purchase motivations and product-market fit signals", sel(kinds=("consumer_motivation", "consumer_praise_theme",
                                                                          "consumer_repeat")),
            "No independent evidence of purchase motivation or product-market fit."),
        Sub("Retention indicators", any_of(sel(kinds=("metric",), metrics=("repeat_rate",)), sel(kinds=("consumer_repeat",))),
            "Retention is unevidenced: request cohort data before relying on repeat purchase."),
    ), "Explain the customer problem, proposition and evidence of product-market fit."),
    Section("market", 4, "Market Analysis", (
        Sub("Market size (TAM / SAM / SOM)", sel(kinds=("market_size",)),
            "No sourced market size: TAM/SAM/SOM are NOT stated. Commission sourced market research before relying on market size."),
        Sub("Market-size claims tested against the bottom-up estimate",
            sel(origin=("calculation",), metrics=("claimed_tam_vs_bottom_up", "claimed_sam_vs_bottom_up",
                                                  "top_down_vs_bottom_up", "implied_share_of_sam_today")),
            "No claimed market size has been tested against an independent estimate."),
        Sub("Market structure, trends and growth drivers", sel(modules=("market",), kinds=("finding",)),
            "Market structure and trends are not evidenced in the data room."),
    ), "Present only sourced market sizing with its methodology; never compute TAM/SAM/SOM without sources."),
    Section("competition", 5, "Competitive Landscape", (
        Sub("Competitors and positioning", sel(kinds=("competitor",)), "No competitors identified from evidence."),
        Sub("Competitive analysis", sel(modules=("competition",), kinds=("finding",)), "No competitive analysis evidenced."),
        Sub("Consumer comparisons with competitors", sel(kinds=("consumer_competitor",)),
            "No consumer comparison with competitors collected."),
    ), "Compare competitors on positioning, pricing, distribution and evidence of advantage."),
    Section("product_brand", 6, "Product and Brand Assessment", (
        Sub("Product, pricing and brand evidence", sel(modules=("commercial",), kinds=("finding",)),
            "Product, pricing and brand claims are not evidenced in documents."),
        Sub("Consumer praise themes", sel(kinds=("consumer_praise_theme",)), "No consumer praise themes found."),
        Sub("Consumer complaint themes", sel(kinds=("consumer_complaint_theme",)), "No consumer complaint themes found."),
    ), "Assess product quality, differentiation, pricing, packaging and brand defensibility."),
    Section("consumer_intelligence", 7, "Consumer Intelligence", (
        Sub("Sample, coverage and sentiment", sel(kinds=("consumer_sample", "consumer_sentiment")),
            "No consumer intelligence collected: run Discover Consumer Reviews."),
        Sub("Complaints, praise and repeat signals", sel(kinds=("consumer_complaint_theme", "consumer_praise_theme",
                                                                "consumer_repeat", "consumer_motivation")),
            "No consumer themes identified."),
        Sub("Diligence questions answered from consumer evidence", sel(kinds=("consumer_question",)),
            "No diligence question can be answered from the consumer sample.", 8),
        Sub("Representative verbatims", sel(kinds=("consumer_verbatim",)), "No verbatims available.", 6),
        Sub("Consumer implications and limitations", sel(kinds=("consumer_implication", "consumer_limitation")),
            "Consumer limitations unknown.", 10),
    ), "Integrate consumer findings with counts and links; never generalise beyond the collected sample."),
    Section("financial_performance", 8, "Financial Performance", (
        Sub("Reported figures (data room)", sel(kinds=("figure",)), "No reported financial figures extracted.", 12),
        Sub("Ingested financial statements (cell-referenced)", sel(origin=("financial_fact",)),
            "No financial statements ingested (run financial ingestion on the workbooks).", 12),
        Sub("Calculated metrics", sel(kinds=("metric",), modules=("financial",)), "No metrics calculated.", 24),
        Sub("Financial inconsistencies", sel(kinds=("contradiction",), text=(r"revenue|margin|cash|cost|profit|burn",)),
            "No contradictions between financial sources recorded."),
    ), "Analyse revenue, margins, costs, cash and burn; distinguish reported, reconstructed, calculated and assumed."),
    Section("unit_economics", 9, "Unit Economics", (
        Sub("Unit-economics metrics", sel(kinds=("metric",), metrics=UNIT_METRICS),
            "Unit economics cannot be assessed: inputs missing (see information requests).", 24),
    ), "Use only computed metrics; blended CAC is not paid CAC; in-period gross profit per customer is not LTV."),
    Section("growth", 10, "Growth Opportunities", (
        Sub("Growth evidence", sel(kinds=("finding", "thesis_pillar"), text=(r"growth|expan|channel|new market|launch|distribution",)),
            "No evidence-backed growth opportunities identified."),
    ), "List growth levers only where evidence supports them; label hypotheses."),
    Section("management", 11, "Management and Execution Assessment", (
        Sub("Team", sel(kinds=("person",)), "Management team not documented."),
        Sub("Execution and governance findings", sel(modules=("founders",), kinds=("finding",)),
            "No execution or governance evidence."),
        Sub("Key-person and governance risks", sel(kinds=("risk",), text=(r"team|founder|governance|key.person|hiring",)),
            "No team or governance risks recorded."),
    ), "Assess founders, team, execution history, gaps and key-person risk."),
    Section("risks", 12, "Risks and Red Flags", (
        Sub("Risks (by severity)", sel(kinds=("risk",)), "No risks recorded: risk analysis may not have run.", 15),
        Sub("Mitigants", sel(kinds=("mitigant",)), "No mitigants recorded."),
        Sub("Contradictions between sources", sel(kinds=("contradiction",)), "No contradictions recorded.", 10),
        Sub("Red-team objections", sel(kinds=("objection",)), "No red-team objections recorded."),
        Sub("Consumer risks", sel(kinds=("consumer_complaint_theme",)), "No consumer complaint themes recorded."),
    ), "Prioritise risks by likelihood, severity and impact on returns."),
    Section("valuation", 13, "Valuation and Returns", (
        Sub("Round and valuation inputs", sel(kinds=("figure",), metrics=("round_size", "pre_money_valuation")),
            "No round size or valuation in the data room: valuation, ownership, dilution, MOIC and IRR are NOT computed."),
        Sub("Ownership, dilution and returns (calculated)", sel(origin=("calculation",), modules=("valuation",)),
            "No cap-table or exit model is recorded: ownership, dilution, MOIC and IRR are not computed.", 16),
    ), "Use only sourced valuation inputs; label every scenario illustrative; do not invent multiples."),
    Section("thesis", 14, "Investment Thesis and Counter-Thesis", (
        Sub("Thesis", sel(kinds=("thesis_pillar", "rationale")), "No thesis recorded."),
        Sub("Counter-thesis (objections and high risks)", any_of(sel(kinds=("objection",)), RISK_HIGH),
            "No counter-thesis recorded: red-team stage may not have run."),
        Sub("Responses to objections", sel(kinds=("objection_response",)), "No responses recorded."),
        Sub("What must be proven before investing", sel(kinds=("gap", "information_request")),
            "No open requirements recorded.", 12),
    ), "State why it could succeed, why it could fail, key assumptions and what would invalidate the thesis."),
    Section("recommendation", 15, "Investment Recommendation", (
        Sub("Recommendation and rationale", sel(kinds=("recommendation", "rationale")), "No recommendation recorded."),
        Sub("Top five questions for management", sel(kinds=("top_question",)), "No open questions ranked.", 5),
        Sub("Outstanding information requests", sel(kinds=("information_request",)), "No information requests open.", 15),
    ), "Explain the decision, conditions, required diligence and what would change it. The decision itself is fixed by the rules."),
)
BY_KEY = {s.key: s for s in SECTIONS}
ORDER = [s.key for s in SECTIONS] + ["appendices"]
