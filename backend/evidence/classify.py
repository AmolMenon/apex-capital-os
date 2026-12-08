"""The evidence classification rules, in one place.

Eight classes (a statement has exactly one; analysts may correct it):

  verified_fact          The statement is quoted verbatim from a company record in the data room
                         (financial statements, ledgers, contracts, order exports). "Verified" means
                         verified against that record; company records are not independently audited
                         unless the record says so.
  management_claim       Stated by the company in its own narrative or presentation material (pitch
                         deck, bios, memos), not corroborated by a record.
  third_party_claim      Stated by a third party (market study, auditor, bank, public consumer
                         comment). Reliability depends on the third party and is recorded on the source.
  analyst_calculation    Computed deterministically by Apex from other statements; always linked to
                         its inputs (derived_from). Never an estimate.
  analyst_interpretation A conclusion drawn from evidence or calculations (a finding, a risk, a thesis
                         pillar, a red-team objection); always linked to what it rests on.
  hypothesis             A proposition not yet supported: a drafted claim whose evidence could not be
                         verified, or a lead (e.g. from public consumer comments) to be tested.
  unavailable            Information required for the decision that the data room does not provide (a
                         gap), or a calculation that cannot be performed because inputs are missing.
  assumption             An input the analyst chose rather than observed (an obtainable market share, a
                         growth rate in a model). Attributed to the model and version that sets it; a
                         calculation resting on it is linked to it (derived_from).

Verification (separate from class): unverified, source_verified (the quote was found verbatim in the
hash-checked source text), analyst_verified, disputed (contradicted by other evidence of equal or
higher reliability), rejected (by an analyst; never deleted).
"""
from __future__ import annotations

FACT_CLASSES = ("verified_fact", "management_claim", "third_party_claim")
CLASSES = ("verified_fact", "management_claim", "third_party_claim", "analyst_calculation",
           "analyst_interpretation", "hypothesis", "unavailable", "assumption")
VERIFICATION = ("unverified", "source_verified", "analyst_verified", "disputed", "rejected")
RELATIONS = ("supports", "contradicts", "derived_from", "corroborates", "risk_basis", "challenges", "mitigates",
             "supersedes", "related")

# provenance tagged at upload -> (reliability, basis). Untagged documents fall back to the
# playbook's filename heuristic (data_room / presentation).
RELIABILITY = {
    "record": ("high", "Company record in the data room; company-provided, not independently audited unless stated."),
    "third_party": ("medium", "Third-party document in the data room; independence and method not yet verified."),
    "company_narrative": ("low", "Company narrative (self-reported)."),
    "presentation": ("low", "Company presentation material (self-reported, promotional)."),
    "public_consumer": ("low", "Public consumer comments: unsampled, authors unverified."),
    "untagged_data_room": ("medium", "Data-room document without a provenance tag (treated as a record by the "
                                     "filename heuristic)."),
    "untagged_presentation": ("low", "Untagged document treated as company presentation by the filename heuristic."),
    "analyst": ("medium", "Analyst-provided."),
}
RANK = {"high": 3, "medium": 2, "low": 1, "unknown": 0}


def effective_provenance(provenance: str | None, source_class: str) -> str:
    if provenance:
        return provenance
    return "untagged_presentation" if source_class == "presentation" else "untagged_data_room"


def classify(basis: str, provenances: list[str], issues: list[str] | None = None) -> str:
    """Class of an extracted statement from its validated basis and the provenance of the
    sources it quotes."""
    issues = issues or []
    if basis == "unavailable":
        return "unavailable"
    if basis == "unverified":
        return "hypothesis"
    if "hypothesis" in issues:
        return "hypothesis"
    if basis == "inference":
        return "analyst_interpretation"
    if "public_consumer_source" in issues or (provenances and all(p == "public_consumer" for p in provenances)):
        return "third_party_claim"
    if basis == "evidence" and any(p in ("record", "untagged_data_room") for p in provenances):
        return "verified_fact"
    if any(p in ("third_party", "public_consumer") for p in provenances):
        return "third_party_claim"
    return "management_claim"


def initial_verification(cls: str, has_quotes: bool) -> str:
    if cls in ("verified_fact", "management_claim", "third_party_claim"):
        return "source_verified" if has_quotes else "unverified"
    if cls == "analyst_calculation":
        return "source_verified"      # deterministic; quality depends on its inputs (linked)
    return "unverified"               # interpretations, hypotheses and gaps are not "verified"


def confidence(cls: str, verification: str, inputs_verified: bool | None = None) -> str | None:
    if cls == "unavailable":
        return None
    if verification in ("rejected",):
        return "low"
    base = {"verified_fact": "high", "third_party_claim": "medium", "management_claim": "low",
            "analyst_interpretation": "medium", "hypothesis": "low", "assumption": "low",
            "analyst_calculation": "high" if inputs_verified else "medium"}[cls]
    if verification == "disputed":
        return {"high": "medium", "medium": "low", "low": "low"}[base]
    return base
