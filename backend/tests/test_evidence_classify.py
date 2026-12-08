"""Evidence classification rules (report platform Phase 1). Unit tier: no database."""
import pytest

from evidence import classify as C

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("basis, provs, issues, expected", [
    ("evidence", ["record"], [], "verified_fact"),
    ("evidence", ["untagged_data_room"], [], "verified_fact"),
    ("evidence", ["record", "presentation"], [], "verified_fact"),
    ("evidence", ["third_party"], [], "third_party_claim"),
    ("evidence", ["presentation"], [], "management_claim"),
    ("management_claim", ["record"], [], "management_claim"),        # the company's statement, not the record
    ("evidence", ["company_narrative"], [], "management_claim"),
    ("evidence", ["public_consumer"], ["public_consumer_source"], "third_party_claim"),
    ("inference", ["record"], [], "analyst_interpretation"),
    ("inference", [], ["hypothesis"], "hypothesis"),
    ("unverified", ["record"], [], "hypothesis"),
    ("unavailable", [], [], "unavailable"),
])
def test_classification(basis, provs, issues, expected):
    assert C.classify(basis, provs, issues) == expected


def test_eight_classes_and_fact_subset():
    assert len(C.CLASSES) == 8 and set(C.FACT_CLASSES) < set(C.CLASSES) and "assumption" in C.CLASSES


@pytest.mark.parametrize("cls, ver, inputs, expected", [
    ("verified_fact", "source_verified", None, "high"),
    ("verified_fact", "disputed", None, "medium"),
    ("management_claim", "source_verified", None, "low"),
    ("third_party_claim", "source_verified", None, "medium"),
    ("analyst_calculation", "source_verified", True, "high"),
    ("analyst_calculation", "source_verified", False, "medium"),
    ("hypothesis", "unverified", None, "low"),
    ("unavailable", "unverified", None, None),
])
def test_confidence(cls, ver, inputs, expected):
    assert C.confidence(cls, ver, inputs) == expected


def test_untagged_documents_follow_the_filename_heuristic():
    assert C.effective_provenance(None, "presentation") == "untagged_presentation"
    assert C.effective_provenance(None, "data_room") == "untagged_data_room"
    assert C.effective_provenance("third_party", "data_room") == "third_party"
    assert C.RELIABILITY["presentation"][0] == "low" and C.RELIABILITY["record"][0] == "high"
