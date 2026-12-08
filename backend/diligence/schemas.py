"""Diligence schemas.

Two layers:
* Draft*: what a model must return (structured output). Drafts are untrusted.
* Validated models: what the platform stores, after deterministic validation
  (diligence/validate.py). Every statement carries a basis label:

  evidence          supported by a verified quote from a data-room record
  management_claim  stated by the company (pitch deck / presentation) and not
                    corroborated by a data-room record
  inference         an analytical conclusion derived from cited evidence or
                    from earlier validated findings/metrics (by id)
  unverified        asserted without verifiable support
  unavailable       the information is not in the data room

Ids are assigned by the platform, never taken from the model.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent_runtime.schemas import AgentInput, AgentOutput

Basis = Literal["evidence", "management_claim", "inference", "unverified", "unavailable"]
Level = Literal["low", "medium", "high"]
Severity = Literal["low", "medium", "high", "critical"]
Recommendation = Literal["invest", "invest_with_conditions", "further_diligence", "pass"]
RECOMMENDATION_ORDER = ("pass", "further_diligence", "invest_with_conditions", "invest")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- drafts (model output)
class DraftRef(_Strict):
    segment_id: int
    quote: str = Field(min_length=1, max_length=600)


class DraftStatement(_Strict):
    text: str = Field(min_length=1, max_length=1200)
    basis: Basis
    evidence: list[DraftRef] = Field(default_factory=list, max_length=6)
    derived_from: list[str] = Field(default_factory=list, max_length=8)


class DraftFinding(_Strict):
    topic: str = Field(max_length=80)
    signal: Literal["positive", "negative", "neutral"]
    importance: Level
    statement: DraftStatement


class DraftContradiction(_Strict):
    description: str = Field(max_length=600)
    evidence: list[DraftRef] = Field(min_length=2, max_length=4)


class DraftGap(_Strict):
    item: str = Field(max_length=200)
    why_it_matters: str = Field(max_length=400)
    request: str = Field(max_length=400)


class DraftFigure(_Strict):
    metric: str = Field(max_length=40)
    period: str = Field(max_length=30)
    value: float
    evidence: DraftRef


class DraftMarketSize(_Strict):
    kind: Literal["TAM", "SAM", "SOM"]
    value: float
    currency: str = Field(max_length=8)
    geography: str = Field(max_length=80)
    year: Optional[int] = None
    source_type: Literal["management_estimate", "third_party", "data_room_analysis"]
    evidence: DraftRef


class DraftCompetitor(_Strict):
    name: str = Field(max_length=120)
    positioning: DraftStatement


class DraftPerson(_Strict):
    name: str = Field(max_length=120)
    role: str = Field(max_length=120)
    background: DraftStatement


ProfileFieldName = Literal["company_name", "product", "category", "business_model", "founded", "headquarters",
                           "stage", "round", "use_of_funds"]


class DraftProfileField(_Strict):
    field: ProfileFieldName
    statement: DraftStatement


class DraftRisk(_Strict):
    title: str = Field(max_length=160)
    category: str = Field(max_length=40)
    severity: Severity
    likelihood: Level
    description: DraftStatement
    linked_ids: list[str] = Field(default_factory=list, max_length=10)
    mitigants: list[DraftStatement] = Field(default_factory=list, max_length=4)


class DraftObjection(_Strict):
    target_id: str = Field(max_length=60)
    severity: Severity
    objection: DraftStatement
    requested_action: str = Field(max_length=400)


class DraftObjectionResponse(_Strict):
    objection_id: str = Field(max_length=60)
    stance: Literal["accept", "rebut", "open"]
    response: DraftStatement


class StageDraft(_Strict):
    """Common part of every analysis stage's model output."""
    summary: DraftStatement
    findings: list[DraftFinding] = Field(default_factory=list, max_length=20)
    contradictions: list[DraftContradiction] = Field(default_factory=list, max_length=10)
    gaps: list[DraftGap] = Field(default_factory=list, max_length=12)


class IntakeDraft(StageDraft):
    profile: list[DraftProfileField] = Field(default_factory=list, max_length=12)
    figures: list[DraftFigure] = Field(default_factory=list, max_length=20)


class FiguresDraft(StageDraft):
    figures: list[DraftFigure] = Field(default_factory=list, max_length=60)


class MarketDraft(StageDraft):
    market_sizes: list[DraftMarketSize] = Field(default_factory=list, max_length=9)


class CompetitionDraft(StageDraft):
    competitors: list[DraftCompetitor] = Field(default_factory=list, max_length=15)


class FoundersDraft(StageDraft):
    people: list[DraftPerson] = Field(default_factory=list, max_length=12)


class RiskDraft(StageDraft):
    risks: list[DraftRisk] = Field(default_factory=list, max_length=20)


class RedTeamDraft(StageDraft):
    objections: list[DraftObjection] = Field(default_factory=list, max_length=20)


class MemoDraft(_Strict):
    thesis: list[DraftStatement] = Field(default_factory=list, max_length=8)
    recommendation: Recommendation
    conviction: Level
    rationale: DraftStatement
    conditions: list[str] = Field(default_factory=list, max_length=8)
    open_questions: list[str] = Field(default_factory=list, max_length=10)
    responses: list[DraftObjectionResponse] = Field(default_factory=list, max_length=20)


