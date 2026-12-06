"""Unit tests (no database) for the deterministic parts of the diligence workflow:
number gate, financial calculations, statement validation, playbooks and
recommendation limits. Synthetic values only."""
from decimal import Decimal as D

import pytest

from diligence import financials as FX
from diligence import numbers as N
from diligence.engine import cap_recommendation
from diligence.playbook import STAGE_ORDER, PlaybookError, available_playbooks, load_playbook
from diligence.schemas import (DraftRef, DraftStatement, Gap, Objection, ObjectionResponse, Risk, StageOutput,
                               Statement, ValidationReport)
from diligence.state import RunState
from diligence.validate import Validator

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- numbers
@pytest.mark.parametrize("text, values", [
    ("FY2025 revenue of $4.2M, up 180% year on year.", [D("4200000"), D("180")]),
    ("Revenue (USD) | 1500000 | 3600000", [D("1500000"), D("3600000")]),
    ("a $38B TAM and 62,000 customers", [D("38000000000"), D("62000")]),
    ("net loss of 910,000 and 1.2k orders", [D("910000"), D("1200")]),
    ("LTV/CAC of 0.93x in FY2025, Q3 2025", [D("0.93"), D("2025")]),   # "FY2025"/"Q3" tokens are labels
])
def test_numbers_are_extracted_with_scale(text, values):
    assert N.numbers_in(text) == values


def test_number_gate():
    allowed = {D("3600000"), D("0.45")}
    assert N.unsupported_numbers("Revenue of $3.6M at a 45.0% gross margin in 2025 with 3 founders", allowed) == []
    assert N.unsupported_numbers("Revenue of $3.9M", allowed) == ["3900000"]
    assert N.unsupported_numbers("The category grows 12% a year", allowed) == ["12"]   # % is never trivial
    assert N.unsupported_numbers("Contribution of -3.0%", {D("-0.03")}) == []          # sign-agnostic
    assert N.value_in_quote(-910000, "Net income (USD) | -640000 | -910000")
    assert not N.value_in_quote(900000, "FY2025 revenue of $4.2M")


# --------------------------------------------------------------------------- financials
def F(i, metric, period, value, unit="currency", src="data_room"):
    return FX.Fig(id=i, metric=metric, period=period, value=D(str(value)), unit=unit, source_class=src, document=i)


BASE = [F("r24", "revenue", "FY2024", 1500000), F("r25", "revenue", "FY2025", 3600000),
        F("c25", "cogs", "FY2025", 1980000), F("m25", "marketing_spend", "FY2025", 1260000),
        F("f25", "fulfillment_cost", "FY2025", 468000), F("n25", "new_customers", "FY2025", 42000, "count"),
        F("o25", "orders", "FY2025", 120000, "count"), F("a25", "active_customers", "FY2025", 58000, "count"),
        F("p25", "repeat_customers", "FY2025", 17980, "count")]


def metrics(figs):
    return {(r.name, r.period): r for r in FX.compute_metrics(figs)}


def test_unit_economics_are_computed_exactly():
    m = metrics(BASE)
    assert m[("gross_margin", "FY2025")].value == D("0.4500")
    assert m[("contribution_margin", "FY2025")].value == D("-0.0300")
    assert m[("cac", "FY2025")].value == D("30.00") and m[("aov", "FY2025")].value == D("30.00")
    assert m[("repeat_rate", "FY2025")].value == D("0.3100")
    assert m[("orders_per_customer", "FY2025")].value == D("2.07")
    # 30 * (120000/58000) * 0.45 = 27.931..., LTV/CAC = 0.931...
    assert m[("period_gp_per_customer", "FY2025")].value == D("27.93")
    assert m[("period_gp_per_customer_to_cac", "FY2025")].value == D("0.93")
    assert m[("cac_payback_orders", "FY2025")].value == D("2.22")
    assert m[("revenue_growth", "FY2025")].value == D("1.4000")
    assert m[("cac", "FY2025")].inputs == ["m25", "n25"] and m[("cac", "FY2025")].formula


