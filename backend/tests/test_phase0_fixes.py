"""Phase 0 product-audit fixes, tested directly (unit tier unless marked):

1. decision gates: issues counted once per root cause, accumulation, blocking gaps,
   conviction ceiling, consumer signals never gate alone, core-figure conflicts become
   conditions;
2. "not found" vs "not extracted": exhaustive probe before a requirement gap;
3. a critical playbook check that cannot run is a blocking gap, not a silent pass;
4. consumer scope reconciliation and proportionality;
5. clause-level complaint polarity;
6. honest naming of the in-period gross-profit-per-customer metric.
"""
import pytest

from consumer_intel.analysis import analyse_text, complaint_aspects
from consumer_intel.pipeline import normalize
from diligence.decision import decide
from diligence.engine import _Builder
from diligence.playbook import DecisionPolicy, load_playbook
from diligence.schemas import (Competitor, Contradiction, DraftStatement, Figure, Gap, Metric, Objection,
                               QuoteRef, Risk, StageOutput, Statement, ValidationReport)
from diligence.state import RunState
from diligence.validate import Validator

pytestmark = pytest.mark.unit
PB = load_playbook("consumer")
Q = QuoteRef(segment_id=1, quote="synthetic quote")


def _risk(i, sev, origin="deterministic", linked=(), rule=None, evidence=True):
    return Risk(id=i, title=f"risk {i}", category="financial", severity=sev, likelihood="high", origin=origin,
                linked_ids=list(linked), rule=rule,
                description=Statement(text=f"risk {i}", basis="evidence" if evidence else "inference",
                                      evidence=[Q] if evidence else []))


def _obj(i, target, sev="high"):
    return Objection(id=i, target_id=target, severity=sev, requested_action="", origin="deterministic",
                     objection=Statement(text=f"objection {i}", basis="inference"))


def _state(**kw):
    return RunState([StageOutput(stage="risks", title="t", **kw)])


# ---------------------------------------------------------------- 1. decision gates
def test_one_root_cause_is_one_issue():
    c = Contradiction(id="C1", description="Sources disagree on revenue for FY2025: 4200000, 3600000.",
                      evidence=[Q, Q], origin="deterministic", related=["F1", "F2"])
    st = _state(contradictions=[c], risks=[_risk("R1", "high", linked=["C1"])], objections=[_obj("O1", "C1")])
    d = decide("invest", "high", st, [])
    assert list(d.issues) == ["C1"]                       # conflict + its risk + its objection = one issue
    assert d.recommendation == "invest_with_conditions" and len(d.reasons) == 1
    assert d.reasons[0].startswith("High-severity issue: Unresolved source conflict")
    assert d.conviction == "medium"                       # ceiling while a high issue is open


@pytest.mark.parametrize("n, expected", [(3, "invest_with_conditions"), (4, "further_diligence")])
def test_issues_accumulate(n, expected):
    st = _state(risks=[_risk(f"R{i}", "high") for i in range(n)])
    d = decide("invest", "high", st, [])
    assert d.recommendation == expected
    if expected == "further_diligence":
        assert any("cannot credibly be handled as investment conditions" in r for r in d.reasons)
        assert d.conviction == "low"


def test_accumulation_limit_is_playbook_configurable():
    st = _state(risks=[_risk(f"R{i}", "high") for i in range(2)])
    assert decide("invest", "high", st, [], DecisionPolicy(max_high_issues_for_conditions=1)).recommendation \
        == "further_diligence"


def test_blocking_gap_explains_itself_in_plain_language():
    g = Gap(id="GAP-financial-cash", item="Current cash balance", why_it_matters="", request="Provide: cash.",
            critical=True, blocking=True, origin="playbook", search_status="found_unextracted")
    d = decide("invest", "high", _state(gaps=[g]), [])
    assert d.recommendation == "further_diligence"
    assert d.reasons == ["Decision-critical information missing: Current cash balance — possible evidence found "
                         "in the data room but not extracted; analyst review required (GAP-financial-cash)"]
    assert "Provide: cash. (GAP-financial-cash)" in d.conditions


