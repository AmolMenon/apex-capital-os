from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from typing import List, Any
from db.database import get_db
from auth.dependencies import get_current_active_user, require_decision_access, require_decision_write, require_deal_write_role
import database.crud as crud
from schemas.decision import DecisionResponse, DecisionCreate, DecisionUpdate
from db.models import Decision, WorkspaceMembership
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional
import json
from datetime import datetime

router = APIRouter()

@router.get("/", response_model=List[DecisionResponse])
def read_decisions(
    db: Session = Depends(get_db),
    skip: int = 0,
    limit: int = 100,
    current_user: Any = Depends(get_current_active_user)
):
    decisions = db.query(Decision).join(
        WorkspaceMembership,
        (WorkspaceMembership.workspace_id == Decision.workspace_id) & (WorkspaceMembership.user_id == current_user.id)
    ).offset(skip).limit(limit).all()
    return decisions

class DecisionCreateRequest(BaseModel):
    """Create a deal. Provide `title` and/or `startup_name` (or an existing `subject_id` + `title`)."""
    model_config = ConfigDict(extra="ignore")

    title: Optional[str] = Field(default=None, max_length=300)
    startup_name: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    status: Optional[str] = "Framing"
    subject_id: Optional[int] = None


@router.post("/", response_model=DecisionResponse)
def create_decision(
    data: DecisionCreateRequest,
    db: Session = Depends(get_db),
    current_user: Any = Depends(require_deal_write_role)
):
    """
    Phase 0: previously took an untyped dict, ignored `title`, and seeded every
    new deal with fabricated diligence (a fake deck, a "$10B TAM vs 83M users"
    contradiction, three canned action items and a readiness score of 42).
    New deals now contain only what the user supplied.
    """
    import db.models as db_models

    title = (data.title or "").strip() or None
    startup_name = (data.startup_name or "").strip() or None
    if not title and not startup_name:
        raise HTTPException(status_code=422, detail="Provide a title or startup_name.")

    membership = db.query(WorkspaceMembership).filter(WorkspaceMembership.user_id == current_user.id).first()
    if not membership:
        # Auto-create workspace for users who signed up before this was automated
        default_workspace = db_models.Workspace(name=f"{current_user.name}'s Workspace")
        db.add(default_workspace)
        db.commit()
        db.refresh(default_workspace)

        membership = WorkspaceMembership(
            workspace_id=default_workspace.id,
            user_id=current_user.id,
            role="Admin"
        )
        db.add(membership)
        db.commit()
        db.refresh(membership)

    if data.subject_id is not None:
        if not title:
            raise HTTPException(status_code=422, detail="title is required when subject_id is given.")
        # A subject may only be reused when a deal in the caller's own workspace already refers to it:
        # subjects carry no workspace of their own, so accepting any id would expose another tenant's company.
        owned = db.query(db_models.Decision.id).filter(
            db_models.Decision.subject_id == data.subject_id,
            db_models.Decision.workspace_id == membership.workspace_id).first()
        if not owned:
            raise HTTPException(status_code=404, detail="Subject not found")
        subject_id = data.subject_id
    else:
        subject = db_models.DecisionSubject(name=startup_name or title, description=data.description or "")
        db.add(subject)
        db.commit()
        db.refresh(subject)
        subject_id = subject.id

    return crud.create_decision(db, {
        "subject_id": subject_id,
        "title": title or f"Investment in {startup_name}",
        "description": data.description or "",
        "status": data.status or "Framing",
        "workspace_id": membership.workspace_id,
        "domain_pack_id": "venture_capital",
    })

@router.get("/{decision_id}", response_model=DecisionResponse)
def read_decision(
    decision_id: int,
    decision: Decision = Depends(require_decision_access)
):
    return decision

@router.patch("/{decision_id}/status", response_model=DecisionResponse)
def update_decision_status(
    decision_id: int,
    status: str = Query(..., min_length=1, max_length=40, pattern=r"^[A-Za-z][A-Za-z0-9 _-]*$"),
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write),
    current_user: Any = Depends(get_current_active_user),
):
    """Legacy workflow label (e.g. Framing, Diligence). It is not an approval: the formal IC decision is recorded
    against a report version in the v2 IC review. M9: the label is validated and every change is audited."""
    import json
    import db.models as db_models

    previous = decision.status
    out = crud.update_decision_status(db, decision_id, status)
    db.add(db_models.DomainEvent(decision_id=decision_id, event_type="DecisionStatusChanged", entity_type="Decision",
                                 entity_id=decision_id, actor=str(current_user.id),
                                 metadata_json=json.dumps({"from": previous, "to": status})))
    db.commit()
    return out

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional

