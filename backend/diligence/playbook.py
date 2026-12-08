"""Sector playbooks: configuration, not code. A playbook names the stages, their
retrieval queries and instructions, the figure vocabulary, the risk taxonomy,
which documents count as company presentations, and the information each stage
must establish (deterministic gap detection). New sectors are new JSON files."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

STAGE_ORDER = ("intake", "business_model", "market", "competition", "commercial", "financial", "founders",
               "risks", "red_team", "memo")
_DIR = Path(__file__).parent / "playbooks"
_ID = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    description: str
    critical: bool = False
    satisfied_by: dict
    records_only: bool = False   # figures from company presentations do not satisfy it
    blocks_investment: bool = False  # missing it limits the recommendation to further diligence
    # Terms for an exhaustive scan of the data room before the item is declared missing:
    # "not found in N documents" vs "possible evidence present but not extracted".
    probe_terms: list[str] = Field(default_factory=list)
    # Completeness engine (report platform Phase 1): what "analysed" means beyond having the
    # evidence (e.g. a metric computed from it), what verification is needed, and how old the
    # latest period may be.
    analysis: dict = Field(default_factory=dict)
    needs: Literal["any", "record", "independent"] = "any"
    max_period_age_years: Optional[int] = None
    materiality: Optional[Literal["critical", "high", "medium", "low"]] = None


class MetricRule(BaseModel):
    """Deterministic risk rule on a computed metric or a reported figure (latest period)."""
    model_config = ConfigDict(extra="forbid")
    id: str
    title: str
    category: str
    severity: Literal["low", "medium", "high", "critical"]
    metric: Optional[str] = None      # computed metric name
    figure: Optional[str] = None      # reported figure metric (fraction for percent figures)
    op: Literal["<", ">"]
    threshold: float


class CoverageQuestion(BaseModel):
    """A diligence question for the coverage matrix beyond the stage requirements."""
    model_config = ConfigDict(extra="forbid")
    id: str
    stage: str
    question: str
    required: bool = True
    materiality: Literal["critical", "high", "medium", "low"] = "medium"
    criteria: dict
    analysis: dict = Field(default_factory=dict)
    needs: Literal["any", "record", "independent"] = "any"
    probe_terms: list[str] = Field(default_factory=list)
    blocks_investment: bool = False
    max_period_age_years: Optional[int] = None


class DecisionPolicy(BaseModel):
    """Deterministic limits on how far the drafted recommendation may go. Rules only
    identify deal-breakers, missing evidence and conditions; they never raise a
    recommendation and never decide an investment on their own."""
    model_config = ConfigDict(extra="forbid")
    # More distinct unresolved high-severity issues than this cannot credibly be handled
    # as investment conditions: the recommendation is limited to further diligence.
    max_high_issues_for_conditions: int = 3
    # Figures whose unresolved source conflicts become mandatory conditions.
    core_metrics: list[str] = Field(default_factory=lambda: ["revenue", "active_customers", "new_customers",
                                                             "orders", "gross_profit", "cogs", "cash_balance"])


class StageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    code: str
    title: str
    purpose: Literal["extraction", "reasoning", "synthesis", "grader", "agent"]
    queries: list[str]
    instructions: str
    required: list[Requirement] = Field(default_factory=list)


class PresentationSources(BaseModel):
    model_config = ConfigDict(extra="forbid")
    formats: list[str]
    filename_keywords: list[str]


class Playbook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    version: str
    name: str
    sector: str
    presentation_sources: PresentationSources
    figure_metrics: dict[str, Literal["currency", "count", "percent"]]
    risk_categories: list[str]
    stages: list[StageConfig]
    metric_rules: list[MetricRule] = Field(default_factory=list)
    figure_aliases: dict[str, list[str]] = Field(default_factory=dict)   # row labels per figure metric
    decision_policy: DecisionPolicy = Field(default_factory=DecisionPolicy)
    coverage_questions: list[CoverageQuestion] = Field(default_factory=list)

    def stage(self, stage_id: str) -> StageConfig:
        for s in self.stages:
            if s.id == stage_id:
                return s
        raise KeyError(stage_id)

    def is_presentation(self, filename: str, fmt: Optional[str]) -> bool:
        name = (filename or "").lower()
        return (fmt or "") in self.presentation_sources.formats or any(
            k in name for k in self.presentation_sources.filename_keywords)


def classify_source(playbook: "Playbook", filename: str, provenance: Optional[str]) -> str:
    """data_room | presentation | third_party | public_consumer. Provenance tagged at upload wins over the
    filename heuristic; company narrative counts as presentation (not independent). A third-party document
    (market study, bank or auditor letter) is its own class: it is not a company record, so its figures do
    not outrank the company's records or satisfy "records only" requirements."""
    if provenance == "public_consumer":
        return "public_consumer"
    if provenance in ("presentation", "company_narrative"):
        return "presentation"
    if provenance == "third_party":
        return "third_party"
    if provenance == "record":
        return "data_room"
    fmt = filename.rsplit(".", 1)[-1].lower() if "." in filename else None
    return "presentation" if playbook.is_presentation(filename, fmt) else "data_room"


class PlaybookError(ValueError):
    pass


@lru_cache(maxsize=None)
def load_playbook(playbook_id: str) -> Playbook:
    if not _ID.match(playbook_id or ""):
        raise PlaybookError("invalid playbook id")
    path = _DIR / f"{playbook_id}.json"
    if not path.is_file():
        raise PlaybookError(f"unknown playbook {playbook_id!r}")
    pb = Playbook.model_validate(json.loads(path.read_text()))
    if tuple(s.id for s in pb.stages) != STAGE_ORDER:
        raise PlaybookError("a playbook must define the ten workflow stages in order")
    return pb


def available_playbooks() -> list[str]:
    return sorted(p.stem for p in _DIR.glob("*.json"))
