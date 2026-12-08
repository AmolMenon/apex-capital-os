"""Specialist report schema (version 1)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "specialist-report/1"
Confidence = Literal["high", "medium", "low", "none"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(_Strict):
    segment_id: int
    quote: str
    filename: Optional[str] = None
    anchor_label: Optional[str] = None


class Item(_Strict):
    id: str
    kind: Literal["finding", "figure", "metric", "market_size", "competitor", "person", "profile", "contradiction",
                  "gap", "risk", "objection", "consumer_signal", "recommendation", "thesis", "input"]
    text: str
    basis: str
    confidence: Confidence
    confidence_reason: str
    citations: list[Citation] = Field(default_factory=list)
    derived_from: list[str] = Field(default_factory=list)
    stage: Optional[str] = None


class ReviewPoint(_Strict):
    key: str                 # stable across rebuilds of the same run: rule + item id
    rule: str
    severity: Literal["critical", "high", "medium"]
    reason: str
    item_ids: list[str] = Field(default_factory=list)
    inherited_from: Optional[str] = None
    state: Literal["open", "resolved", "accepted"] = "open"
    state_reason: Optional[str] = None


class LogEntry(_Strict):
    step: str
    detail: dict = Field(default_factory=dict)


class SpecialistInput(_Strict):
    specialist: str
    status: str
    overall_confidence: Confidence
    open_review_points: int
    critical_review_points: int


class SpecialistReport(_Strict):
    schema_version: str = SCHEMA_VERSION
    specialist: str
    title: str
    run_id: str
    status: Literal["complete", "partial", "unavailable"]
    stages_used: list[str]
    missing_stages: list[str] = Field(default_factory=list)
    summary: str
    items: list[Item] = Field(default_factory=list)
    review_points: list[ReviewPoint] = Field(default_factory=list)
    confidence: dict[str, int] = Field(default_factory=dict)      # counts by grade
    overall_confidence: Confidence = "none"
    inputs: list[SpecialistInput] = Field(default_factory=list)   # Investment Analyst only
    log: list[LogEntry] = Field(default_factory=list)