# Roles that may record the deal decision (M9): the same roles that may decide an IC report in the v2 review.
DECISION_RECORDING_ROLES = ("Partner", "Admin")


class HumanDecisionInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    human_final_decision: Literal["INVEST", "PASS", "HOLD"]
    human_rationale: str = Field(min_length=1, max_length=5000)
    override_reason: Optional[str] = Field(None, max_length=5000)
    conditions_json: Optional[str] = Field(None, max_length=20000)
    # approvers_json is no longer accepted from the client: the server records who made the decision.

@router.post("/{decision_id}/human_decision")
def record_human_decision(
    decision_id: int,
    decision_input: HumanDecisionInput,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write),
    current_user: Any = Depends(get_current_active_user),
):
    import db.models as db_models
    import json

    if getattr(current_user, "role", None) not in DECISION_RECORDING_ROLES:
        raise HTTPException(status_code=403, detail="Only a partner or an administrator can record the deal decision.")
    approvers = json.dumps([{"user_id": current_user.id, "name": getattr(current_user, "name", None),
                             "role": current_user.role}])
    run = db.query(db_models.ReasoningRun).filter_by(decision_id=decision_id).order_by(db_models.ReasoningRun.start_time.desc()).first()
    ai_recommendation = ""
    ai_confidence = 0
    rec_id = None
    if run and run.output_json:
        out = json.loads(run.output_json)
        synth = out.get("synthesis", {})
        ai_recommendation = synth.get("recommendation", "")
        ai_confidence = synth.get("model_confidence", 0)
        rec_id = out.get("recommendation_id")
        
    fields = dict(
        recommendation_id=rec_id,
        ai_recommendation=ai_recommendation,
        ai_confidence=ai_confidence,
        human_final_decision=decision_input.human_final_decision,
        human_rationale=decision_input.human_rationale,
        override_reason=decision_input.override_reason,
        approvers_json=approvers,
        conditions_json=decision_input.conditions_json,
    )
    # One record per decision (unique constraint). A second POST previously
    # raised IntegrityError (500). Revisions now update the record and keep
    # the superseded values in the event timeline, without a schema change.
    record = db.query(db_models.HumanDecisionRecord).filter_by(decision_id=decision_id).first()
    if record:
        previous = {
            "human_final_decision": record.human_final_decision,
            "human_rationale": record.human_rationale,
            "override_reason": record.override_reason,
            "conditions_json": record.conditions_json,
            "recorded_at": record.created_at.isoformat() if record.created_at else None,
        }
        for key, value in fields.items():
            setattr(record, key, value)
        record.created_at = datetime.utcnow()
        db.add(db_models.DomainEvent(
            decision_id=decision_id,
            event_type="HumanDecisionRevised",
            entity_type="HumanDecisionRecord",
            entity_id=record.id,
            actor=str(current_user.id),
            metadata_json=json.dumps({"previous": previous}),
        ))
    else:
        record = db_models.HumanDecisionRecord(decision_id=decision_id, **fields)
        db.add(record)
    db.commit()
    return {"status": "success", "record_id": record.id}

