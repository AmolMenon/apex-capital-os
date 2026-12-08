"""M4: the 22-section IC report (Workstream G). Synthetic data, no model calls.

- Every section of the mandate's structure is present, in order, or explicitly unavailable with a reason.
- Financial projections and bull/base/bear cases come only from a recorded analyst scenario model; without one
  they say so instead of inventing figures.
- Conditions precedent come from the decision rules.
- The financial calculations appendix lists every calculated value with its formula and its inputs, and every
  input id resolves to an item in the evidence appendix.
- Reports generated with the earlier 16-section layout still read and export as generated.
"""
import re

import db.models as m
from finance.engine import service as FE
from reports.ic import compose as C
from reports.ic import service as S
from reports.ic.sections import LEGACY_LAYOUT, ORDER, TITLES
from tests.test_diligence_workflow import api, completed, deal, gateway, start, work  # noqa: F401 (fixtures)
from tests.test_ic_reports import _close, _consumer, _s, ready  # noqa: F401 (fixtures)

MANDATE = ["Executive Summary", "Company Overview", "Founders and Team", "Product and Business Model",
           "Market Opportunity", "Competitive Landscape", "Consumer Intelligence", "Distribution and Go-to-Market",
           "Historical Financial Performance", "Unit Economics", "Financial Projections",
           "Valuation and Transaction Structure", "Investment Thesis", "Counter-Thesis", "Bull, Base and Bear Cases",
           "Key Investment Risks", "Diligence Findings", "Open Questions", "Investment Recommendation",
           "Conditions Precedent and Next Steps", "Evidence Appendix", "Financial Calculations Appendix"]
BASE = {"start_monthly_revenue": 300000, "monthly_growth": "0.04", "gross_margin": "0.45", "variable_cost_pct": "0.12",
        "marketing_pct": "0.2", "fixed_costs_monthly": 90000, "opening_cash": 3000000, "months": 24}
SCENARIOS = {"currency": "USD", "buffer_months": 6,
             "scenarios": {"base": BASE, "bull": BASE | {"monthly_growth": "0.07"},
                           "bear": BASE | {"monthly_growth": "0.01", "gross_margin": "0.38"}}}


def _report(ready):  # noqa: F811
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "evidence_only")
    S.run_all(s, r)
    return s, r


def _section(md: str, title: str) -> str:
    part = md.split(f"## {title}\n", 1)[1]
    return re.split(r"\n## \d+\. ", part, maxsplit=1)[0]


def test_the_report_has_the_mandate_structure_in_order(ready):  # noqa: F811
    s, r = _report(ready)
    md = S.markdown(s, r)
    heads = [ln[3:] for ln in md.splitlines() if ln.startswith("## ")]
    assert heads == [f"{n}. {t}" for n, t in enumerate(MANDATE, 1)]
    assert [TITLES[k] for k in ORDER] == heads
    assert r.status == "complete"
    # a section with no evidence says what is missing and why it matters; it is never padded
    proj = _section(md, "11. Financial Projections")
    assert "**Unavailable.** No projection model has been run" in proj
    scen = _section(md, "15. Bull, Base and Bear Cases")
    assert "scenario outcomes are NOT stated" in scen and "MOIC, IRR) are NOT stated" in scen


def test_conditions_precedent_come_from_the_decision_rules(ready):  # noqa: F811
    s, r = _report(ready)
    sec = _section(S.markdown(s, r), "20. Conditions Precedent and Next Steps")
    rec = r.recommendation_basis
    assert f"Recommendation: **{rec['label']}**" in sec
    for c in rec["conditions"]:
        assert f"- {c}" in sec
    if rec["category"] not in ("invest", "invest_with_conditions"):
        assert "Not applicable" in sec
    assert "### Blocking information gaps" in sec and "### Priority information requests" in sec


