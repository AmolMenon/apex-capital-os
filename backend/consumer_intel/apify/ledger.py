"""Apify spend control and run ledger.

Hard monthly budget (settings.APIFY_MONTHLY_BUDGET_USD) defaults to 0, which blocks every
run; it may be raised only to the verified free allowance (APIFY_BUDGET_VERIFIED_AT).
Before a run starts, BOTH must hold, under a database-wide lock so two workers cannot
reserve the same headroom:

  local:  sum this month of (reported usage, else reserved cap) + this run's cap <= budget
  remote: Apify's own monthly usage + this run's cap <= min(budget, account max)

The cap is reserved in ci_apify_runs before the start request is sent. If the start
outcome is unknown (network error), the reservation stays and the subscription is
blocked until an operator reviews it: the run may exist and must not be started twice.
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from sqlalchemy import func, text

from agent_runtime.common import utcnow
from consumer_intel.apify.client import TERMINAL, RunInfo
from consumer_intel.fetcher import PolicyBlocked
from core.config import settings
from db.models import CIApifyRun

BUDGET_LOCK_KEY = 0x41504659   # 'APFY': serialises budget reservations across workers
OPEN_STATES = ("reserved", "start_unknown", "READY", "RUNNING", "TIMING-OUT", "ABORTING")


def monthly_budget() -> float:
    if not settings.APIFY_BUDGET_VERIFIED_AT:
        return 0.0
    return max(0.0, float(settings.APIFY_MONTHLY_BUDGET_USD))


def month_start(now: datetime) -> datetime:
    return datetime(now.year, now.month, 1)


def month_spend(db, now: datetime) -> float:
    """Reported usage, or the reserved cap where usage is unknown, for runs this month
    (all workspaces: the budget belongs to the single Apify account)."""
    v = db.query(func.coalesce(func.sum(func.coalesce(CIApifyRun.usage_usd, CIApifyRun.charge_cap_usd)), 0.0)) \
        .filter(CIApifyRun.started_at >= month_start(now), CIApifyRun.mode == "run").scalar()
    return float(v or 0.0)


class ApifyLedger:
    def __init__(self, db_factory: Callable, *, workspace_id: int, subscription_id: int, actor: dict,
                 clock=utcnow):
        self.db_factory, self.ws, self.sub, self.actor, self.clock = (db_factory, workspace_id, subscription_id,
                                                                      actor, clock)

    def _session(self):
        return self.db_factory()

    def open_run(self) -> Optional[dict]:
        db = self._session()
        try:
            r = (db.query(CIApifyRun).filter(CIApifyRun.subscription_id == self.sub, CIApifyRun.ingested_at.is_(None),
                                             CIApifyRun.status.notin_(("start_refused",)))
                 .order_by(CIApifyRun.id.desc()).first())
            return _row(r) if r else None
        finally:
            db.close()

    def reserve(self, remote_limits: Callable[[], tuple[float, Optional[float]]]) -> dict:
        cap = float(self.actor["max_charge_usd_per_run"])
        budget = monthly_budget()
        if budget <= 0:
            raise PolicyBlocked("apify_budget_not_configured")
        if cap > budget:
            raise PolicyBlocked("apify_charge_cap_exceeds_budget")
        db = self._session()
        try:
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": BUDGET_LOCK_KEY})
            now = self.clock()
            if month_spend(db, now) + cap > budget + 1e-9:
                raise PolicyBlocked("apify_budget_exhausted")
            usage, account_max = remote_limits()
            effective = min(budget, account_max) if account_max is not None else budget
            if usage + cap > effective + 1e-9:
                raise PolicyBlocked("apify_budget_exhausted")
            r = CIApifyRun(workspace_id=self.ws, subscription_id=self.sub, actor_entry_id=self.actor["id"],
                           actor_id=self.actor["actor_id"], build=self.actor["build"], mode="run", status="reserved",
                           charge_cap_usd=cap, items_read=0, started_at=now)
            db.add(r)
            db.commit()
            return _row(r)
        finally:
            db.rollback()
            db.close()

    def record_dataset(self, dataset_id: str) -> dict:
        db = self._session()
        try:
            r = CIApifyRun(workspace_id=self.ws, subscription_id=self.sub, actor_entry_id=self.actor["id"],
                           actor_id=self.actor["actor_id"], build=self.actor["build"], mode="dataset",
                           status="SUCCEEDED", dataset_id=dataset_id, charge_cap_usd=0.0, items_read=0,
                           started_at=self.clock())
            db.add(r)
            db.commit()
            return _row(r)
        finally:
            db.close()

    def update(self, row_id: int, *, info: Optional[RunInfo] = None, status: Optional[str] = None,
               items_read: Optional[int] = None, ingested: bool = False, usage_usd: Optional[float] = None) -> None:
        db = self._session()
        try:
            r = db.get(CIApifyRun, row_id)
            if info is not None:
                r.apify_run_id = r.apify_run_id or info.run_id
                r.status = info.status
                r.dataset_id = info.dataset_id or r.dataset_id
                if info.usage_usd is not None:
                    r.usage_usd = info.usage_usd
                if info.status in TERMINAL and r.finished_at is None:
                    r.finished_at = self.clock()
            if status:
                r.status = status
            if usage_usd is not None:
                r.usage_usd = usage_usd
            if items_read is not None:
                r.items_read = items_read
            if ingested:
                r.ingested_at = self.clock()
            db.commit()
        finally:
            db.close()


def _row(r: CIApifyRun) -> dict:
    return {"id": r.id, "apify_run_id": r.apify_run_id, "dataset_id": r.dataset_id, "status": r.status,
            "mode": r.mode, "items_read": r.items_read or 0}