def test_missing_inputs_are_reported_never_estimated():
    m = metrics([F("r25", "revenue", "FY2025", 100), F("c", "cash_balance", "FY2025", 50)])
    assert m[("gross_margin", "FY2025")].status == "unavailable"
    assert any("cogs" in x for x in m[("gross_margin", "FY2025")].missing)
    assert m[("runway_months", "LATEST")].status == "unavailable"
    assert ("cac", "FY2025") not in m        # no input at all: not applicable, not reported


def test_records_beat_presentations_and_conflicts_block_metrics():
    deck = F("deck", "revenue", "FY2025", 4200000, src="presentation")
    m = metrics([*BASE, deck])
    assert m[("gross_margin", "FY2025")].inputs[0] == "r25"
    conflicts = FX.figure_conflicts([*BASE, deck])
    assert [(c[0], c[1]) for c in conflicts] == [("revenue", "FY2025")]
    two_records = metrics([*BASE, F("r25b", "revenue", "FY2025", 3900000)])
    assert two_records[("gross_margin", "FY2025")].status == "unavailable"
    assert "revenue (conflicting)" in two_records[("gross_margin", "FY2025")].missing


def test_percent_figures_and_runway():
    assert FX.as_fraction(F("x", "repeat_rate", "FY2025", 45, "percent")) == D("0.45")
    m = metrics([F("c", "cash_balance", "2025-11", 2400000), F("b", "monthly_net_burn", "2025-11", 160000)])
    assert m[("runway_months", "2025-11")].value == D("15.0")
    assert metrics([F("d", "revenue", "FY2025", 0), F("e", "cogs", "FY2025", 1)])[("gross_margin", "FY2025")].note \
        == "division by zero"


@pytest.mark.parametrize("raw, norm", [("FY 2025", "FY2025"), ("2025", "FY2025"), ("fy25", "FY2025"),
                                       ("2025-03", "2025-03"), ("Q3 2025", "Q32025")])
def test_period_normalisation(raw, norm):
    assert FX.normalize_period(raw) == norm


# --------------------------------------------------------------------------- validator
SEGMENTS = {
    1: {"segment_id": 1, "text": "FY2025 revenue of $4.2M, up 180% year on year.", "filename": "Co_pitch_deck.pptx"},
    2: {"segment_id": 2, "text": "P&L\n2: Revenue (USD) | 1500000 | 3600000", "filename": "Co_financials.xlsx"},
}


def validator(report=None, **kw):
    def seg(i):
        s = SEGMENTS.get(i)
        return s and {**s, "integrity_verified": True, "document_id": "d", "version_id": "v", "version_no": 1,
                      "anchor_label": "x", "text_sha256": "0" * 64}
    return Validator(seg, load_playbook("consumer"), known_ids={"M-x"}, numbers_by_id={"M-x": {D("0.45")}},
                     global_numbers=set(), report=report or ValidationReport(), **kw)


def st(text, basis, *refs, derived=()):
    return DraftStatement(text=text, basis=basis, evidence=[DraftRef(segment_id=i, quote=q) for i, q in refs],
                          derived_from=list(derived))


def test_basis_rules():
    v = validator()
    deck_only = v.statement(st("Revenue was $4.2M.", "evidence", (1, "FY2025 revenue of $4.2M")))
    assert deck_only.basis == "management_claim" and deck_only.issues == ["presentation_only"]
    record = v.statement(st("Revenue was 3,600,000.", "evidence", (2, "Revenue (USD) | 1500000 | 3600000")))
    assert record.basis == "evidence"
    assert v.statement(st("Strong brand.", "evidence", (2, "not in the source text"))).basis == "unverified"
    assert v.statement(st("Margins look fine.", "inference")).basis == "unverified"
    assert v.statement(st("Margin is 45%.", "inference", derived=["M-x"])).basis == "inference"
    assert v.statement(st("Revenue was $9M.", "evidence", (2, "Revenue (USD) | 1500000 | 3600000"))) is None
    assert v.statement(st("x", "evidence", (999, "anything at all"))).basis == "unverified"
    assert v.report.refs_rejected == 2 and v.report.statements_rejected == 1


