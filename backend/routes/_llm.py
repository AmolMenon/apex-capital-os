"""Decision-scoped model provider for the v1 routes (M9).

Wraps get_llm_provider (so test overrides of it still apply) and, for a live gateway provider, binds the deal's
workspace: each call is then reserved against the workspace's monthly budget before it is sent and recorded in the
llm_calls ledger. A deal without a workspace cannot make a live call, because there is no budget to charge it to.
"""
from fastapi import Depends, HTTPException

from auth.dependencies import require_decision_write
from db.models import Decision
from services.llm_provider import BaseLLMProvider, get_llm_provider


def decision_llm_provider(decision: Decision = Depends(require_decision_write),
                          llm: BaseLLMProvider = Depends(get_llm_provider)) -> BaseLLMProvider:
    from db.database import SessionLocal
    from llm_gateway.gateway import GatewayLLMProvider

    if isinstance(llm, GatewayLLMProvider):
        if not decision.workspace_id:
            raise HTTPException(status_code=409, detail="This deal has no workspace, so model calls cannot be "
                                                        "budgeted. Move it into a workspace first.")
        llm.bind_workspace(decision.workspace_id, SessionLocal)
    return llm