def test_every_calculated_value_has_its_formula_and_inputs(ready):  # noqa: F811
    s, r = _report(ready)
    md = S.markdown(s, r)
    app = _section(md, "22. Financial Calculations Appendix")
    ids = {i["id"] for i in r.pack["items"]}
    by_id = {i["id"]: i for i in r.pack["items"]}
    computed = [i for i in r.pack["items"] if i["origin"] == "evidence_store" and i["kind"] == "metric"
                and i["classification"] == "analyst_calculation"]
    assert computed, "the synthetic run computes metrics"
    for i in computed:
        line = next(ln for ln in app.splitlines() if ln.startswith(f"- [{i['id']}] "))
        assert f"formula `{i['attributes']['formula']}`" in line, line
        assert f"= **{i['value']}**" in line
        cited = re.findall(r"\[([A-Z]\d+)\]", line.split("inputs:", 1)[1])
        assert cited and set(cited) <= ids, line
        # the cited inputs are the metric's own inputs (derived_from), and they are figures
        assert set(cited) == set(i["derived_from"])
        assert all(by_id[c]["kind"] == "figure" for c in cited), line
    # metrics that could not be computed are listed as such, with what is missing
    for i in r.pack["items"]:
        if i["origin"] == "evidence_store" and i["kind"] == "metric" and i["classification"] == "unavailable":
            assert re.search(rf"- \[{i['id']}\] .*\*\*not computed\*\*; formula `.*`; missing: ", app)
    # every citation anywhere in the report resolves in the evidence appendix
    assert set(re.findall(r"\[([A-Z]\d+)\]", md)) <= ids
    evid = _section(md, "21. Evidence Appendix")
    assert all(f"| {i} |" in evid for i in ids)


def test_projections_and_scenarios_come_from_the_analyst_model(ready):  # noqa: F811
    s = _s()
    FE.save_model(s, s.get(m.Decision, ready.decision), ready.user.id, "scenarios", "plan", SCENARIOS, "synthetic")
    s.commit()
    s, r = _report(ready)
    md = S.markdown(s, r)
    proj = _section(md, "11. Financial Projections")
    assert "No projection model has been run" not in proj
    for name in ("base", "bull", "bear"):
        assert f"Projection ({name} scenario, 24 months): month 24 revenue" in proj
    # the base case's month-24 revenue is the engine's own number: 300,000 x 1.04^23
    base = next(i for i in r.pack["items"] if i.get("metric") == "projection_summary:base")
    assert base["classification"] == "analyst_calculation" and base["attributes"]["scenario"] == "base"
    expected = format((300000 * __import__("decimal").Decimal("1.04") ** 23).quantize(__import__("decimal").Decimal(1)), "f")
    assert f"month 24 revenue {expected} USD" in base["text"]
    scen = _section(md, "15. Bull, Base and Bear Cases")
    assert "breakeven_month:bull" in scen and "breakeven_month:bear" in scen
    assert "scenario outcomes are NOT stated" not in scen
    app = _section(md, "22. Financial Calculations Appendix")
    line = next(ln for ln in app.splitlines() if f"[{base['id']}] projection_summary:base" in ln)
    assert "formula `revenue_t = revenue_t-1 x (1+g_t)" in line and "monthly_growth = 0.04 (assumption)" in line


def test_a_legacy_16_section_report_still_reads_as_generated(ready):  # noqa: F811
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "evidence_only")
    for key, title in LEGACY_LAYOUT:                      # as written by the earlier generator
        S._write(s, r, key, {"blocks": [], "markdown": f"Legacy text of {key}.\n", "validation": {}},
                 generator="evidence_only", user_id=ready.user.id)
    md = S.markdown(s, r)
    assert [ln[3:] for ln in md.splitlines() if ln.startswith("## ")] == [t for _, t in LEGACY_LAYOUT]
    assert "Legacy text of growth." in md and "Financial Projections" not in md
    assert S.keys(s, r) == [k for k, _ in LEGACY_LAYOUT]
    e = S.edit_section(s, r, "growth", "Analyst view.", ready.user.id)       # still editable
    assert e.status == "edited"
    try:
        S.generate_section(s, r, "growth")
    except S.ReportError as err:
        assert err.code == "LEGACY_SECTION"
    else:
        raise AssertionError("a legacy-only section must not be regenerated with the current layout")
    for fmt in ("pdf", "docx"):
        assert S.export(s, r, fmt)[0]


def test_appendix_functions_are_deterministic(ready):  # noqa: F811
    s, r = _report(ready)
    assert C.calculations_appendix(r.pack) == C.calculations_appendix(r.pack)
    assert C.evidence_appendix(r.pack)["markdown"] == S.current_sections(s, r)["evidence_appendix"].markdown