def test_gates_never_raise_and_consumer_signals_never_gate_alone():
    st = _state(risks=[_risk("R1", "high", rule="ci_complaints_health")],
                gaps=[Gap(id="GAP-consumer-ci_complaints_health", item="Verify consumer hypothesis: health",
                          why_it_matters="", request="Obtain the complaint log.", origin="consumer")])
    d = decide("invest", "high", st, [])
    assert d.recommendation == "invest" and d.conviction == "high" and not d.reasons
    assert d.questions == ["Verify consumer hypothesis: health: Obtain the complaint log. "
                           "(GAP-consumer-ci_complaints_health)"]
    assert decide("pass", "low", _state(risks=[_risk("R1", "critical")]), []).recommendation == "pass"


def test_core_figure_conflicts_become_conditions():
    figs = [Figure(id="F1", metric="revenue", period="FY2025", value=4200000, unit="currency", evidence=Q,
                   source_class="presentation"),
            Figure(id="F2", metric="revenue", period="FY2025", value=3600000, unit="currency", evidence=Q,
                   source_class="data_room")]
    c = Contradiction(id="C1", description="Sources disagree on revenue for FY2025.", evidence=[Q, Q],
                      origin="deterministic", related=["F1", "F2"])
    st = RunState([StageOutput(stage="financial", title="t", figures=figs, contradictions=[c])])
    d = decide("invest", "medium", st, [])
    assert d.conditions == ["Reconcile the conflicting figures before closing: Sources disagree on revenue for "
                            "FY2025. (C1)"]


# ---------------------------------------------------------------- 2/3. gaps
def _builder(stage, state=None, tool=None):
    v = Validator(lambda i: None, PB, known_ids=set(), numbers_by_id={}, global_numbers=set(),
                  report=ValidationReport())
    return _Builder(PB.stage(stage), PB, state or RunState([]), v, tool=tool)


def _scan(matches, docs=4):
    return lambda name, **kw: {"documents_searched": docs, "matches": matches}


def test_requirement_gap_distinguishes_not_found_from_not_extracted():
    gaps = {g.id: g for g in _builder("financial", tool=_scan([]))._requirement_gaps(
        StageOutput(stage="financial", title="t"))}
    cash = gaps["GAP-financial-cash"]
    assert (cash.search_status, cash.searched_documents, cash.blocking) == ("not_found", 4, True)
    assert "Not found in any of the 4 data-room documents searched" in cash.why_it_matters

    hit = [{"segment_id": 7, "filename": "bank.pdf", "anchor_label": "p. 2", "term": "cash balance"}]
    gaps = {g.id: g for g in _builder("financial", tool=_scan(hit))._requirement_gaps(
        StageOutput(stage="financial", title="t"))}
    cash = gaps["GAP-financial-cash"]
    assert cash.search_status == "found_unextracted" and cash.candidate_locations == ["bank.pdf p. 2"]
    assert cash.request.startswith("Analyst review: confirm whether bank.pdf p. 2")


def test_founders_revenue_and_cash_block_a_decision():
    blocking = {r.id for s in PB.stages for r in s.required if r.blocks_investment}
    assert {"cash", "revenue_history", "founders_identified"} <= blocking


def _metric(name, value="0.4"):
    return Metric(id=f"M-{name}-FY2025", name=name, period="FY2025", status="computed", value=value,
                  unit="ratio", formula="x")


def test_a_deal_breaker_check_that_cannot_run_is_a_blocking_gap():
    st = RunState([StageOutput(stage="financial", title="t",
                               metrics=[_metric("gross_margin"), _metric("revenue_growth", "1.4")])])
    gaps = {g.id: g for g in _builder("risks", st)._check_gaps()}
    assert set(gaps) == {"GAP-check-short_runway"}       # runway needs a cash balance; the other checks ran
    g = gaps["GAP-check-short_runway"]
    assert g.blocking and g.critical and g.origin == "deterministic"
    assert decide("invest", "high", RunState([StageOutput(stage="risks", title="t", gaps=[g])]), []) \
        .recommendation == "further_diligence"


