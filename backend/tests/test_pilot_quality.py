"""Pilot quality fixes (Phase 4B open findings #10, #12, #19, #20): adversarial unit tests."""
from decimal import Decimal

import pytest

from diligence import numbers as N
from diligence.relevance import relevant

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text,value", [
    ("1 200 000 units", "1200000"), ("1 200 000", "1200000"), ("1.200.000 EUR", "1200000"),
    ("3,6 Mio", "3600000"), ("₹1.2 Cr revenue", "12000000"), ("Rs. 2.5 crore", "25000000"),
    ("12 lakh orders", "1200000"), ("1,20,000 customers", "120000"), ("12,34,567", "1234567"),
    ("INR 3,50,000", "350000"), ("Rs 4,500 AOV", "4500"),
    # unchanged behaviour
    ("$3.6M", "3600000"), ("1,200", "1200"), ("0.8%", "0.8"), ("1.200 kg", "1.2"), ("(450,000)", "450000"),
])
def test_number_formats(text, value):
    assert Decimal(value) in [v.normalize() for v in N.numbers_in(text)] or \
        any(N.matches(v, Decimal(value)) for v in N.numbers_in(text))


def test_currency_prefixed_indian_amounts_are_not_bare():
    assert not N.supported(Decimal(4500), set(), bare=False)
    assert N.unsupported_numbers("AOV is Rs 4,500", set()) == ["4500"]


def test_sign_and_scale_still_enforced_with_new_formats():
    assert N.value_in_quote(12_000_000, "Revenue ₹1.2 Cr")
    assert not N.value_in_quote(1_200_000, "Revenue ₹1.2 Cr")      # lakh vs crore confusion refused
    assert not N.value_in_quote(450_000, "net loss (4,50,000)") is True and N.value_in_quote(-450_000, "(4,50,000)")


@pytest.mark.parametrize("claim,quote,ok", [
    ("Customers are fiercely loyal to the brand.", "Business model: subscriptions and grocery retail", False),
    ("Repeat customers grew to 4,100.", "Repeat customers: 4,100 in FY2025", True),
    ("Gross margin improved to 42%.", "GM 42% in FY2025", True),
    ("Strong retention.", "Repeat rate 38% across cohorts", True),
    ("The company has strong traction.", "Revenue FY2025: 3.6M", True),
    ("Founders previously scaled a D2C brand.", "Store count grew to 120 doors", False),
    ("Revenue is 3.6M.", "Total: 3,612,400", True),                 # number match counts as relevance
])
def test_relevance_screen(claim, quote, ok):
    assert relevant(claim, quote) is ok


def test_relevance_is_not_entailment():
    # documented limitation: shared words, opposite meaning, still "relevant"
    assert relevant("Churn rose sharply.", "Churn fell to 4%")


def _validator(seg_text, filename="board_minutes.docx", provenance=None):
    from diligence.playbook import load_playbook
    from diligence.schemas import ValidationReport
    from diligence.validate import Validator

    seg = {"segment_id": 1, "document_id": "d", "version_id": "v", "version_no": 1, "filename": filename,
           "anchor_label": "p1", "text_sha256": "x", "text": seg_text, "integrity_verified": True,
           "latest_version": True, "provenance": provenance}
    return Validator(lambda i: seg if i == 1 else None, load_playbook("consumer"), known_ids=set(),
                     numbers_by_id={}, global_numbers=set(), report=ValidationReport())


def _draft(text, basis, quote):
    from diligence.schemas import DraftStatement
    return DraftStatement(text=text, basis=basis, evidence=[{"segment_id": 1, "quote": quote}], derived_from=[])


def test_irrelevant_citation_is_removed_and_claim_downgraded():
    v = _validator("Business model: subscriptions and grocery retail channels")
    s = v.statement(_draft("Customers are fiercely loyal to the brand.", "inference",
                           "Business model: subscriptions and grocery retail"))
    assert s.basis == "unverified" and "citation_not_relevant" in s.issues and not s.evidence


def test_inference_resting_only_on_the_deck_is_flagged():
    v = _validator("Revenue grew 3x year on year", filename="pitch_deck.pptx")
    s = v.statement(_draft("Revenue growth is exceptional.", "inference", "Revenue grew 3x year on year"))
    assert s.basis == "inference" and "presentation_only" in s.issues


def test_provenance_overrides_filename_heuristic():
    v = _validator("Founder bios: twenty years in retail", filename="founders_memo.docx",
                   provenance="company_narrative")
    s = v.statement(_draft("The founders have twenty years in retail.", "evidence",
                           "Founder bios: twenty years in retail"))
    assert s.basis == "management_claim" and "presentation_only" in s.issues


def test_public_consumer_evidence_is_never_a_company_fact():
    v = _validator("Item C1 | Platform: youtube\nBrightleaf leaked again", filename="apex-consumer-evidence-x.docx",
                   provenance="public_consumer")
    s = v.statement(_draft("Packaging leaks are reported by consumers.", "evidence", "Brightleaf leaked again"))
    assert s.basis == "evidence" and "public_consumer_source" in s.issues
    from diligence.memo import label
    assert label(s) == "Consumer evidence"


def test_red_team_challenges_high_importance_positive_inferences():
    from diligence.engine import _Builder
    from diligence.playbook import load_playbook
    from diligence.schemas import Finding, StageOutput, Statement
    from diligence.state import RunState

    pb = load_playbook("consumer")
    deck_only = Finding(id="COM-F1", stage="commercial", topic="loyalty", signal="positive", importance="high",
                        statement=Statement(text="Customers are loyal.", basis="inference",
                                            evidence=[{"segment_id": 1, "quote": "Revenue grew 3x"}],
                                            issues=["presentation_only"]))
    plain = Finding(id="COM-F2", stage="commercial", topic="growth", signal="positive", importance="high",
                    statement=Statement(text="Growth will continue.", basis="inference", derived_from=["COM-F1"]))
    minor = Finding(id="COM-F3", stage="commercial", topic="x", signal="positive", importance="low",
                    statement=Statement(text="Minor.", basis="inference", derived_from=["COM-F1"]))
    state = RunState([StageOutput(stage="commercial", title="c", findings=[deck_only, plain, minor])])
    b = _Builder(pb.stage("red_team"), pb, state, v=None)
    objs = {o.target_id: o for o in b._deterministic_objections([])}
    assert "own presentation" in objs["COM-F1"].objection.text and objs["COM-F1"].severity == "medium"
    assert "inference" in objs["COM-F2"].objection.text
    assert "COM-F3" not in objs                                  # low importance is not challenged
