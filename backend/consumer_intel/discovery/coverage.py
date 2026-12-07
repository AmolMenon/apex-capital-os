"""What happened to each planned source: one vocabulary for the database, the API, reports and the UI.

Job statuses (ci_collection_jobs.status) and the coverage outcome each one reports:

  status          coverage            meaning
  succeeded       collected           the Actor run succeeded and its dataset was read (records may be 0)
  partial         collected           some records were read before the run failed or was stopped
  blocked_policy  blocked_by_policy   refused by the collection policy before anything was started (outside the
                                      policy, no approval, pricing not reviewed or changed, pilot cap, spend ceiling)
  blocked_budget  blocked_by_policy   refused by a spend cap before the run started (a policy limit, not a fault)
  not_found       not_found           the source does not exist or was not discovered (no profile, no listing, no posts)
  inaccessible    inaccessible        the source exists but is not publicly accessible (e.g. Instagram ad comments)
  unsupported     not_supported       Apex has no collector for it (no Actor configured or the Actor is disabled)
  failed          collection_failed   a technical failure: start, run, authentication or dataset retrieval failed
  skipped         not_run             not attempted: the collection's job limit was reached
  cancelled       not_run             not attempted or stopped: the analyst cancelled the collection
  planned/running pending             not finished yet
  unavailable     unclassified        legacy rows written before 2026-12-07, when these outcomes shared one status

A source blocked by policy is never reported as a technical failure, and a technical failure is never reported as
a policy decision.
"""
from __future__ import annotations

from collections import Counter
from typing import Iterable

COVERAGE_OF_STATUS = {
    "succeeded": "collected", "partial": "collected",
    "blocked_policy": "blocked_by_policy", "blocked_budget": "blocked_by_policy",
    "not_found": "not_found", "inaccessible": "inaccessible", "unsupported": "not_supported",
    "failed": "collection_failed",
    "skipped": "not_run", "cancelled": "not_run",
    "planned": "pending", "running": "pending",
    "unavailable": "unclassified",
}
JOB_STATUSES = tuple(COVERAGE_OF_STATUS)
COVERAGE_OUTCOMES = ("collected", "blocked_by_policy", "not_found", "inaccessible", "not_supported",
                     "collection_failed", "not_run", "pending", "unclassified")
COVERAGE_LABELS = {
    "collected": "Collected",
    "blocked_by_policy": "Blocked by the collection policy or a spend limit (a deliberate decision, not a failure)",
    "not_found": "Not found (the source does not exist or was not discovered)",
    "inaccessible": "Inaccessible (exists but is not publicly accessible)",
    "not_supported": "Not supported (Apex has no collector for this source)",
    "collection_failed": "Collection failed (technical failure)",
    "not_run": "Not run (job limit or cancelled)",
    "pending": "Pending",
    "unclassified": "Unclassified (recorded before outcomes were distinguished)",
}


def coverage(status: str) -> str:
    return COVERAGE_OF_STATUS.get(status, "unclassified")


def counts(statuses: Iterable[str]) -> dict[str, int]:
    c = Counter(coverage(s) for s in statuses)
    return {k: c.get(k, 0) for k in COVERAGE_OUTCOMES}