@router.get("/{decision_id}/human_decision")
def get_human_decision(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    import db.models as db_models
    record = db.query(db_models.HumanDecisionRecord).filter_by(decision_id=decision_id).order_by(db_models.HumanDecisionRecord.created_at.desc()).first()
    
    if not record:
        raise HTTPException(status_code=404, detail="Human decision not found")
        
    return {
        "id": record.id,
        "decision_id": record.decision_id,
        "ai_recommendation": record.ai_recommendation,
        "ai_confidence": record.ai_confidence,
        "human_final_decision": record.human_final_decision,
        "human_rationale": record.human_rationale,
        "override_reason": record.override_reason,
        "approvers_json": record.approvers_json,
        "conditions_json": record.conditions_json,
        "created_at": record.created_at
    }

@router.get("/{decision_id}/timeline")
def get_decision_timeline(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    import db.models as db_models
    import json
    
    events = db.query(db_models.DomainEvent).filter_by(decision_id=decision_id).order_by(db_models.DomainEvent.created_at.asc()).all()
    
    timeline = []
    for event in events:
        timeline.append({
            "id": event.id,
            "event_type": event.event_type,
            "entity_type": event.entity_type,
            "entity_id": event.entity_id,
            "created_at": event.created_at,
            "actor": event.actor,
            "metadata": json.loads(event.metadata_json) if event.metadata_json else {}
        })
        
    return {"timeline": timeline}

@router.get("/{decision_id}/compare")
def compare_versions(
    decision_id: int,
    v1: int,
    v2: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    # Previously ignored v1/v2 and returned a formula-generated "confidence"
    # (50 - conflicts*5) plus an arbitrary "strengthened" claim. Claims are not
    # yet versioned by deck, so no honest comparison is possible.
    raise HTTPException(status_code=501, detail="Version comparison is not implemented yet (claims are not versioned per deck).")

from datetime import datetime

@router.get("/{decision_id}/executive-summary")
def get_executive_summary(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    from services.graph_service import GraphService, EphemeralLanguageCache
    from datetime import datetime
    
    current_hash = GraphService.compute_canonical_graph_hash(db, decision_id)
    cached_response = EphemeralLanguageCache.get_cache(decision_id, current_hash, "investor_review")
    
    if cached_response and "memo" in cached_response and "executive_summary" in cached_response["memo"]:
        return {
            "summary": cached_response["memo"]["executive_summary"],
            "generated_at": datetime.utcnow()
        }
        
    return {
        "summary": "The Canonical Investment Case has been updated or no review exists yet. Please click 'Refresh Analysis' to generate a new Executive Summary.",
        "generated_at": datetime.utcnow()
    }

@router.get("/{decision_id}/slide-review")
def get_slide_review(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    import db.models as db_models
    
    document = db.query(db_models.Document).filter_by(decision_id=decision_id).order_by(db_models.Document.id.desc()).first()
    if not document:
        return {"slides": []}

    # Group claims by the page of their source chunk (previously the chunk's
    # database primary key was used as the "slide number").
    page_by_chunk = {c.id: (c.page_number or c.chunk_index + 1) for c in document.chunks}
    claims = db.query(db_models.Claim).filter(
        db_models.Claim.decision_id == decision_id,
        db_models.Claim.source_chunk_id.in_(list(page_by_chunk.keys()) or [-1]),
    ).all()

    slides_map = {}
    for c in claims:
        slides_map.setdefault(page_by_chunk[c.source_chunk_id], []).append(c)
        
    slides_response = []
    for slide_num, slide_claims in slides_map.items():
        # Determine status deterministically
        statuses = [c.verification_status for c in slide_claims]
        if "CONTRADICTION" in statuses or "EVIDENCE_SPAN_WRONG_CHUNK" in statuses:
            status = "CONTRADICTION"
            feedback = "At least one claim's quoted span was not found in its source text."
        elif "Unverified" in statuses:
            status = "WARNING"
            feedback = "Some claims on this slide lack supporting evidence or remain unverified."
        else:
            status = "VERIFIED"
            feedback = "All claims on this slide are supported by canonical evidence."
            
        slides_response.append({
            "slide_number": slide_num,
            "title": f"Slide {slide_num}",
            "status": status,
            "feedback": feedback
        })
        
    # Sort slides deterministically
    slides_response = sorted(slides_response, key=lambda x: x["slide_number"])
    
    return {
        "deck_title": document.filename,
        "slides": slides_response
    }

@router.get("/{decision_id}/work-queue")
def get_work_queue(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    import db.models as db_models
    
    items = db.query(db_models.ActionItem).filter_by(decision_id=decision_id).all()
    
    queue = []
    for item in items:
        claim_text = None
        conflict_text = None
        assumption_text = None
        
        if item.linked_claim_id:
            c = db.query(db_models.Claim).filter_by(id=item.linked_claim_id).first()
            if c: claim_text = c.statement
        if item.linked_conflict_id:
            c = db.query(db_models.EvidenceConflict).filter_by(id=item.linked_conflict_id).first()
            if c: conflict_text = c.description
        if item.linked_assumption_id:
            a = db.query(db_models.Assumption).filter_by(id=item.linked_assumption_id).first()
            if a: assumption_text = a.statement

        queue.append({
            "id": item.id,
            "title": item.title,
            "priority": item.priority,
            "status": item.status,
            "problem": item.problem,
            "why_investors_care": item.why_investors_care,
            "missing_evidence": item.missing_evidence,
            "definition_of_done": item.definition_of_done,
            "estimated_effort": item.estimated_effort,
            "expected_impact": item.expected_impact,
            "verification_criteria": item.verification_criteria,
            "linked_assumption_id": item.linked_assumption_id,
            "linked_conflict_id": item.linked_conflict_id,
            "linked_claim_id": item.linked_claim_id,
            "linked_claim_text": claim_text,
            "linked_conflict_text": conflict_text,
            "linked_assumption_text": assumption_text,
            "created_at": item.created_at,
            "completed_at": item.completed_at
        })
        
    return {"work_queue": queue}

@router.get("/{decision_id}/founder-home")
def get_founder_home(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    import db.models as db_models
    import json
    
    # 1. Readiness Score & Verdict from the latest ReviewRun
    latest_run = db.query(db_models.ReviewRun).filter_by(decision_id=decision_id).order_by(db_models.ReviewRun.completed_at.desc()).first()
    
    readiness_score = 40 # Default baseline
    verdict = "Needs More Validation"
    latest_version = 1
    
    if latest_run:
        latest_version = latest_run.deck_version or 1
        if latest_run.token_usage_json:
            pass
                
    # Since we don't have the exact JSON schema saved cleanly for the readiness, we can recalculate or fetch from DomainEvents
    last_event = db.query(db_models.DomainEvent).filter_by(decision_id=decision_id, event_type="InvestorReviewExecuted").order_by(db_models.DomainEvent.created_at.desc()).first()
    if last_event and last_event.metadata_json:
        try:
            meta = json.loads(last_event.metadata_json)
            verdict = meta.get("outcome", verdict)
        except (ValueError, TypeError):
            pass

    # For the Founder Home MVP, if we don't have a computed score, let's use the ReadinessService.
    from services.confidence_service import ReadinessService
    claims = db.query(db_models.Claim).filter(db_models.Claim.decision_id == decision_id).all()
    assumptions = db.query(db_models.Assumption).filter(db_models.Assumption.decision_id == decision_id).all()
    conflicts = db.query(db_models.EvidenceConflict).filter(db_models.EvidenceConflict.decision_id == decision_id).all()
    
    evidence_count = len(claims)
    hard_evidence_count = len([c for c in claims if c.provenance_type == "Hard Evidence"])
    unresolved_contradictions_count = len([c for c in conflicts if c.status != "RESOLVED"])
    resolved_assumptions_count = len([a for a in assumptions if a.status == "Verified"])
    
    readiness_data = ReadinessService.calculate_readiness(
        evidence_count=evidence_count,
        hard_evidence_count=hard_evidence_count,
        unresolved_contradictions_count=unresolved_contradictions_count,
        missing_information_count=0,
        staleness_penalty_count=0,
        resolved_assumptions_count=resolved_assumptions_count
    )
    # ReadinessService returns "readiness_index"; the old lookup of
    # "readiness_score" always fell back to a constant 40.
    readiness_score = readiness_data["readiness_index"]
    
    # 2. Top 3 tickets
    items = db.query(db_models.ActionItem).filter_by(decision_id=decision_id, status="TODO").order_by(db_models.ActionItem.priority.asc()).limit(3).all()
    top_tickets = []
    estimated_impact_sum = 0
    for item in items:
        # crude parser for impact string like "+15%" or "+5 points"
        impact_val = 5
        if item.expected_impact and "+" in item.expected_impact:
            import re
            m = re.search(r'\d+', item.expected_impact)
            if m:
                impact_val = int(m.group())
        estimated_impact_sum += impact_val
        
        top_tickets.append({
            "id": item.id,
            "title": item.title,
            "problem": item.problem,
            "why_investors_care": item.why_investors_care,
            "missing_evidence": item.missing_evidence,
            "definition_of_done": item.definition_of_done,
            "estimated_effort": item.estimated_effort,
            "expected_impact": item.expected_impact,
            "verification_criteria": item.verification_criteria,
            "priority": item.priority
        })
        
    # 3. Biggest risk
    biggest_risk = None
    if conflicts:
        biggest_risk = conflicts[0].resolution_rationale or "Contradictory evidence recorded for this deal."
        
    return {
        "verdict": verdict,
        "readiness_score": readiness_score,
        "top_tickets": top_tickets,
        "biggest_risk": biggest_risk,
        "latest_version": latest_version,
        "progress_since_last_upload": None,  # not computed yet (was a hard-coded "+12")
        "estimated_readiness_after_today": min(100, readiness_score + estimated_impact_sum)
    }
