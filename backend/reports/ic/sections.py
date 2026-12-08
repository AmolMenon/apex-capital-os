"""The 22 IC report sections (Workstream G): which evidence each subsection draws on, and what its absence implies.

A subsection with no supporting item is rendered as **Unavailable** with the investment implication of the
gap; it is never filled with generic text. Sections 20 to 22 are assembled deterministically (conditions from the
decision rules, the evidence register and the calculation register); no model writes them.

Reports generated before the 22-section layout keep their own 16-section layout (LEGACY_LAYOUT), so every earlier
version still reads and exports as it was generated.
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

GTM_TEXT = (r"channel|distribution|retail|marketplace|\bd2c\b|direct.to.consumer|quick.commerce|modern trade|"
            r"general trade|e-?commerce|amazon|flipkart|offline|go.to.market|\bgtm\b|distributor|wholesale|export",)
GROWTH_TEXT = (r"growth|expan|channel|new market|launch|distribution",)
PROJECTION_TEXT = (r"project|forecast|budget|\bplan\b|target|FY\s?\d{2,4}\s?[EPF]\b|\d{4}\s?[EPF]\b|estimate",)
TERMS_TEXT = (r"liquidation|preference|anti.?dilution|board seat|instrument|\bccps\b|\bsafe\b|convertible|term sheet|"
              r"\besop\b|option pool|pro.?rata|veto|protective provision|drag|tag.along",)
SCENARIO_KEYS = ("calc_breakeven_month:", "calc_funding_requirement:", "calc_funding_shortfall_within_horizon:")
RETURN_METRICS = ("exit_scenarios", "expected_moic", "exit_waterfall", "ownership_path", "post_round_ownership")


def _blocking_gap(it: Item) -> bool:
    return it.get("kind") == "gap" and bool((it.get("attributes") or {}).get("blocking"))


def _high_priority_request(it: Item) -> bool:
    """Requests whose answer blocks or conditions the decision (evidence/coverage.py: priority = impact x 10 +
    materiality; impact 1 blocking, 2 condition)."""
    p = (it.get("attributes") or {}).get("priority")
    return it.get("kind") == "information_request" and isinstance(p, int) and p < 30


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
        Sub("Company findings", sel(modules=("company",), kinds=("finding",)), "No company-level findings are evidenced."),
    ), "Describe the company factually from documents; mark management claims."),
    Section("founders_team", 3, "Founders and Team", (
        Sub("Founders and management", sel(kinds=("person",)), "Founders and management are not identified in the data room."),
        Sub("Execution and governance findings", sel(modules=("founders",), kinds=("finding",)),
            "No execution or governance evidence."),
        Sub("Key-person and governance risks", sel(kinds=("risk",), text=(r"team|founder|governance|key.person|hiring",)),
            "No team or governance risks recorded."),
    ), "Assess founders, team, execution history, gaps and key-person risk."),
    Section("product_business_model", 4, "Product and Business Model", (
        Sub("Business model and revenue streams", sel(modules=("business",), kinds=("finding",)),
            "The business model and revenue streams are not evidenced."),
        Sub("Customer problem and value proposition", sel(modules=("business", "commercial"), kinds=("finding",),
                                                         text=(r"customer|consumer|proposition|problem|need",)),
            "The customer problem and proposition are asserted only, not evidenced."),
        Sub("Product, pricing and brand evidence", sel(modules=("commercial",), kinds=("finding",)),
            "Product, pricing and brand claims are not evidenced in documents."),
        Sub("Product-market fit signals", sel(kinds=("consumer_motivation", "consumer_praise_theme", "consumer_repeat")),
            "No independent evidence of purchase motivation or product-market fit."),
        Sub("Retention indicators", any_of(sel(kinds=("metric",), metrics=("repeat_rate",)), sel(kinds=("consumer_repeat",))),
            "Retention is unevidenced: request cohort data before relying on repeat purchase."),
    ), "Explain the product, how the company makes money, the customer proposition and evidence of product-market fit."),
    Section("market", 5, "Market Opportunity", (
        Sub("Market size (TAM / SAM / SOM)", sel(kinds=("market_size",)),
            "No sourced market size: TAM/SAM/SOM are NOT stated. Commission sourced market research before relying on market size."),
        Sub("Market-size claims tested against the bottom-up estimate",
            sel(origin=("calculation",), metrics=("claimed_tam_vs_bottom_up", "claimed_sam_vs_bottom_up",
                                                  "top_down_vs_bottom_up", "implied_share_of_sam_today")),
            "No claimed market size has been tested against an independent estimate."),
        Sub("Market-model drivers and assumptions", sel(kinds=("assumption", "model_input")),
            "No analyst market model is recorded: market size rests on documents only."),
        Sub("Market structure, trends and growth drivers", sel(modules=("market",), kinds=("finding",)),
            "Market structure and trends are not evidenced in the data room."),
    ), "Present only sourced market sizing with its methodology; never compute TAM/SAM/SOM without sources."),
    Section("competition", 6, "Competitive Landscape", (
        Sub("Competitors and positioning", sel(kinds=("competitor",)), "No competitors identified from evidence."),
        Sub("Competitive analysis", sel(modules=("competition",), kinds=("finding",)), "No competitive analysis evidenced."),
        Sub("Consumer comparisons with competitors", sel(kinds=("consumer_competitor",)),
            "No consumer comparison with competitors collected."),
    ), "Compare competitors on positioning, pricing, distribution and evidence of advantage."),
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
    Section("distribution_gtm", 8, "Distribution and Go-to-Market", (
        Sub("Channels and distribution", sel(kinds=("finding",), text=GTM_TEXT),
            "The channel mix and distribution are not evidenced: request revenue by channel before relying on the go-to-market."),
        Sub("Acquisition efficiency", sel(kinds=("metric",), metrics=("cac", "marketing_to_revenue", "cac_payback_orders",
                                                                     "cac_payback_months")),
            "Acquisition efficiency cannot be assessed: marketing spend or new customers are missing."),
        Sub("Growth levers", sel(kinds=("finding", "thesis_pillar"), text=GROWTH_TEXT),
            "No evidence-backed growth levers identified."),
    ), "Assess channels, distribution reach, acquisition efficiency and the growth levers the evidence supports."),
    Section("financial_performance", 9, "Historical Financial Performance", (
        Sub("Reported figures (data room)", sel(kinds=("figure",)), "No reported financial figures extracted.", 12),
        Sub("Ingested financial statements (cell-referenced)", sel(origin=("financial_fact",)),
            "No financial statements ingested (run financial ingestion on the workbooks).", 12),
        Sub("Calculated metrics", sel(kinds=("metric",), modules=("financial",)), "No metrics calculated.", 24),
        Sub("Financial inconsistencies", sel(kinds=("contradiction",), text=(r"revenue|margin|cash|cost|profit|burn",)),
            "No contradictions between financial sources recorded."),
    ), "Analyse revenue, margins, costs, cash and burn; distinguish reported, reconstructed, calculated and assumed."),
    Section("unit_economics", 10, "Unit Economics", (
        Sub("Unit-economics metrics", sel(kinds=("metric",), metrics=UNIT_METRICS),
            "Unit economics cannot be assessed: inputs missing (see information requests).", 24),
    ), "Use only computed metrics; blended CAC is not paid CAC; in-period gross profit per customer is not LTV."),
    Section("projections", 11, "Financial Projections", (
        Sub("Management projections (as presented)", sel(kinds=("figure",), text=PROJECTION_TEXT),
            "The data room contains no management projections."),
        Sub("Apex projection model (analyst calculation)", sel(key=("calc_projection_summary:",)),
            "No projection model has been run: Apex does not extrapolate the company's financials without an analyst "
            "scenario model with stated assumptions."),
    ), "Separate management's projections (claims) from the analyst's model (calculations on stated assumptions)."),
    Section("valuation", 12, "Valuation and Transaction Structure", (
        Sub("Round and valuation inputs", sel(kinds=("figure",), metrics=("round_size", "pre_money_valuation",
                                                                          "proposed_cheque", "target_ownership_pct")),
            "No round size or valuation in the data room: valuation, ownership, dilution, MOIC and IRR are NOT computed."),
        Sub("Transaction terms", sel(kinds=("finding", "figure", "profile"), text=TERMS_TEXT),
            "No term sheet or instrument terms are evidenced: preferences, protections and governance rights are unknown."),
        Sub("Ownership, dilution and returns (calculated)", sel(origin=("calculation",), modules=("valuation",)),
            "No cap-table or exit model is recorded: ownership, dilution, MOIC and IRR are not computed.", 16),
    ), "Use only sourced valuation inputs; label every scenario illustrative; do not invent multiples."),
    Section("thesis", 13, "Investment Thesis", (
        Sub("Thesis pillars", sel(kinds=("thesis_pillar", "rationale")), "No thesis recorded."),
        Sub("Growth opportunities supported by evidence", sel(kinds=("finding",), text=GROWTH_TEXT),
            "No evidence-backed growth opportunities identified."),
    ), "State why the investment could succeed, resting each pillar on cited evidence."),
    Section("counter_thesis", 14, "Counter-Thesis", (
        Sub("Red-team objections", sel(kinds=("objection",)), "No red-team objections recorded: the red-team stage may not have run."),
        Sub("High and critical risks", RISK_HIGH, "No high or critical risk recorded."),
        Sub("Responses to objections", sel(kinds=("objection_response",)), "No responses recorded."),
        Sub("What must be proven before investing", sel(kinds=("gap", "information_request")),
            "No open requirements recorded.", 12),
    ), "State why it could fail, which assumptions carry the thesis and what would invalidate it."),
    Section("scenarios", 15, "Bull, Base and Bear Cases", (
        Sub("Operating scenarios (projection model)", sel(key=SCENARIO_KEYS + ("calc_projection_summary:",)),
            "No bull, base and bear operating model has been run: scenario outcomes are NOT stated. Apex does not "
            "invent scenario assumptions."),
        Sub("Return scenarios (exit model)", sel(origin=("calculation",), metrics=RETURN_METRICS),
            "No exit scenarios are modelled: scenario returns (MOIC, IRR) are NOT stated."),
    ), "Compare scenarios only from the recorded models; every assumption is the analyst's and is labelled so."),
    Section("risks", 16, "Key Investment Risks", (
        Sub("Risks (by severity)", sel(kinds=("risk",)), "No risks recorded: risk analysis may not have run.", 15),
        Sub("Mitigants", sel(kinds=("mitigant",)), "No mitigants recorded."),
        Sub("Contradictions between sources", sel(kinds=("contradiction",)), "No contradictions recorded.", 10),
        Sub("Consumer risks", sel(kinds=("consumer_complaint_theme",)), "No consumer complaint themes recorded."),
    ), "Prioritise risks by likelihood, severity and impact on returns."),
    Section("diligence_findings", 17, "Diligence Findings", (
        Sub("Findings by workstream", sel(kinds=("finding",)), "No diligence findings recorded.", 24),
        Sub("Contradictions resolved and open", sel(kinds=("contradiction",)), "No contradictions between sources recorded.", 10),
        Sub("Consumer diligence questions", sel(kinds=("consumer_question",)), "No consumer diligence question answered.", 8),
    ), "Summarise what diligence established, what it contradicted and what remains unverified."),
    Section("open_questions", 18, "Open Questions", (
        Sub("Top questions for management", sel(kinds=("top_question",)), "No open questions ranked.", 5),
        Sub("Information gaps", sel(kinds=("gap",)), "No information gaps recorded.", 15),
        Sub("Outstanding information requests", sel(kinds=("information_request",)), "No information requests open.", 15),
    ), "List the questions that would change the decision, most important first."),
    Section("recommendation", 19, "Investment Recommendation", (
        Sub("Recommendation and rationale", sel(kinds=("recommendation", "rationale")), "No recommendation recorded."),
    ), "Explain the decision, conditions, required diligence and what would change it. The decision itself is fixed by the rules."),
    Section("conditions_next_steps", 20, "Conditions Precedent and Next Steps", (
        Sub("Blocking information gaps", _blocking_gap, "No blocking information gap is open."),
        Sub("Priority information requests", _high_priority_request,
            "No information request that blocks or conditions the decision is open."),
    ), "State the conditions that must be met before investing and the next diligence steps; conditions come from the rules."),
)
RULES_ONLY = ("conditions_next_steps", "evidence_appendix", "calculations_appendix")
APPENDICES = (("evidence_appendix", 21, "Evidence Appendix"), ("calculations_appendix", 22, "Financial Calculations Appendix"))
BY_KEY = {s.key: s for s in SECTIONS}
ORDER = [s.key for s in SECTIONS] + [k for k, _, _ in APPENDICES]
TITLES = {s.key: f"{s.number}. {s.title}" for s in SECTIONS} | {k: f"{n}. {t}" for k, n, t in APPENDICES}

# The 16-section layout used by reports generated before the 22-section structure. Its sections are read, edited and
# exported as they were generated; they are not regenerated (a new report version uses the current layout).
LEGACY_LAYOUT = (("executive_summary", "1. Executive Summary"), ("company_overview", "2. Company Overview"),
                 ("problem_customer", "3. Problem and Customer Proposition"), ("market", "4. Market Analysis"),
                 ("competition", "5. Competitive Landscape"), ("product_brand", "6. Product and Brand Assessment"),
                 ("consumer_intelligence", "7. Consumer Intelligence"), ("financial_performance", "8. Financial Performance"),
                 ("unit_economics", "9. Unit Economics"), ("growth", "10. Growth Opportunities"),
                 ("management", "11. Management and Execution Assessment"), ("risks", "12. Risks and Red Flags"),
                 ("valuation", "13. Valuation and Returns"), ("thesis", "14. Investment Thesis and Counter-Thesis"),
                 ("recommendation", "15. Investment Recommendation"), ("appendices", "16. Appendices"))
LEGACY_ONLY = {k for k, _ in LEGACY_LAYOUT} - set(ORDER)


def layout(section_keys) -> list[tuple[str, str]]:
    """(key, numbered title) in report order: the legacy layout for a report that has legacy-only sections."""
    if LEGACY_ONLY & set(section_keys):
        return list(LEGACY_LAYOUT)
    return [(k, TITLES[k]) for k in ORDER]
