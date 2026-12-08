from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.dependencies import require_decision_access, require_decision_write
from db.database import get_db
from db.models import Decision
from services.investor_review_service import InvestorReviewService
from routes._llm import decision_llm_provider
from services.llm_provider import BaseLLMProvider, get_llm_provider

router = APIRouter()


@router.post("/{decision_id}/investor_review")
def run_investor_review(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write),
    llm: BaseLLMProvider = Depends(decision_llm_provider),
):
    # Previously this silently used a canned test memo (about an unrelated
    # company) whenever APEX_LLM_MODE != "live". Now an unconfigured LLM is an
    # explicit 503 and provider failures a sanitised 502 (handlers in main.py).
    service = InvestorReviewService(db=db, llm_provider=llm)
    try:
        return service.generate_review(decision_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
