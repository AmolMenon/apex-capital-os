import asyncio
import json
from typing import Any, Dict, Set

from fastapi import APIRouter, Depends, Request
from sse_starlette.sse import EventSourceResponse

from auth.dependencies import get_current_active_user
from core.events import event_bus
from db.database import SessionLocal
from db.models import Decision, User, WorkspaceMembership

router = APIRouter()


def format_sse_event(payload: Dict[str, Any]) -> Dict[str, str]:
    """SSE frames must carry JSON. Previously the Python dict repr was sent,
    which the frontend could not parse (SYSTEM_AUDIT 3.2)."""
    return {"event": "message", "data": json.dumps(payload, default=str)}


def _accessible_decision_ids(user: User) -> Set[int]:
    db = SessionLocal()
    try:
        rows = (
            db.query(Decision.id)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Decision.workspace_id)
            .filter(WorkspaceMembership.user_id == user.id)
            .all()
        )
        return {r[0] for r in rows}
    finally:
        db.close()


@router.get("/stream")
async def event_stream(request: Request, current_user: User = Depends(get_current_active_user)):
    """
    Authenticated SSE stream of domain events for deals the caller can access.
    Previously unauthenticated and broadcast every tenant's events to everyone.
    Events not tied to an accessible decision are not sent. The accessible set
    is computed when the stream opens; deals created later need a reconnect.
    """
    allowed = _accessible_decision_ids(current_user)

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        event_bus.subscribe(queue)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    continue
                if payload.get("decision_id") in allowed:
                    yield format_sse_event(payload)
        except asyncio.CancelledError:
            pass
        finally:
            event_bus.unsubscribe(queue)

    return EventSourceResponse(event_generator())