# ---------------------------------------------------------------- 4. consumer scope and proportionality
SNAP = {"terms": {"brand": ["Brightleaf"], "product": ["Brightleaf Barista"], "competitor": ["Avenly"]},
        "risks": [{"code": "ci_complaints_health", "title": "Consumer complaints about health",
                   "category": "regulatory", "severity": "high", "text": "3 items",
                   "quotes": [{"segment_id": 9, "quote": "Got a rash"}], "request": "Obtain the complaint log."}]}


def test_consumer_evidence_about_another_business_is_withheld():
    st = RunState([StageOutput(stage="competition", title="t", competitors=[
        Competitor(id="K1", name="Oatful", positioning=Statement(text="x", basis="evidence", evidence=[Q]))])])
    st.consumer = SNAP
    risks, gaps = _builder("risks", st, tool=_scan([]))._consumer_risks()
    assert risks == [] and [g.id for g in gaps] == ["GAP-consumer-scope"]
    why = gaps[0].why_it_matters
    assert "products (Brightleaf Barista) appear in the 4 data-room documents" in why
    assert "competitors (Avenly) differ from those named in the data room (Oatful)" in why


def test_consumer_signals_are_medium_severity_hypotheses_with_requests():
    st = RunState([])
    st.consumer = SNAP
    hit = [{"segment_id": 3, "filename": "deck.pptx", "anchor_label": "slide 7", "term": "Brightleaf Barista"}]
    b = _builder("risks", st, tool=_scan(hit))
    b.v.ref = lambda d: QuoteRef(segment_id=d.segment_id, quote=d.quote)      # quote verified
    risks, gaps = b._consumer_risks()
    (r,) = risks
    assert r.severity == "medium" and r.rule == "ci_complaints_health"
    assert {"public_consumer_source", "hypothesis"} <= set(r.description.issues)
    assert r.description.text.startswith("Hypothesis to verify")
    assert [(g.id, g.request, g.origin) for g in gaps] == [
        ("GAP-consumer-ci_complaints_health", "Obtain the complaint log.", "consumer")]


# ---------------------------------------------------------------- 5. polarity
@pytest.mark.parametrize("text, aspects", [
    ("Brightleaf Barista tastes great but the packaging leaks every time", ["packaging"]),
    ("Love the taste", []),
    ("The taste is bland", ["taste"]),
    ("not expensive at all, great value", []),
    ("packaging is lovely", []),
    ("The packaging is terrible", ["packaging"]),
    ("Moved to Avenly, Brightleaf got too expensive", ["price"]),
    ("Got a rash after drinking it", ["health"]),
])
def test_complaint_aspects_are_clause_level_and_polarity_aware(text, aspects):
    assert complaint_aspects(normalize(text)) == aspects


def test_positive_comment_with_one_complaint_clause_counts_only_that_complaint():
    a = analyse_text("Great taste, love it, but the jar leaks", [])
    assert a["aspects"] == ["packaging"]


# ---------------------------------------------------------------- 6. honest naming
def test_lifetime_label_on_an_in_period_metric_is_rejected():
    m = Metric(id="M-period_gp_per_customer_to_cac-FY2025", name="period_gp_per_customer_to_cac",
               period="FY2025", status="computed", value="0.93", unit="multiple", formula="x")
    st = RunState([StageOutput(stage="financial", title="t", metrics=[m])])
    v = Validator(lambda i: None, PB, known_ids=st.known_ids, numbers_by_id=st.numbers_by_id,
                  global_numbers=set(), report=ValidationReport())
    bad = v.statement(DraftStatement(text="LTV/CAC is 0.93x.", basis="inference", derived_from=[m.id]))
    good = v.statement(DraftStatement(text="In-period gross profit per customer is 0.93x CAC.", basis="inference",
                                      derived_from=[m.id]))
    assert bad is None and good is not None
    assert all("lifetime" not in r.title.lower() and "ltv" not in (r.metric or "") for r in PB.metric_rules)
