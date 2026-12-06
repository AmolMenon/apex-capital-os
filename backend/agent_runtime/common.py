"""Shared helpers: UTC clock (naive, matching the schema) and the append-only event log."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from db.models import AgentJobEvent

TERMINAL = ("succeeded", "failed", "cancelled")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def record_event(db, job, event_type: str, actor: str, now: datetime, **detail) -> None:
    """Append a job event. Detail is metadata only (codes, counts, ids), never content."""
    db.add(AgentJobEvent(job_id=job.id, workspace_id=job.workspace_id, event_type=event_type, actor=actor,
                         detail_json=json.dumps(detail, sort_keys=True, default=str) if detail else None,
                         created_at=now))