def test_tampered_or_trivial_quotes_are_rejected():
    def seg(i):
        return {**SEGMENTS[2], "integrity_verified": False, "document_id": "d", "version_id": "v", "version_no": 1,
                "anchor_label": "x", "text_sha256": "0" * 64}
    v = Validator(seg, load_playbook("consumer"), known_ids=set(), numbers_by_id={}, global_numbers=set(),
                  report=ValidationReport())
    assert v.ref(DraftRef(segment_id=2, quote="Revenue (USD)")) is None
    v2 = validator()
    assert v2.ref(DraftRef(segment_id=2, quote="P&L")) is None   # too short to be meaningful evidence
    assert v.report.reasons == {"ref_integrity_failed": 1}


# --------------------------------------------------------------------------- playbooks
def test_playbook_configuration():
    pb = load_playbook("consumer")
    assert "consumer" in available_playbooks() and tuple(s.id for s in pb.stages) == STAGE_ORDER
    assert pb.is_presentation("Brightleaf_pitch_deck.pptx", "pptx")
    assert pb.is_presentation("Company overview.pdf", "pdf") and not pb.is_presentation("model.xlsx", "xlsx")
    assert pb.stage("red_team").purpose == "grader"
    for bad in ("../etc/passwd", "fintech", "CONSUMER"):
        with pytest.raises(PlaybookError):
            load_playbook(bad)


# --------------------------------------------------------------------------- recommendation limits
def _state(objections=(), risks=(), gaps=()):
    out = StageOutput(stage="red_team", title="t", objections=list(objections), risks=list(risks), gaps=list(gaps))
    return RunState([out])


def _obj(i, sev):
    return Objection(id=i, target_id="thesis", severity=sev, requested_action="",
                     objection=Statement(text="x", basis="inference"), origin="red_team_model")


def test_open_issues_cap_the_recommendation():
    assert cap_recommendation("invest", _state(), []) == ("invest", [])
    rec, why = cap_recommendation("invest", _state([_obj("O1", "high")]), [])
    assert rec == "invest_with_conditions" and len(why) == 1 and "(O1)" in why[0] and why[0].startswith("High")
    rec, _ = cap_recommendation("invest", _state([_obj("O1", "critical")]), [])
    assert rec == "further_diligence"
    rebutted = [ObjectionResponse(objection_id="O1", stance="rebut", response=Statement(text="y", basis="evidence"))]
    assert cap_recommendation("invest", _state([_obj("O1", "critical")]), rebutted)[0] == "invest"
    gap = Gap(id="G", item="cash", why_it_matters="", request="", critical=True, origin="playbook")
    assert cap_recommendation("invest", _state(gaps=[gap]), [])[0] == "invest_with_conditions"
    risk = Risk(id="R", title="t", category="financial", severity="critical", likelihood="high",
                description=Statement(text="z", basis="inference"), origin="analysis")
    assert cap_recommendation("invest", _state(risks=[risk]), [])[0] == "further_diligence"
    assert cap_recommendation("pass", _state([_obj("O1", "critical")]), []) == ("pass", [])   # never raised


def test_computed_metrics_support_only_close_roundings():
    from diligence.schemas import Metric
    from diligence.state import RunState

    out = StageOutput(stage="financial", title="t", metrics=[
        Metric(id="M-cm", name="contribution_margin", period="FY2024", status="computed", value="-0.0667",
               unit="ratio", formula="f"),
        Metric(id="M-ltv", name="period_gp_per_customer", period="FY2025", status="computed", value="27.93",
               unit="currency", formula="f")])
    allowed = RunState([out]).global_numbers
    assert N.unsupported_numbers("Contribution was -6.7% and LTV about 28", allowed) == []
    assert N.unsupported_numbers("A 10% price cut", allowed) == ["10"]