# --------------------------------------------------------------------------- validated (stored)
class QuoteRef(_Strict):
    segment_id: int
    quote: str


class Source(_Strict):
    segment_id: int
    document_id: str
    version_id: str
    version_no: int
    filename: str
    anchor_label: str
    text_sha256: str
    source_class: Literal["data_room", "presentation", "third_party", "public_consumer"]


class Statement(_Strict):
    text: str
    basis: Basis
    evidence: list[QuoteRef] = Field(default_factory=list)
    derived_from: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)   # e.g. downgraded from evidence: presentation_only


class Finding(_Strict):
    id: str
    stage: str
    topic: str
    signal: str
    importance: str
    statement: Statement


class Figure(_Strict):
    id: str
    metric: str
    period: str
    value: float
    unit: str
    evidence: QuoteRef
    source_class: str
    ledger_fact: Optional[str] = None   # public id of the normalised finance fact this figure is taken from


class Metric(_Strict):
    id: str
    name: str
    period: str
    status: Literal["computed", "unavailable"]
    value: Optional[str] = None       # decimal string, computed deterministically
    unit: str
    formula: str
    inputs: list[str] = Field(default_factory=list)    # figure ids
    missing: list[str] = Field(default_factory=list)   # input metrics not available
    note: Optional[str] = None


class MarketSize(_Strict):
    id: str
    kind: str
    value: float
    currency: str
    geography: str
    year: Optional[int]
    source_type: str
    basis: Basis
    evidence: QuoteRef


class Competitor(_Strict):
    id: str
    name: str
    positioning: Statement


class Person(_Strict):
    id: str
    name: str
    role: str
    background: Statement


class ProfileField(_Strict):
    field: str
    statement: Statement


class Contradiction(_Strict):
    id: str
    description: str
    evidence: list[QuoteRef]
    origin: Literal["analysis", "deterministic"]
    related: list[str] = Field(default_factory=list)


class Gap(_Strict):
    id: str
    item: str
    why_it_matters: str
    request: str
    critical: bool = False
    origin: Literal["analysis", "playbook", "deterministic", "consumer"]
    blocking: bool = False          # playbook: no investment decision without it
    # Result of the exhaustive data-room scan done before declaring the item missing:
    # not_found = absent from every searched document; found_unextracted = possible
    # evidence exists but the workflow did not extract it (analyst review needed).
    search_status: Optional[Literal["not_found", "found_unextracted", "not_searched"]] = None
    searched_documents: Optional[int] = None
    candidate_locations: list[str] = Field(default_factory=list)


class Risk(_Strict):
    id: str
    title: str
    category: str
    severity: Severity
    likelihood: Level
    description: Statement
    linked_ids: list[str] = Field(default_factory=list)
    mitigants: list[Statement] = Field(default_factory=list)
    origin: Literal["analysis", "deterministic"]
    rule: Optional[str] = None      # playbook metric rule that raised it (deterministic risks)


class Objection(_Strict):
    id: str
    target_id: str
    severity: Severity
    objection: Statement
    requested_action: str
    origin: Literal["red_team_model", "deterministic"]


class ObjectionResponse(_Strict):
    objection_id: str
    stance: Literal["accept", "rebut", "open"]
    response: Statement


class ValidationReport(_Strict):
    refs_checked: int = 0
    refs_rejected: int = 0
    statements_downgraded: int = 0
    statements_rejected: int = 0
    items_dropped: int = 0
    reasons: dict[str, int] = Field(default_factory=dict)

    def note(self, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1


class Memo(_Strict):
    company: str
    playbook: str
    recommendation: Recommendation
    model_recommendation: Recommendation
    recommendation_capped_by: list[str] = Field(default_factory=list)   # plain-language reasons
    conviction: Level
    model_conviction: Optional[Level] = None
    rationale: Optional[Statement] = None
    thesis: list[Statement] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    responses: list[ObjectionResponse] = Field(default_factory=list)


class StageInput(AgentInput):
    """Input of every specialist. `run_id` links the stage to a diligence run (the
    platform then supplies the validated prior stages); standalone use omits it."""
    playbook_id: str = Field(default="consumer", pattern=r"^[a-z][a-z0-9_]{1,40}$")
    run_id: Optional[str] = Field(default=None, pattern=r"^[0-9a-f\-]{36}$")


class StageOutput(AgentOutput):
    stage: str
    title: str
    summary: Optional[Statement] = None
    findings: list[Finding] = Field(default_factory=list)
    contradictions: list[Contradiction] = Field(default_factory=list)
    gaps: list[Gap] = Field(default_factory=list)
    profile: list[ProfileField] = Field(default_factory=list)
    figures: list[Figure] = Field(default_factory=list)
    metrics: list[Metric] = Field(default_factory=list)
    market_sizes: list[MarketSize] = Field(default_factory=list)
    competitors: list[Competitor] = Field(default_factory=list)
    people: list[Person] = Field(default_factory=list)
    risks: list[Risk] = Field(default_factory=list)
    objections: list[Objection] = Field(default_factory=list)
    memo: Optional[Memo] = None
    memo_markdown: Optional[str] = None
    sources: dict[str, Source] = Field(default_factory=dict)   # by segment id
    validation: ValidationReport = Field(default_factory=ValidationReport)
    model: Optional[str] = None                                # provider/model that drafted the stage
