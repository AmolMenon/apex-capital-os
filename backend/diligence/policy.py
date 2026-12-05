"""Interim access policy for diligence runs (Phase 4B), until Phase 1 Stage 1.6
replaces global roles with tenant-scoped RBAC.

Workspace membership is still required first (non-members get 404). Then:

  action   Admin Partner Principal Associate Analyst  Viewer  Founder
  read       y      y        y         y        y        y       n
  start      y      y        y         y        y        n       n
  resume     y      y        y         y        y        n       n
  cancel     y      y        y         y        y        n       n

A Founder-role account must never see an IC memo or analysis about a company
(it may be that company's founder). Viewers are read-only.
"""
from __future__ import annotations

WRITE = frozenset({"Admin", "Partner", "Principal", "Associate", "Analyst"})
READ = WRITE | {"Viewer"}
ACTIONS = {"read": READ, "start": WRITE, "resume": WRITE, "cancel": WRITE}


def allowed(user, action: str) -> bool:
    return getattr(user, "role", None) in ACTIONS[action]


def is_diligence_agent(name: str) -> bool:
    return (name or "").startswith("diligence_")
