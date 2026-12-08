"""Specialist reports for a diligence run: built from the run's checkpointed stage outputs and frozen consumer
snapshot, with the analyst's review-point resolutions applied. Resolving a point needs a reason; nothing is deleted."""
from __future__ import annotations

from agent_runtime.common import utcnow
from db.models import DiligenceConsumerSnapshot, DiligenceRun, SpecialistReviewAction
from diligence import store
from diligence.schemas import StageOutput
from specialists.build import ORDER, build_reports
from specialists.schemas import SpecialistReport


class SpecialistError(Exception):
    def __init__(self, status: int, code: str, title: str):
        super().__init__(code)
        self.status, self.code, self.title = status, code, title


def _state(db, run: DiligenceRun) -> dict[tuple[str, str], SpecialistReviewAction]:
    out = {}
    for a in db.query(SpecialistReviewAction).filter_by(run_id=run.id).order_by(SpecialistReviewAction.id):
        out[(a.specialist, a.point_key)] = a
    return out


def reports(db, run: DiligenceRun) -> dict[str, SpecialistReport]:
    outputs = {r.stage: StageOutput.model_validate(r.output) for r in store.stage_rows(db, run)}
    snap = db.query(DiligenceConsumerSnapshot).filter_by(run_id=run.id).first()
    built = build_reports(run.public_id, outputs, snap.snapshot if snap else None)
    state = _state(db, run)
    for key, rep in built.items():
        for p in rep.review_points:
            a = state.get((key, p.key)) or (state.get((p.inherited_from, p.key)) if p.inherited_from else None)
            if a is not None and a.action != "reopened":
                p.state, p.state_reason = a.action, a.reason
    # the synthesis reflects the upstream resolutions
    inv = built["investment"]
    for inp in inv.inputs:
        up = built[inp.specialist]
        open_pts = [p for p in up.review_points if p.state == "open"]
        inp.open_review_points = len(open_pts)
        inp.critical_review_points = sum(1 for p in open_pts if p.severity == "critical")
    return built


def act(db, run: DiligenceRun, user, specialist: str, point_key: str, action: str, reason: str) -> SpecialistReport:
    if specialist not in ORDER:
        raise SpecialistError(404, "NOT_FOUND", "Unknown specialist")
    if action not in ("resolved", "accepted", "reopened"):
        raise SpecialistError(422, "INVALID_ACTION", "Invalid review action")
    if len((reason or "").strip()) < 5:
        raise SpecialistError(422, "REASON_REQUIRED", "A reason is required")
    rep = reports(db, run)[specialist]
    point = next((p for p in rep.review_points if p.key == point_key), None)
    if point is None:
        raise SpecialistError(404, "NOT_FOUND", "Unknown review point")
    if point.inherited_from:
        raise SpecialistError(409, "INHERITED_POINT", f"Resolve this point in the {point.inherited_from} report")
    if (action == "reopened") == (point.state == "open"):
        raise SpecialistError(409, "NO_CHANGE", "The point is already " + point.state)
    db.add(SpecialistReviewAction(workspace_id=run.workspace_id, decision_id=run.decision_id, run_id=run.id,
                                  specialist=specialist, point_key=point_key, action=action, reason=reason.strip(),
                                  actor_id=user.id, created_at=utcnow()))
    db.flush()
    return reports(db, run)[specialist]


def summary(rep: SpecialistReport) -> dict:
    open_pts = [p for p in rep.review_points if p.state == "open"]
    return {"specialist": rep.specialist, "title": rep.title, "status": rep.status,
            "overall_confidence": rep.overall_confidence, "confidence": rep.confidence, "items": len(rep.items),
            "review_points": len(rep.review_points), "open_review_points": len(open_pts),
            "critical_open": sum(1 for p in open_pts if p.severity == "critical"), "summary": rep.summary}
