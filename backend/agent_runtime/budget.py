"""Per-workspace monthly usage budgets with atomic pre-call reservations.

Before every provider call the gateway reserves an upper-bound estimate (input
size + max output tokens, and its cost when the model is priced) against the
workspace's monthly usage row, under a row lock, so concurrent calls can never
jointly exceed the limit. After the call the reservation is replaced by actual
usage; on failure it is released.

Unknown pricing stays unknown: cost is accumulated only for priced models; token
use on unpriced models is tracked separately. A workspace with a *cost* limit
cannot use an unpriced model (the limit could not be enforced), so such calls are
refused with LLM_BUDGET_PRICING_UNKNOWN.

Global cap (LLM_GLOBAL_COST_CAP_USD): when set, every reservation first takes one database-wide advisory lock, then
checks the sum of used and reserved cost over every workspace and every period in this database. Concurrent calls in
different workspaces therefore cannot jointly pass the cap either. Unpriced models are refused while it is set.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from agent_runtime.common import utcnow
from core.config import settings
from db.models import WorkspaceBudget, WorkspaceUsage
from llm_gateway.errors import LLMBudgetExceeded


class BudgetExhausted(LLMBudgetExceeded):
    code = "LLM_BUDGET_EXCEEDED"


class BudgetPricingUnknown(LLMBudgetExceeded):
    code = "LLM_BUDGET_PRICING_UNKNOWN"


class GlobalCapExhausted(LLMBudgetExceeded):
    code = "LLM_GLOBAL_COST_CAP_EXCEEDED"


GLOBAL_LOCK_KEY = 0x41504558   # 'APEX': serialises reservations while a global cap is set


@dataclass
class Reservation:
    workspace_id: int
    period_start: date
    tokens: int
    cost_usd: Optional[float]


def period_start(now=None) -> date:
    now = now or utcnow()
    return date(now.year, now.month, 1)


class BudgetService:
    def __init__(self, db, clock=utcnow):
        self.db = db
        self.clock = clock

    def limits(self, workspace_id: int) -> tuple[Optional[int], Optional[float]]:
        row = self.db.query(WorkspaceBudget).filter_by(workspace_id=workspace_id).first()
        if row is None:
            return settings.BUDGET_DEFAULT_MONTHLY_TOKENS, settings.BUDGET_DEFAULT_MONTHLY_COST_USD
        return row.monthly_token_limit, row.monthly_cost_limit_usd

    def usage(self, workspace_id: int) -> Optional[WorkspaceUsage]:
        return (self.db.query(WorkspaceUsage)
                .filter_by(workspace_id=workspace_id, period_start=period_start(self.clock())).first())

    def ensure_available(self, workspace_id: int) -> None:
        """Cheap pre-check used at enqueue time (the authoritative check is the reservation)."""
        token_limit, cost_limit = self.limits(workspace_id)
        u = self.usage(workspace_id)
        if u is None:
            if token_limit == 0 or cost_limit == 0:
                raise BudgetExhausted("monthly budget is zero for this workspace")
            return
        if token_limit is not None and u.tokens_used + u.tokens_reserved >= token_limit:
            raise BudgetExhausted("monthly token budget exhausted for this workspace")
        if cost_limit is not None and u.cost_used_usd + u.cost_reserved_usd >= cost_limit:
            raise BudgetExhausted("monthly cost budget exhausted for this workspace")

    # ------------------------------------------------------------------ reservations (own transactions)
    def _locked_usage(self, workspace_id: int, start: date) -> WorkspaceUsage:
        now = self.clock()
        self.db.execute(pg_insert(WorkspaceUsage.__table__).values(
            workspace_id=workspace_id, period_start=start, tokens_reserved=0, tokens_used=0,
            cost_reserved_usd=0.0, cost_used_usd=0.0, unpriced_tokens_used=0, updated_at=now,
        ).on_conflict_do_nothing())
        return (self.db.query(WorkspaceUsage).filter_by(workspace_id=workspace_id, period_start=start)
                .with_for_update().populate_existing().one())

    def reserve(self, workspace_id: int, tokens: int, cost_usd: Optional[float]) -> Reservation:
        token_limit, cost_limit = self.limits(workspace_id)
        start = period_start(self.clock())
        cap = settings.LLM_GLOBAL_COST_CAP_USD
        try:
            if cap is not None:
                # always taken before any row lock, so lock order is the same for every caller (no deadlock)
                self.db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": GLOBAL_LOCK_KEY})
                if cost_usd is None:
                    raise BudgetPricingUnknown("this model has no configured price and a global cost cap is set")
                total = self.db.query(func.coalesce(func.sum(WorkspaceUsage.cost_used_usd
                                                             + WorkspaceUsage.cost_reserved_usd), 0.0)).scalar()
                if float(total) + cost_usd > cap:
                    raise GlobalCapExhausted("the global model cost cap would be exceeded")
            u = self._locked_usage(workspace_id, start)
            if cost_limit is not None and cost_usd is None:
                raise BudgetPricingUnknown("this model has no configured price and the workspace has a cost limit")
            if token_limit is not None and u.tokens_used + u.tokens_reserved + tokens > token_limit:
                raise BudgetExhausted("monthly token budget would be exceeded")
            if cost_limit is not None and u.cost_used_usd + u.cost_reserved_usd + cost_usd > cost_limit:
                raise BudgetExhausted("monthly cost budget would be exceeded")
            u.tokens_reserved += tokens
            if cost_usd is not None:
                u.cost_reserved_usd += cost_usd
            u.updated_at = self.clock()
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return Reservation(workspace_id, start, tokens, cost_usd)

    def settle(self, r: Reservation, tokens_used: int, cost_used: Optional[float]) -> None:
        try:
            u = self._locked_usage(r.workspace_id, r.period_start)
            self._unreserve(u, r)
            u.tokens_used += tokens_used
            if cost_used is not None:
                u.cost_used_usd += cost_used
            else:
                u.unpriced_tokens_used += tokens_used
            u.updated_at = self.clock()
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def release(self, r: Reservation) -> None:
        try:
            u = self._locked_usage(r.workspace_id, r.period_start)
            self._unreserve(u, r)
            u.updated_at = self.clock()
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    @staticmethod
    def _unreserve(u: WorkspaceUsage, r: Reservation) -> None:
        u.tokens_reserved = max(0, u.tokens_reserved - r.tokens)
        if r.cost_usd is not None:
            u.cost_reserved_usd = max(0.0, u.cost_reserved_usd - r.cost_usd)


class WorkspaceBudgetGuard:
    """Gateway budget hook bound to one workspace; uses its own short sessions so
    reservations commit independently of the job's transaction."""

    def __init__(self, session_factory: Callable, workspace_id: int, clock=utcnow):
        self.session_factory = session_factory
        self.workspace_id = workspace_id
        self.clock = clock

    def _svc(self):
        return BudgetService(self.session_factory(), clock=self.clock)

    def reserve(self, tokens: int, cost_usd: Optional[float]) -> Reservation:
        svc = self._svc()
        try:
            return svc.reserve(self.workspace_id, tokens, cost_usd)
        finally:
            svc.db.close()

    def settle(self, r: Reservation, tokens_used: int, cost_used: Optional[float]) -> None:
        svc = self._svc()
        try:
            svc.settle(r, tokens_used, cost_used)
        finally:
            svc.db.close()

    def release(self, r: Reservation) -> None:
        svc = self._svc()
        try:
            svc.release(r)
        finally:
            svc.db.close()
