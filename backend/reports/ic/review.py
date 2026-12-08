"""IC report review and decision workflow (append-only trail in ic_report_reviews).

States, derived from the trail of one report version:
  draft -> submitted -> (changes_requested -> submitted)* -> approved | rejected; approved -> decided.
Rules:
  - only a finished report (complete or incomplete) can be submitted, and only the deal's latest version;
  - while the latest version is submitted or approved, no new version is generated (reports/ic/service.create);
  - approve / reject / record a decision: Partner or Admin only, and not the person who submitted it (four eyes);
  - request changes: any write role other than the submitter;
  - a decision needs a rationale; "invest_with_conditions" needs conditions; a decision that differs from the
    rules-based recommendation is flagged as an override and needs a fuller rationale (>= 50 characters);
  - comments are allowed at any time. Nothing is edited or deleted; every step is also recorded in deal_activity.
"""
from __future__ import annotations

import uuid
from typing import Optional

from agent_runtime.common import utcnow
from db import models as m
from deals.service import IC_DECISION_STAGE, DealError, follow_workflow, record

APPROVERS = frozenset({"Admin", "Partner"})
TRANSITIONS = {"submitted": {"draft", "changes_requested"}, "changes_requested": {"submitted"},
               "approved": {"submitted"}, "rejected": {"submitted"}, "decision_recorded": {"approved"}}
STATE_AFTER = {"submitted": "submitted", "changes_requested": "changes_requested", "approved": "approved",
               "rejected": "rejected", "decision_recorded": "decided"}
MIN_OVERRIDE_RATIONALE = 50


def trail(db, report: m.ICReport) -> list[m.ICReportReview]:
    return db.query(m.ICReportReview).filter_by(report_id=report.id).order_by(m.ICReportReview.id).all()


def state(rows: list[m.ICReportReview]) -> str:
    s = "draft"
    for r in rows:
        s = STATE_AFTER.get(r.action, s)
    return s


def _submitter(rows) -> Optional[int]:
    subs = [r for r in rows if r.action == "submitted"]
    return subs[-1].actor_id if subs else None


def view(db, report: m.ICReport) -> dict:
    rows = trail(db, report)
    dec = next((r for r in reversed(rows) if r.action == "decision_recorded"), None)
    return {"report_id": report.public_id, "version": report.version_no, "state": state(rows),
            "report_status": report.status,       # generating | complete | incomplete | failed
            "recommendation": report.recommendation,
            "decision": None if dec is None else {
                "decision": dec.decision, "rationale": dec.rationale, "conditions": dec.conditions,
                "overrides_recommendation": dec.overrides_recommendation, "by": dec.actor_id,
                "role": dec.actor_role, "at": dec.created_at.isoformat() + "Z"},
            "trail": [{"id": r.public_id, "action": r.action, "decision": r.decision, "rationale": r.rationale,
                       "conditions": r.conditions, "overrides_recommendation": r.overrides_recommendation,
                       "actor_id": r.actor_id, "actor_role": r.actor_role, "at": r.created_at.isoformat() + "Z"}
                      for r in rows]}


def act(db, report: m.ICReport, user: m.User, action: str, *, rationale: Optional[str] = None,
        decision: Optional[str] = None, conditions: Optional[list[str]] = None) -> m.ICReportReview:
    if action not in m.IC_REVIEW_ACTIONS:
        raise DealError(422, "INVALID_ACTION", "Unknown review action", ", ".join(m.IC_REVIEW_ACTIONS))
    rows = trail(db, report)
    cur = state(rows)
    rationale = (rationale or "").strip() or None
    conditions = [c.strip() for c in (conditions or []) if c and c.strip()] or None
    if action != "comment" and cur not in TRANSITIONS[action]:
        raise DealError(409, "INVALID_TRANSITION", f"Cannot {action.replace('_', ' ')} a report that is {cur}")
    if action == "comment" and not rationale:
        raise DealError(422, "TEXT_REQUIRED", "A comment needs text")
    if action == "submitted" and report.status not in ("complete", "incomplete"):
        raise DealError(409, "REPORT_NOT_READY", "Only a finished report can be submitted", f"status is {report.status}")
    if action == "submitted":
        newer = db.query(m.ICReport.version_no).filter(m.ICReport.decision_id == report.decision_id,
                                                       m.ICReport.version_no > report.version_no) \
            .order_by(m.ICReport.version_no.desc()).first()
        if newer:   # the IC reviews the current report; a superseded version submitted would be one no screen shows
            raise DealError(409, "SUPERSEDED", f"Report v{report.version_no} has been superseded by v{newer[0]}; "
                            "submit the latest version")
    submitter = _submitter(rows)
    if action in ("approved", "rejected", "decision_recorded"):
        if user.role not in APPROVERS:
            raise DealError(403, "APPROVER_REQUIRED", "Only a Partner or Admin can approve, reject or decide")
    if action in ("approved", "rejected", "changes_requested", "decision_recorded") and submitter == user.id:
        raise DealError(403, "FOUR_EYES", "The person who submitted the report cannot review or decide on it")
    if action in ("rejected", "changes_requested") and not rationale:
        raise DealError(422, "RATIONALE_REQUIRED", "Say why")
    override = False
    if action == "decision_recorded":
        if decision not in m.IC_DECISIONS:
            raise DealError(422, "INVALID_DECISION", "Decision is one of " + ", ".join(m.IC_DECISIONS))
        if not rationale:
            raise DealError(422, "RATIONALE_REQUIRED", "A decision needs a rationale")
        if decision == "invest_with_conditions" and not conditions:
            raise DealError(422, "CONDITIONS_REQUIRED", "Investing subject to conditions needs the conditions")
        override = decision != report.recommendation
        if override and len(rationale) < MIN_OVERRIDE_RATIONALE:
            raise DealError(422, "OVERRIDE_RATIONALE_REQUIRED",
                            f"The decision differs from the rules-based recommendation ({report.recommendation}); "
                            f"explain the override in at least {MIN_OVERRIDE_RATIONALE} characters")
    elif decision is not None:
        raise DealError(422, "DECISION_NOT_ALLOWED", "A decision can only be given when recording the decision")
    row = m.ICReportReview(public_id=str(uuid.uuid4()), workspace_id=report.workspace_id,
                           decision_id=report.decision_id, report_id=report.id, action=action, decision=decision,
                           rationale=rationale, conditions=conditions if action == "decision_recorded" else None,
                           overrides_recommendation=override, actor_id=user.id, actor_role=user.role,
                           created_at=utcnow())
    db.add(row)
    db.flush()
    d = db.get(m.Decision, report.decision_id)
    record(db, d, user.id, f"ic_{action}",
           f"IC report v{report.version_no}: {action.replace('_', ' ')}" + (f" — {decision}" if decision else ""),
           {"report_id": report.public_id, "review_id": row.public_id, "decision": decision,
            "overrides_recommendation": override})
    if action == "submitted":
        follow_workflow(db, d, "ic_review", f"IC report v{report.version_no} submitted for review")
    elif action == "decision_recorded":
        follow_workflow(db, d, IC_DECISION_STAGE[decision], f"IC decision recorded: {decision.replace('_', ' ')}",
                        decided=True)
    return row
