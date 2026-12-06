"""Interim access policy for consumer intelligence, aligned with diligence/policy.py,
until Phase 1 Stage 1.6 replaces global roles with workspace-scoped membership roles.

Workspace membership first (non-members get 404), then:

  action      Admin Partner Principal Associate Analyst Viewer Founder
  read          y      y        y         y        y      y      n
  configure     y      y        y         y        y      n      n
  approve       y      y        n         n        n      n      n

A Founder account never sees consumer intelligence (it may concern its own company or
competitors). Approvals (activation, allowlist) also require a second person.
"""
from __future__ import annotations

from agent_runtime.common import utcnow
from core.problems import Problem
from db.models import CIAllowlistEntry, CICompany, CIEvent, CISubscription, WorkspaceMembership
from diligence.policy import READ, WRITE

ROLES = {"read": READ, "configure": WRITE, "approve": frozenset({"Admin", "Partner"})}
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


def member_workspaces(db, user) -> set[int]:
    return {w for (w,) in db.query(WorkspaceMembership.workspace_id).filter_by(user_id=user.id).all()}


def require_role(user, action: str) -> None:
    if getattr(user, "role", None) not in ROLES[action]:
        raise Problem(403, "FORBIDDEN", "Your role does not permit this consumer-intelligence action")


def _deny(db, user, workspace_id, company_id, action):
    audit(db, user, workspace_id, company_id, "access_denied", attempted=action, role=getattr(user, "role", None))
    db.commit()
    raise Problem(403, "FORBIDDEN", "Your role does not permit this consumer-intelligence action")


def require_workspace(db, user, workspace_id: int, action: str) -> None:
    if workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    if getattr(user, "role", None) not in ROLES[action]:
        _deny(db, user, workspace_id, None, action)


def company(db, user, public_id: str, action: str) -> CICompany:
    c = db.query(CICompany).filter_by(public_id=public_id).first()
    if c is None or c.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    if getattr(user, "role", None) not in ROLES[action]:
        _deny(db, user, c.workspace_id, c.id, action)
    return c


def subscription(db, user, public_id: str, action: str) -> tuple[CISubscription, CICompany]:
    s = db.query(CISubscription).filter_by(public_id=public_id).first()
    if s is None or s.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    if getattr(user, "role", None) not in ROLES[action]:
        _deny(db, user, s.workspace_id, s.company_id, action)
    return s, db.get(CICompany, s.company_id)


def allowlist_entry(db, user, public_id: str, action: str) -> CIAllowlistEntry:
    a = db.query(CIAllowlistEntry).filter_by(public_id=public_id).first()
    if a is None or a.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    if getattr(user, "role", None) not in ROLES[action]:
        _deny(db, user, a.workspace_id, None, action)
    return a


def audit(db, user, workspace_id: int, company_id, action: str, **detail) -> None:
    db.add(CIEvent(workspace_id=workspace_id, company_id=company_id, actor=f"user:{user.id}", action=action,
                   detail=detail or None, created_at=utcnow()))


def last_actor(db, workspace_id: int, subscription_public_id: str, action: str):
    rows = (db.query(CIEvent).filter_by(workspace_id=workspace_id, action=action)
            .order_by(CIEvent.id.desc()).limit(200).all())
    for r in rows:
        if (r.detail or {}).get("subscription") == subscription_public_id:
            return r.actor
    return None
