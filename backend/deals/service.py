"""Deal workspace service: profile, team, people, notes, tasks and the activity timeline.

Every change is recorded in deal_activity (append-only). Profile edits store a field-level diff (old -> new), so the
history of every value an analyst changed is kept. Profile writes use optimistic concurrency (`version_no`).

Values in the profile are deal metadata entered by the deal team (analyst input). Valuation and round terms are
the proposed terms, not verified facts; the financial and returns engines treat them as stated assumptions.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

from sqlalchemy import func

from agent_runtime.common import utcnow
from db import models as m

STAGE_LABEL = {
    "sourced": "Sourced", "screening": "Screening", "first_meeting": "First meeting", "diligence": "Diligence",
    "ic_review": "IC review", "term_sheet": "Term sheet", "closing": "Closing", "invested": "Invested",
    "passed": "Passed", "on_hold": "On hold",
}
# Legacy free-text decision status -> stage, for deals created before profiles existed.
_LEGACY_STATUS = {"framing": "sourced", "evidence": "diligence", "debate": "ic_review", "execution": "closing",
                  "archived": "passed"}
PROFILE_FIELDS = ("company_name", "legal_name", "website", "country", "city", "founded_year", "sector",
                  "sub_sector", "business_model", "description", "stage", "round_name", "instrument", "currency",
                  "round_size", "proposed_cheque", "pre_money_valuation", "target_ownership_pct", "lead_investor",
                  "deal_source", "owner_user_id")
DECIMAL_FIELDS = ("round_size", "proposed_cheque", "pre_money_valuation", "target_ownership_pct")


class DealError(Exception):
    def __init__(self, status: int, code: str, title: str, detail: Optional[str] = None):
        super().__init__(title)
        self.status, self.code, self.title, self.detail = status, code, title, detail


def _uid() -> str:
    return str(uuid.uuid4())


def _num(v):
    if v is None or v == "":
        return None
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise DealError(422, "INVALID_NUMBER", "Not a number", f"{v!r} is not a number")
    if d < 0:
        raise DealError(422, "INVALID_NUMBER", "Must not be negative", str(v))
    return d


def _plain(v):
    if isinstance(v, Decimal):
        return format(v.normalize(), "f") if v == v.to_integral() else str(v)
    if isinstance(v, (date,)):
        return v.isoformat()
    return v


def record(db, decision: m.Decision, actor_id: Optional[int], kind: str, summary: str, detail=None) -> None:
    db.add(m.DealActivity(workspace_id=decision.workspace_id, decision_id=decision.id, actor_id=actor_id, kind=kind,
                          summary=summary, detail=detail, created_at=utcnow()))


def is_member(db, user_id: int, workspace_id: int) -> bool:
    return db.query(m.WorkspaceMembership.id).filter_by(user_id=user_id, workspace_id=workspace_id).first() is not None


# --------------------------------------------------------------------------------------------------- workflow stage
# The pipeline in order. The workflow moves a deal forward along it (acceptance F3); it never moves a deal back, and
# never moves one that is passed or on hold. The IC's recorded decision is the exception: it sets the stage it implies.
PIPELINE = ("sourced", "screening", "first_meeting", "diligence", "ic_review", "term_sheet", "closing", "invested")
IC_DECISION_STAGE = {"invest": "term_sheet", "invest_with_conditions": "term_sheet", "further_diligence": "diligence",
                     "pass": "passed"}


def follow_workflow(db, decision: m.Decision, to: str, reason: str, *, decided: bool = False) -> Optional[str]:
    """Move the deal's stage because of a workflow event; returns the new stage, or None when nothing changed.
    Recorded in the activity timeline as an automatic change, with the event that caused it."""
    p = ensure_profile(db, decision, None)
    cur = p.stage
    if cur == to:
        return None
    if not decided:
        if cur not in PIPELINE or to not in PIPELINE or PIPELINE.index(cur) >= PIPELINE.index(to):
            return None
    p.stage = to
    p.version_no += 1
    p.updated_at = utcnow()
    decision.status = STAGE_LABEL[to]
    record(db, decision, None, "stage_changed",
           f"Stage changed from {STAGE_LABEL.get(cur, cur)} to {STAGE_LABEL[to]} ({reason})",
           {"from": cur, "to": to, "automatic": True, "reason": reason})
    return to


# --------------------------------------------------------------------------------------------------- profile
def profile_of(db, decision: m.Decision) -> Optional[m.DealProfile]:
    return db.query(m.DealProfile).filter_by(decision_id=decision.id).first()


def default_profile_values(db, decision: m.Decision) -> dict:
    subject = db.get(m.DecisionSubject, decision.subject_id) if decision.subject_id else None
    status = (decision.status or "").strip().lower()
    stage = status if status in STAGE_LABEL else _LEGACY_STATUS.get(status, "sourced")
    return {"company_name": (subject.name if subject and subject.name else decision.title) or "Unnamed company",
            "description": (subject.description if subject else None) or decision.description or None,
            "stage": stage}


def ensure_profile(db, decision: m.Decision, actor_id: Optional[int]) -> m.DealProfile:
    p = profile_of(db, decision)
    if p is not None:
        return p
    now = utcnow()
    p = m.DealProfile(workspace_id=decision.workspace_id, decision_id=decision.id, version_no=1, created_by=actor_id,
                      updated_by=actor_id, created_at=now, updated_at=now, **default_profile_values(db, decision))
    db.add(p)
    db.flush()
    record(db, decision, actor_id, "profile_created", "Deal profile created", {"from_legacy_deal": True})
    return p


def profile_view(db, decision: m.Decision) -> dict:
    p = profile_of(db, decision)
    if p is None:
        base = default_profile_values(db, decision)
        view = {f: None for f in PROFILE_FIELDS} | base | {"version_no": 0, "archived_at": None,
                                                            "archived_reason": None, "profile_exists": False}
    else:
        view = {f: _plain(getattr(p, f)) for f in PROFILE_FIELDS} | {
            "version_no": p.version_no, "archived_at": p.archived_at.isoformat() if p.archived_at else None,
            "archived_reason": p.archived_reason, "profile_exists": True,
            "updated_at": p.updated_at.isoformat()}
    view["decision_id"] = decision.id
    view["title"] = decision.title
    view["stage_label"] = STAGE_LABEL.get(view["stage"], view["stage"])
    view["archived"] = bool(view.get("archived_at"))
    owner = db.get(m.User, view["owner_user_id"]) if view.get("owner_user_id") else None
    view["owner"] = {"id": owner.id, "name": owner.name} if owner else None
    return view


def _validate(db, decision: m.Decision, field: str, value):
    if field in DECIMAL_FIELDS:
        value = _num(value)
        if field == "target_ownership_pct" and value is not None and value > 100:
            raise DealError(422, "INVALID_NUMBER", "Ownership must be between 0 and 100 per cent")
        return value
    if field == "founded_year":
        if value in (None, ""):
            return None
        y = int(value)
        if not 1800 <= y <= utcnow().year:
            raise DealError(422, "INVALID_YEAR", "Founded year is out of range")
        return y
    if field == "stage":
        if value not in STAGE_LABEL:
            raise DealError(422, "INVALID_STAGE", "Unknown deal stage", f"one of {', '.join(STAGE_LABEL)}")
        return value
    if field == "business_model":
        if value in (None, ""):
            return None
        if value not in m.DEAL_BUSINESS_MODELS:
            raise DealError(422, "INVALID_BUSINESS_MODEL", "Unknown business model",
                            f"one of {', '.join(m.DEAL_BUSINESS_MODELS)}")
        return value
    if field == "currency":
        if value in (None, ""):
            return None
        v = str(value).strip().upper()
        if len(v) != 3 or not v.isalpha():
            raise DealError(422, "INVALID_CURRENCY", "Currency must be an ISO 4217 code, e.g. INR or USD")
        return v
    if field == "owner_user_id":
        if value is None:
            return None
        if not is_member(db, int(value), decision.workspace_id):
            raise DealError(422, "NOT_A_MEMBER", "The deal owner must be a member of the deal's workspace")
        return int(value)
    if field == "company_name":
        v = (value or "").strip()
        if not v:
            raise DealError(422, "COMPANY_NAME_REQUIRED", "Company name is required")
        return v[:200]
    if isinstance(value, str):
        value = value.strip() or None
    return value


def update_profile(db, decision: m.Decision, actor_id: Optional[int], changes: dict,
                   expected_version: Optional[int]) -> m.DealProfile:
    p = ensure_profile(db, decision, actor_id)
    if expected_version is not None and expected_version not in (0, p.version_no):
        raise DealError(409, "VERSION_CONFLICT", "The profile was changed by someone else",
                        f"expected version {expected_version}, current {p.version_no}; reload and re-apply")
    diff = {}
    for field, raw in changes.items():
        if field not in PROFILE_FIELDS:
            raise DealError(422, "UNKNOWN_FIELD", f"Unknown profile field {field}")
        new = _validate(db, decision, field, raw)
        old = getattr(p, field)
        if (Decimal(str(old)) if field in DECIMAL_FIELDS and old is not None else old) != new:
            diff[field] = [_plain(old), _plain(new)]
            setattr(p, field, new)
    if not diff:
        return p
    p.version_no += 1
    p.updated_by, p.updated_at = actor_id, utcnow()
    if "stage" in diff:
        decision.status = STAGE_LABEL[p.stage]
        record(db, decision, actor_id, "stage_changed",
               f"Stage changed from {STAGE_LABEL.get(diff['stage'][0], diff['stage'][0])} to {STAGE_LABEL[p.stage]}",
               {"from": diff["stage"][0], "to": diff["stage"][1]})
    if "company_name" in diff and decision.subject_id:
        subject = db.get(m.DecisionSubject, decision.subject_id)
        if subject is not None:
            subject.name = p.company_name
    record(db, decision, actor_id, "profile_updated",
           "Updated " + ", ".join(f.replace("_", " ") for f in diff), {"changes": diff, "version_no": p.version_no})
    return p


def set_archived(db, decision: m.Decision, actor_id: Optional[int], archived: bool, reason: Optional[str]) -> m.DealProfile:
    p = ensure_profile(db, decision, actor_id)
    if archived:
        if p.archived_at is not None:
            raise DealError(409, "ALREADY_ARCHIVED", "The deal is already archived")
        if not (reason or "").strip():
            raise DealError(422, "REASON_REQUIRED", "Give a reason for archiving the deal")
        p.archived_at, p.archived_reason = utcnow(), reason.strip()
        record(db, decision, actor_id, "archived", f"Deal archived: {reason.strip()}", {"reason": reason.strip()})
    else:
        if p.archived_at is None:
            raise DealError(409, "NOT_ARCHIVED", "The deal is not archived")
        record(db, decision, actor_id, "unarchived", "Deal restored from the archive",
               {"previous_reason": p.archived_reason, "archived_at": p.archived_at.isoformat()})
        p.archived_at, p.archived_reason = None, None
    p.version_no += 1
    p.updated_by, p.updated_at = actor_id, utcnow()
    return p


# ---------------------------------------------------------------------------------------------------- deals
def default_workspace(db, user, workspace_id: Optional[int]) -> int:
    ids = [w for (w,) in db.query(m.WorkspaceMembership.workspace_id).filter_by(user_id=user.id).all()]
    if workspace_id is not None:
        if workspace_id not in ids:
            raise DealError(404, "NOT_FOUND", "Workspace not found")
        return workspace_id
    if len(ids) == 1:
        return ids[0]
    if not ids:
        ws = m.Workspace(name=f"{user.name or 'My'} workspace")
        db.add(ws)
        db.flush()
        db.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=user.id, role="Admin"))
        db.flush()
        return ws.id
    raise DealError(422, "WORKSPACE_REQUIRED", "You belong to several workspaces; give workspace_id")


def create_deal(db, user, values: dict, workspace_id: Optional[int]) -> m.Decision:
    ws = default_workspace(db, user, workspace_id)
    name = (values.get("company_name") or "").strip()
    if not name:
        raise DealError(422, "COMPANY_NAME_REQUIRED", "Company name is required")
    now = utcnow()
    subject = m.DecisionSubject(name=name, description=values.get("description") or "", created_at=now, updated_at=now)
    db.add(subject)
    db.flush()
    stage = values.get("stage") or "sourced"
    decision = m.Decision(workspace_id=ws, subject_id=subject.id, domain_pack_id="venture_capital",
                          title=(values.get("title") or "").strip() or f"Investment in {name}",
                          description=values.get("description") or "",
                          status=STAGE_LABEL.get(stage, "Sourced"), created_at=now, updated_at=now)
    db.add(decision)
    db.flush()
    p = m.DealProfile(workspace_id=ws, decision_id=decision.id, company_name=name, stage="sourced", version_no=1,
                      created_by=user.id, updated_by=user.id, created_at=now, updated_at=now)
    db.add(p)
    db.flush()
    record(db, decision, user.id, "deal_created", f"Deal created for {name}", {"workspace_id": ws})
    initial = {k: v for k, v in values.items() if k in PROFILE_FIELDS and k != "company_name" and v not in (None, "")}
    if initial:
        update_profile(db, decision, user.id, initial, None)
    add_team_member(db, decision, user.id, user.id, "lead")
    return decision


def list_deals(db, user, *, stage=None, sector=None, business_model=None, q=None, archived=False,
               owner_id=None) -> list[dict]:
    ws_ids = [w for (w,) in db.query(m.WorkspaceMembership.workspace_id).filter_by(user_id=user.id).all()]
    if not ws_ids:
        return []
    rows = (db.query(m.Decision, m.DealProfile)
            .outerjoin(m.DealProfile, m.DealProfile.decision_id == m.Decision.id)
            .filter(m.Decision.workspace_id.in_(ws_ids)).order_by(m.Decision.updated_at.desc(), m.Decision.id.desc())
            .all())
    ids = [d.id for d, _ in rows]
    open_tasks = dict(db.query(m.DealTask.decision_id, func.count(m.DealTask.id))
                      .filter(m.DealTask.decision_id.in_(ids), m.DealTask.status.notin_(("done", "cancelled")))
                      .group_by(m.DealTask.decision_id).all()) if ids else {}
    docs = dict(db.query(m.DocDocument.decision_id, func.count(m.DocDocument.id))
                .filter(m.DocDocument.decision_id.in_(ids)).group_by(m.DocDocument.decision_id).all()) if ids else {}
    out = []
    for d, p in rows:
        v = profile_view(db, d)
        if bool(v["archived"]) != bool(archived):
            continue
        if stage and v["stage"] != stage:
            continue
        if sector and (v.get("sector") or "").lower() != sector.lower():
            continue
        if business_model and v.get("business_model") != business_model:
            continue
        if owner_id and v.get("owner_user_id") != owner_id:
            continue
        if q:
            hay = " ".join(str(v.get(k) or "") for k in ("company_name", "title", "sector", "sub_sector",
                                                          "description", "city", "country")).lower()
            if q.lower() not in hay:
                continue
        v["open_tasks"] = int(open_tasks.get(d.id, 0))
        v["documents"] = int(docs.get(d.id, 0))
        v["created_at"] = d.created_at.isoformat() if d.created_at else None
        v["updated_at"] = (p.updated_at if p else d.updated_at or d.created_at).isoformat() \
            if (p or d.updated_at or d.created_at) else None
        out.append(v)
    return out


# ----------------------------------------------------------------------------------------------------- team
def add_team_member(db, decision: m.Decision, actor_id: Optional[int], user_id: int, role: str) -> m.DealTeamMember:
    if role not in m.DEAL_TEAM_ROLES:
        raise DealError(422, "INVALID_ROLE", "Unknown deal-team role", f"one of {', '.join(m.DEAL_TEAM_ROLES)}")
    if not is_member(db, user_id, decision.workspace_id):
        raise DealError(422, "NOT_A_MEMBER", "Only members of the deal's workspace can join the deal team")
    existing = db.query(m.DealTeamMember).filter_by(decision_id=decision.id, user_id=user_id, removed_at=None).first()
    user = db.get(m.User, user_id)
    if existing is not None:
        if existing.role == role:
            return existing
        record(db, decision, actor_id, "team_role_changed", f"{user.name} is now {role} (was {existing.role})",
               {"user_id": user_id, "from": existing.role, "to": role})
        existing.role = role
        return existing
    t = m.DealTeamMember(workspace_id=decision.workspace_id, decision_id=decision.id, user_id=user_id, role=role,
                         added_by=actor_id, added_at=utcnow())
    db.add(t)
    db.flush()
    record(db, decision, actor_id, "team_member_added", f"{user.name} added to the deal team as {role}",
           {"user_id": user_id, "role": role})
    return t


def remove_team_member(db, decision: m.Decision, actor_id: Optional[int], member_id: int) -> None:
    t = db.query(m.DealTeamMember).filter_by(id=member_id, decision_id=decision.id, removed_at=None).first()
    if t is None:
        raise DealError(404, "NOT_FOUND", "Team member not found")
    t.removed_at = utcnow()
    user = db.get(m.User, t.user_id)
    record(db, decision, actor_id, "team_member_removed", f"{user.name} removed from the deal team",
           {"user_id": t.user_id, "role": t.role})


def team_view(db, decision: m.Decision) -> list[dict]:
    rows = (db.query(m.DealTeamMember, m.User).join(m.User, m.User.id == m.DealTeamMember.user_id)
            .filter(m.DealTeamMember.decision_id == decision.id, m.DealTeamMember.removed_at.is_(None))
            .order_by(m.DealTeamMember.id).all())
    return [{"id": t.id, "user_id": u.id, "name": u.name, "email": u.email, "role": t.role,
             "added_at": t.added_at.isoformat()} for t, u in rows]


def workspace_members(db, workspace_id: int) -> list[dict]:
    rows = (db.query(m.User).join(m.WorkspaceMembership, m.WorkspaceMembership.user_id == m.User.id)
            .filter(m.WorkspaceMembership.workspace_id == workspace_id, m.User.is_active.is_(True))
            .order_by(m.User.name).all())
    return [{"id": u.id, "name": u.name, "email": u.email, "role": u.role} for u in rows]


# --------------------------------------------------------------------------------------------------- people
PERSON_FIELDS = ("name", "title", "is_founder", "background", "profile_url", "equity_pct", "basis", "notes")


def person_view(p: m.DealPerson) -> dict:
    return {"id": p.public_id, "name": p.name, "title": p.title, "is_founder": p.is_founder,
            "background": p.background, "profile_url": p.profile_url, "equity_pct": _plain(p.equity_pct),
            "basis": p.basis, "notes": p.notes, "active": p.active, "updated_at": p.updated_at.isoformat()}


def _person_values(values: dict) -> dict:
    out = {}
    for k, v in values.items():
        if k not in PERSON_FIELDS:
            raise DealError(422, "UNKNOWN_FIELD", f"Unknown field {k}")
        if k == "equity_pct":
            v = _num(v)
            if v is not None and v > 100:
                raise DealError(422, "INVALID_NUMBER", "Equity must be between 0 and 100 per cent")
        elif k == "basis":
            if v not in m.DEAL_PERSON_BASIS:
                raise DealError(422, "INVALID_BASIS", "basis must be analyst_input, management_claim or verified")
        elif k == "name":
            v = (v or "").strip()
            if not v:
                raise DealError(422, "NAME_REQUIRED", "Name is required")
        elif isinstance(v, str):
            v = v.strip() or None
        out[k] = v
    return out


def add_person(db, decision: m.Decision, actor_id: Optional[int], values: dict) -> m.DealPerson:
    v = {"is_founder": False, "basis": "analyst_input"} | _person_values(values)
    if "name" not in v:
        raise DealError(422, "NAME_REQUIRED", "Name is required")
    now = utcnow()
    p = m.DealPerson(public_id=_uid(), workspace_id=decision.workspace_id, decision_id=decision.id, active=True,
                     created_by=actor_id, created_at=now, updated_at=now, **v)
    db.add(p)
    db.flush()
    record(db, decision, actor_id, "person_added",
           f"{'Founder' if p.is_founder else 'Team member'} {p.name} added", {"person": p.public_id})
    return p


def update_person(db, decision: m.Decision, actor_id: Optional[int], p: m.DealPerson, values: dict) -> m.DealPerson:
    diff = {}
    for k, v in _person_values(values).items():
        if getattr(p, k) != v:
            diff[k] = [_plain(getattr(p, k)), _plain(v)]
            setattr(p, k, v)
    if "active" in values:
        raise DealError(422, "UNKNOWN_FIELD", "Use deactivate to remove a person")
    if diff:
        p.updated_at = utcnow()
        record(db, decision, actor_id, "person_updated", f"{p.name} updated: {', '.join(diff)}",
               {"person": p.public_id, "changes": diff})
    return p


def deactivate_person(db, decision: m.Decision, actor_id: Optional[int], p: m.DealPerson) -> None:
    if not p.active:
        return
    p.active, p.updated_at = False, utcnow()
    record(db, decision, actor_id, "person_removed", f"{p.name} removed from the team list", {"person": p.public_id})


# ---------------------------------------------------------------------------------------------------- notes
def note_view(n: m.DealNote, author: Optional[m.User], superseded: bool) -> dict:
    return {"id": n.public_id, "kind": n.kind, "title": n.title, "body": n.body, "created_at": n.created_at.isoformat(),
            "author": {"id": author.id, "name": author.name} if author else None, "superseded": superseded}


def add_note(db, decision: m.Decision, actor_id: Optional[int], kind: str, title: Optional[str], body: str,
             supersedes: Optional[str]) -> m.DealNote:
    if kind not in m.DEAL_NOTE_KINDS:
        raise DealError(422, "INVALID_KIND", "Unknown note kind", f"one of {', '.join(m.DEAL_NOTE_KINDS)}")
    if not (body or "").strip():
        raise DealError(422, "BODY_REQUIRED", "A note needs a body")
    prev = None
    if supersedes:
        prev = db.query(m.DealNote).filter_by(public_id=supersedes, decision_id=decision.id).first()
        if prev is None:
            raise DealError(404, "NOT_FOUND", "The note being edited was not found")
    n = m.DealNote(public_id=_uid(), workspace_id=decision.workspace_id, decision_id=decision.id, kind=kind,
                   title=(title or "").strip() or None, body=body.strip(), supersedes_id=prev.id if prev else None,
                   author_id=actor_id, created_at=utcnow())
    db.add(n)
    db.flush()
    record(db, decision, actor_id, "note_edited" if prev else "note_added",
           f"{'Edited' if prev else 'Added'} {kind.replace('_', ' ')}{': ' + n.title if n.title else ''}",
           {"note": n.public_id, "supersedes": supersedes})
    return n


def notes_view(db, decision: m.Decision, include_superseded: bool = False) -> list[dict]:
    notes = db.query(m.DealNote).filter_by(decision_id=decision.id).order_by(m.DealNote.created_at.desc(),
                                                                              m.DealNote.id.desc()).all()
    superseded = {n.supersedes_id for n in notes if n.supersedes_id}
    users = {u.id: u for u in db.query(m.User).filter(m.User.id.in_({n.author_id for n in notes if n.author_id}))}
    return [note_view(n, users.get(n.author_id), n.id in superseded) for n in notes
            if include_superseded or n.id not in superseded]


# ---------------------------------------------------------------------------------------------------- tasks
TASK_FIELDS = ("title", "description", "status", "priority", "workstream", "assignee_id", "due_date", "resolution",
               "kind", "source_ref")


def task_view(db, t: m.DealTask, users: Optional[dict] = None) -> dict:
    u = (users or {}).get(t.assignee_id) if users is not None else (db.get(m.User, t.assignee_id) if t.assignee_id else None)
    return {"id": t.public_id, "decision_id": t.decision_id, "kind": t.kind, "title": t.title,
            "description": t.description, "status": t.status, "priority": t.priority, "workstream": t.workstream,
            "assignee": {"id": u.id, "name": u.name} if u else None, "due_date": _plain(t.due_date),
            "source_ref": t.source_ref, "resolution": t.resolution, "created_at": t.created_at.isoformat(),
            "updated_at": t.updated_at.isoformat(), "closed_at": t.closed_at.isoformat() if t.closed_at else None,
            "overdue": bool(t.due_date and t.status not in ("done", "cancelled") and t.due_date < utcnow().date())}


def _task_values(db, decision: m.Decision, values: dict) -> dict:
    out = {}
    for k, v in values.items():
        if k not in TASK_FIELDS:
            raise DealError(422, "UNKNOWN_FIELD", f"Unknown field {k}")
        if k == "kind" and v not in m.DEAL_TASK_KINDS:
            raise DealError(422, "INVALID_KIND", "kind must be task or information_request")
        if k == "status" and v not in m.DEAL_TASK_STATUS:
            raise DealError(422, "INVALID_STATUS", "Unknown status", f"one of {', '.join(m.DEAL_TASK_STATUS)}")
        if k == "priority" and v not in m.DEAL_TASK_PRIORITY:
            raise DealError(422, "INVALID_PRIORITY", "priority must be critical, high, medium or low")
        if k == "assignee_id" and v is not None and not is_member(db, int(v), decision.workspace_id):
            raise DealError(422, "NOT_A_MEMBER", "Tasks can only be assigned to members of the deal's workspace")
        if k == "due_date" and v not in (None, ""):
            try:
                v = date.fromisoformat(str(v))
            except ValueError:
                raise DealError(422, "INVALID_DATE", "due_date must be YYYY-MM-DD")
        if k == "title":
            v = (v or "").strip()
            if not v:
                raise DealError(422, "TITLE_REQUIRED", "A task needs a title")
        elif isinstance(v, str):
            v = v.strip() or None
        out[k] = v
    return out


def add_task(db, decision: m.Decision, actor_id: Optional[int], values: dict) -> m.DealTask:
    v = {"kind": "task", "status": "open", "priority": "medium"} | _task_values(db, decision, values)
    if "title" not in v:
        raise DealError(422, "TITLE_REQUIRED", "A task needs a title")
    now = utcnow()
    t = m.DealTask(public_id=_uid(), workspace_id=decision.workspace_id, decision_id=decision.id, created_by=actor_id,
                   created_at=now, updated_at=now, closed_at=now if v["status"] in ("done", "cancelled") else None, **v)
    db.add(t)
    db.flush()
    label = "Information request" if t.kind == "information_request" else "Task"
    record(db, decision, actor_id, "task_created", f"{label} created: {t.title}", {"task": t.public_id})
    return t


def update_task(db, decision: m.Decision, actor_id: Optional[int], t: m.DealTask, values: dict) -> m.DealTask:
    v = _task_values(db, decision, values)
    if v.get("status") in ("done", "cancelled") and not (v.get("resolution") or t.resolution) \
            and t.kind == "information_request":
        raise DealError(422, "RESOLUTION_REQUIRED",
                        "Record what was received (or why the request was cancelled) before closing it")
    diff = {}
    for k, new in v.items():
        if getattr(t, k) != new:
            diff[k] = [_plain(getattr(t, k)), _plain(new)]
            setattr(t, k, new)
    if not diff:
        return t
    now = utcnow()
    t.updated_at = now
    if "status" in diff:
        t.closed_at = now if t.status in ("done", "cancelled") else None
    record(db, decision, actor_id, "task_updated", f"{t.title}: " + ", ".join(
        f"{k} {diff[k][0]} → {diff[k][1]}" if k in ("status", "priority") else k for k in diff),
        {"task": t.public_id, "changes": diff})
    return t


def tasks_view(db, decision_ids: Iterable[int], *, status=None, assignee_id=None, kind=None,
               include_closed: bool = True) -> list[dict]:
    q = db.query(m.DealTask).filter(m.DealTask.decision_id.in_(list(decision_ids)))
    if status:
        q = q.filter(m.DealTask.status == status)
    elif not include_closed:
        q = q.filter(m.DealTask.status.notin_(("done", "cancelled")))
    if assignee_id:
        q = q.filter(m.DealTask.assignee_id == assignee_id)
    if kind:
        q = q.filter(m.DealTask.kind == kind)
    tasks = q.all()
    order = {p: i for i, p in enumerate(m.DEAL_TASK_PRIORITY)}
    tasks.sort(key=lambda t: (t.status in ("done", "cancelled"), order[t.priority], t.due_date or date.max,
                              t.created_at))
    users = {u.id: u for u in db.query(m.User).filter(m.User.id.in_({t.assignee_id for t in tasks if t.assignee_id}))}
    return [task_view(db, t, users) for t in tasks]


# ------------------------------------------------------------------------------------------------- activity
def activity_view(db, decision: m.Decision, limit: int = 200) -> list[dict]:
    """The deal's own audit trail plus the events recorded by the other modules (documents, diligence runs,
    IC reports, the IC decision record), newest first."""
    items: list[dict[str, Any]] = []
    acts = (db.query(m.DealActivity).filter_by(decision_id=decision.id)
            .order_by(m.DealActivity.created_at.desc(), m.DealActivity.id.desc()).limit(limit).all())
    users = {u.id: u.name for u in db.query(m.User).filter(m.User.id.in_({a.actor_id for a in acts if a.actor_id}))}
    for a in acts:
        items.append({"at": a.created_at, "kind": a.kind, "summary": a.summary, "actor": users.get(a.actor_id),
                      "detail": a.detail, "module": "deal"})
    for d, v in (db.query(m.DocDocument, m.DocVersion).join(m.DocVersion, m.DocVersion.document_id == m.DocDocument.id)
                 .filter(m.DocDocument.decision_id == decision.id).all()):
        items.append({"at": v.created_at, "kind": "document_version",
                      "summary": f"{d.filename} v{v.version_no} uploaded ({v.status})", "actor": None,
                      "detail": {"document": d.public_id, "status": v.status, "error_code": v.error_code},
                      "module": "documents"})
    for r in db.query(m.DiligenceRun).filter_by(decision_id=decision.id).all():
        items.append({"at": r.created_at, "kind": "diligence_run",
                      "summary": f"Diligence run {r.status}" + (f": {r.recommendation}" if r.recommendation else ""),
                      "actor": None, "detail": {"run": r.public_id, "status": r.status}, "module": "diligence"})
    for r in db.query(m.ICReport).filter_by(decision_id=decision.id).all():
        items.append({"at": r.created_at, "kind": "ic_report",
                      "summary": f"IC report v{r.version_no} ({r.generator}) {r.status}"
                                 + (f": {r.recommendation}" if r.recommendation else ""),
                      "actor": None, "detail": {"report": r.public_id}, "module": "reports"})
    for h in db.query(m.HumanDecisionRecord).filter_by(decision_id=decision.id).all():
        items.append({"at": h.created_at, "kind": "ic_decision",
                      "summary": f"IC decision recorded: {h.human_final_decision}", "actor": None,
                      "detail": {"rationale": h.human_rationale, "override_reason": h.override_reason},
                      "module": "decision"})
    items = [i for i in items if i["at"] is not None]
    items.sort(key=lambda i: i["at"], reverse=True)
    for i in items:
        i["at"] = i["at"].isoformat()
    return items[:limit]
