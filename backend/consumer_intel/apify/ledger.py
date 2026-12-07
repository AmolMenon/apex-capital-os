"""Apify spend control and run ledger.

Hard TOTAL budget (settings.APIFY_TOTAL_BUDGET_USD; approved amount USD 15, lifetime,
ONE budget for the single Apify account shared by all workspaces) defaults to 0, which
blocks every run; raising it requires a recorded approval (APIFY_BUDGET_APPROVED_AT).

Accounting is conservative: every run counts max(reserved cap, reported usage), so a
low early usage report or delayed billing can never free budget below the cap; a refused
start (definitive 4xx, no run created) counts 0; reconciliation adjustments count their
amount. Dataset-only reads count 0 (they start nothing).

Before a run starts, under ONE database-wide advisory lock (two workers can never reserve
the same headroom, and one subscription can never have two runs in flight):
  1. no run of this subscription is open (reserved / start_unknown / running);
  2. no run was billed above its cap without operator review (billing discrepancy);
  3. accounted total + this run's cap <= budget;
  4. Apify's own usage is reachable and well-formed (else fail closed);
  5. Apify's reported current-period usage <= what Apex accounted over the trailing
     31 days + tolerance (else untracked or delayed spend: fail closed until an approver
     records a reconciliation adjustment);
  6. Apify's usage + cap <= the account's own usage limit, when Apify reports one.
Only then is the cap reserved (committed) and the start request sent.

TENANCY NOTE: these sums deliberately span all workspaces. When Phase 1 Stage 1.5
enables row-level security, the budget queries must run through a SECURITY DEFINER
function (or a dedicated non-tenant ledger), or the cap would silently become per-workspace.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional

from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError

from agent_runtime.common import utcnow
from consumer_intel import collection_policy as CP
from consumer_intel.apify.client import TERMINAL, RunInfo
from consumer_intel.fetcher import PolicyBlocked
from core.config import settings
from db.models import CIApifyRun, CIDiscoveryRun

BUDGET_LOCK_KEY = 0x41504659   # 'APFY': serialises budget reservations across workers
OPEN_STATES = ("reserved", "start_unknown", "READY", "RUNNING", "TIMING-OUT", "ABORTING")


def total_budget() -> float:
    """The configured total budget, never above the collection policy's hard ceiling."""
    if not settings.APIFY_BUDGET_APPROVED_AT:
        return 0.0
    return min(max(0.0, float(settings.APIFY_TOTAL_BUDGET_USD)), float(CP.HARD_SPEND_CEILING_USD))


TOLERANCE_USD = 0.05          # rounding between Apex's ledger and Apify's usage report
RECONCILE_WINDOW = timedelta(days=31)


def _accounted():
    return func.greatest(CIApifyRun.charge_cap_usd, func.coalesce(CIApifyRun.usage_usd, 0.0))


def total_spend(db, since: Optional[datetime] = None) -> float:
    """Accounted spend of every Apex run and reconciliation adjustment (all workspaces)."""
    q = db.query(func.coalesce(func.sum(_accounted()), 0.0)).filter(CIApifyRun.mode.in_(("run", "adjustment")))
    if since is not None:
        q = q.filter(CIApifyRun.started_at >= since)
    return float(q.scalar() or 0.0)


def discovery_live_spend(db, since: Optional[datetime] = None) -> float:
    """Spend recorded by live consumer-discovery runs (all workspaces; reserved maxima until Apify reports)."""
    q = db.query(func.coalesce(func.sum(CIDiscoveryRun.spend_usd), 0)).filter(CIDiscoveryRun.mode == "live")
    if since is not None:
        q = q.filter(CIDiscoveryRun.created_at >= since)
    return float(q.scalar() or 0.0)


def _prior_unrecorded(since: Optional[datetime] = None) -> float:
    if since is not None and since > CP.PRIOR_UNRECORDED_SPEND_AT:
        return 0.0
    return float(CP.PRIOR_UNRECORDED_SPEND_USD)


def all_live_spend(db, since: Optional[datetime] = None) -> float:
    """Every live Apify spend Apex knows of, on every path: this connector's ledger, live discovery runs and
    the spend recorded in the collection policy that predates both. This is what the hard ceiling caps."""
    return total_spend(db, since) + discovery_live_spend(db, since) + _prior_unrecorded(since)


def acquire_budget_lock(db) -> bool:
    """Serialise every spend reservation (this connector and live discovery) until the transaction ends.

    Returns False when the lock could not be taken within 30 seconds (callers fail closed). Not PostgreSQL (unit
    tier): nothing to serialise against, returns True.
    """
    if db.get_bind().dialect.name != "postgresql":
        return True
    db.execute(text("SET LOCAL lock_timeout = '30s'"))   # waiting workers fail closed, never hang
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": BUDGET_LOCK_KEY})
    except OperationalError:
        return False
    return True


def unreviewed_overruns(db) -> int:
    return db.query(func.count(CIApifyRun.id)).filter(
        CIApifyRun.mode == "run", CIApifyRun.usage_usd > CIApifyRun.charge_cap_usd + TOLERANCE_USD,
        CIApifyRun.reviewed_at.is_(None)).scalar() or 0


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

    def precheck(self) -> None:
        """Local checks that need no network: run before ANY request to Apify."""
        budget = total_budget()
        if budget <= 0:
            raise PolicyBlocked("apify_budget_not_configured")
        if float(self.actor["max_charge_usd_per_run"]) > budget:
            raise PolicyBlocked("apify_charge_cap_exceeds_budget")

    def reserve(self, remote_limits: Callable[[], tuple[float, Optional[float]]]) -> dict:
        self.precheck()
        cap = float(self.actor["max_charge_usd_per_run"])
        budget = total_budget()
        db = self._session()
        try:
            if not acquire_budget_lock(db):
                raise PolicyBlocked("apify_budget_lock_timeout")
            now = self.clock()
            if db.query(CIApifyRun.id).filter(CIApifyRun.subscription_id == self.sub, CIApifyRun.mode == "run",
                                              CIApifyRun.status.in_(OPEN_STATES)).first():
                raise PolicyBlocked("apify_run_in_progress")
            if unreviewed_overruns(db):
                raise PolicyBlocked("apify_billing_discrepancy")
            if all_live_spend(db) + cap > budget + 1e-9:
                raise PolicyBlocked("apify_budget_exhausted")
            usage, account_max = remote_limits()          # unreachable / malformed -> raises: fail closed
            if usage > all_live_spend(db, since=now - RECONCILE_WINDOW) + TOLERANCE_USD:
                raise PolicyBlocked("apify_billing_discrepancy")
            if account_max is not None and usage + cap > account_max + 1e-9:
                raise PolicyBlocked("apify_account_limit_reached")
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
               items_read: Optional[int] = None, ingested: bool = False, usage_usd: Optional[float] = None,
               charge_cap_usd: Optional[float] = None) -> None:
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
            if charge_cap_usd is not None:
                r.charge_cap_usd = charge_cap_usd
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
