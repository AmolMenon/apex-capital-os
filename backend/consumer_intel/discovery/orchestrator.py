"""Collection orchestrator: runs, jobs, limits, Apify execution, normalisation, de-duplication, analysis.

  create_run(...)  validates inputs, limits and spend confirmation; refuses live runs without a token
                   (status blocked_config, no network call); returns the queued run.
  execute(...)     discovery jobs -> discovery -> plan -> collection jobs -> ingest -> analyse -> summary.

Every Apify run is started with maxItems, a timeout, memory and maxTotalChargeUsd (Apify enforces the
charge cap for pay-per-event Actors); Apex also enforces the per-collection and per-company spend caps
before each run, a local runtime deadline per run (the run is aborted when it passes) and an overall
deadline, and never has more than max_concurrent_runs Actor runs in flight. When Apify does not report a
run's cost, the reserved maximum charge is counted (never zero).

The collection policy (consumer_intel.collection_policy) governs both planning and execution. A live run
needs collection-specific approvals (one Actor, exact queries or targets, record limit, maximum spend, who
pays platform usage), each usable for one collection run. Before every live Actor run Apex checks that the
source is in the policy, that the Actor's pricing was reviewed and still matches Apify's current pricing,
that an approval covers the Actor and the exact query or target with the same cost responsibility, the
pilot-scale limits for platforms whose terms are not verified, and the hard spend ceiling across all live
collection. A refused run is recorded as blocked_policy (blocked_budget for a spend cap) with the policy's
reason; nothing is started.
"""
from __future__ import annotations

import hashlib
import logging
import time
import uuid
from collections import deque
from decimal import Decimal
from typing import Callable, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from agent_runtime.common import utcnow
from consumer_intel import analysis as AN
from consumer_intel import pipeline as PL
from consumer_intel import collection_policy as CP
from consumer_intel.apify.ledger import acquire_budget_lock, all_live_spend
from consumer_intel.discovery import adapters as AD
from consumer_intel.discovery import coverage as CV
from consumer_intel.discovery import discover as DS
from consumer_intel.discovery.apify_api import (ApifyApi, ApifyConfigError, ApifyContractError, ApifyHTTPError,
                                                auth_status)
from consumer_intel.discovery.config import Limits, load_registry, limits as make_limits
from core.config import settings
from db.models import (CIApprovalReservation, CICollectionJob, CICompany, CIDiscoveryRun, CIItem, CIReviewMeta,
                       CITerm)

logger = logging.getLogger("apex.consumer_discovery")
POLL_S = 10


class StartError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _uid() -> str:
    return str(uuid.uuid4())


# --------------------------------------------------------------------------- company and terms
def ensure_company(db, workspace_id: int, decision_id: int, brand: str, user_id: Optional[int], clock=utcnow) -> CICompany:
    co = db.query(CICompany).filter_by(workspace_id=workspace_id, decision_id=decision_id).order_by(CICompany.id).first()
    now = clock()
    if co is None:
        co = CICompany(public_id=_uid(), workspace_id=workspace_id, name=brand[:200], slug=DS.slug(brand)[:80] or "brand",
                       status="active", decision_id=decision_id, created_by=user_id, created_at=now, updated_at=now)
        db.add(co)
        db.flush()
    return co


def add_terms(db, co: CICompany, kind_values: list[tuple[str, str]], clock=utcnow) -> None:
    have = {(t.kind, t.normalized) for t in db.query(CITerm).filter_by(company_id=co.id)}
    for kind, value in kind_values:
        norm = PL.normalize(value)
        if norm and (kind, norm) not in have and len(value) <= 200:
            db.add(CITerm(workspace_id=co.workspace_id, company_id=co.id, kind=kind, value=value, normalized=norm,
                          active=True, created_at=clock()))
            have.add((kind, norm))
    db.flush()


def company_spend(db, company_id: int, exclude_run: Optional[int] = None) -> Decimal:
    q = db.query(func.coalesce(func.sum(CIDiscoveryRun.spend_usd), 0)).filter(CIDiscoveryRun.company_id == company_id,
                                                                               CIDiscoveryRun.mode == "live")
    if exclude_run:
        q = q.filter(CIDiscoveryRun.id != exclude_run)
    return Decimal(str(q.scalar() or 0))


# --------------------------------------------------------------------------- create
def approvals_already_used(db, refs: list[str]) -> list[str]:
    """Approval references already reserved by a live collection (any workspace). A courtesy pre-check for a clear
    error; the unique approval_ref of ci_approval_reservations is what enforces single use under concurrency."""
    if not refs:
        return []
    return sorted(r for (r,) in db.query(CIApprovalReservation.approval_ref)
                  .filter(CIApprovalReservation.approval_ref.in_(refs)))


def reserve_approvals(db, run: CIDiscoveryRun, approvals: list[CP.CollectionApproval], user_id: Optional[int],
                      clock=utcnow) -> None:
    """Atomically reserve every approval for this run: all or none. A concurrent request that reserved one of
    them first makes this raise APPROVAL_ALREADY_USED (the unique index serialises the two inserts)."""
    try:
        with db.begin_nested():
            for a in approvals:
                db.add(CIApprovalReservation(approval_ref=a.ref, run_id=run.id, workspace_id=run.workspace_id,
                                             brand=a.brand, source_kind=a.source_kind, actor_id=a.actor_id,
                                             approval=a.as_dict(), reserved_by=user_id, reserved_at=clock()))
            db.flush()
    except IntegrityError:
        raise StartError("APPROVAL_ALREADY_USED", "An approval in this request was reserved by another live "
                                                  "collection; approvals are single-use. No Actor was started.") from None


def create_run(db, user_id: int, workspace_id: int, decision_id: int, inputs: dict, mode: str,
               limit_overrides: Optional[dict] = None, confirm_spend_usd: Optional[str] = None,
               clock=utcnow, approvals: Optional[list] = None) -> CIDiscoveryRun:
    brand = (inputs.get("brand") or "").strip()
    if not brand:
        raise StartError("BRAND_REQUIRED", "A brand name is required")
    if mode not in ("live", "mock"):
        raise StartError("INVALID_MODE", "mode must be live or mock")
    if mode == "mock" and settings.APP_ENV not in ("development", "test"):
        raise StartError("MOCK_NOT_ALLOWED", "Mock collection is only available in development and test")
    lim = make_limits(limit_overrides)
    approved: list[CP.CollectionApproval] = []
    co = ensure_company(db, workspace_id, decision_id, brand, user_id, clock)
    now = clock()
    run = CIDiscoveryRun(public_id=_uid(), workspace_id=workspace_id, decision_id=decision_id, company_id=co.id,
                         brand=brand, inputs=_clean_inputs(inputs), mode=mode, status="queued", stage=None,
                         limits=lim.as_dict(), spend_cap_usd=lim.max_spend_per_collection_usd, spend_usd=Decimal(0),
                         created_by=user_id, created_at=now, updated_at=now)
    if mode == "live":
        auth = auth_status()
        if not auth["configured"]:
            run.status, run.error, run.finished_at = "blocked_config", (
                f"{auth['problem']}. No Apify Actor was started."), now
        else:
            if confirm_spend_usd is None or Decimal(str(confirm_spend_usd)) != lim.max_spend_per_collection_usd:
                raise StartError("SPEND_NOT_CONFIRMED",
                                 f"Confirm the maximum spend for this collection: {lim.max_spend_per_collection_usd} USD")
            try:
                parsed = CP.parse_approvals(approvals, today=clock().date())
            except CP.PolicyRefusal as e:
                raise StartError("APPROVAL_INVALID", f"Collection approval refused: {e}") from None
            if not parsed:
                raise StartError("APPROVAL_REQUIRED", "Live collection needs a collection-specific approval for each "
                                 "Actor run (Actor, exact queries or targets, record limit, maximum spend, cost "
                                 "responsibility). No Actor was started.")
            if any(a.brand.casefold() != brand.casefold() for a in parsed):
                raise StartError("APPROVAL_BRAND_MISMATCH", "Every approval must name the brand of this collection")
            registry, _ = load_registry()
            for a in parsed:
                spec = registry.get(a.source_kind)
                try:
                    if spec is None:
                        raise CP.PolicyRefusal("approval_unknown_source", a.source_kind)
                    CP.check_approval_scale(a, spec.platform)     # refused here, long before any Actor could start
                except CP.PolicyRefusal as e:
                    raise StartError("APPROVAL_INVALID", f"Collection approval {a.ref} refused: {e}") from None
            used = approvals_already_used(db, [a.ref for a in parsed])
            if used:
                raise StartError("APPROVAL_ALREADY_USED",
                                 f"Approval(s) already used by an earlier live collection: {', '.join(used)}")
            approved = parsed
            remaining = lim.max_spend_per_company_usd - company_spend(db, co.id)
            if remaining <= 0:
                run.status, run.error, run.finished_at = "blocked_config", (
                    f"The company's Apify spend cap ({lim.max_spend_per_company_usd} USD) is used up"), now
            else:
                run.spend_cap_usd = min(lim.max_spend_per_collection_usd, remaining)
    approved = approved if run.status == "queued" else []     # a run that cannot start reserves nothing
    if approved:
        run.inputs = {**run.inputs, "approvals": [a.as_dict() for a in approved]}
    db.add(run)
    db.flush()
    if approved:
        try:
            reserve_approvals(db, run, approved, user_id, clock)
        except StartError:
            db.rollback()
            raise
    add_terms(db, co, [("brand", brand)] + [("alias", a) for a in DS.aliases(brand) if a != brand] +
              [("product", p) for p in run.inputs["products"]] + [("competitor", c) for c in run.inputs["competitors"]],
              clock)
    db.commit()
    return run


def _clean_inputs(inputs: dict) -> dict:
    def lst(v):
        return [str(x).strip()[:200] for x in (v or []) if str(x).strip()][:20]
    return {"brand": inputs["brand"].strip()[:200], "website": (inputs.get("website") or "").strip()[:500] or None,
            "products": lst(inputs.get("products")), "category": (inputs.get("category") or "").strip()[:80] or None,
            "competitors": lst(inputs.get("competitors")), "geography": (inputs.get("geography") or "IN").strip()[:8],
            "date_from": inputs.get("date_from"), "date_to": inputs.get("date_to")}


# --------------------------------------------------------------------------- execute
class Executor:
    def __init__(self, db, run: CIDiscoveryRun, api: ApifyApi, *, clock=utcnow, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic, poll_s: int = POLL_S):
        self.db, self.run, self.api, self.clock, self.sleep, self.monotonic = db, run, api, clock, sleep, monotonic
        self.poll_s = poll_s
        self.registry, self.unsupported = load_registry()
        self.lim = Limits(**{k: (Decimal(v) if isinstance(getattr(Limits(), k), Decimal) else v)
                             for k, v in run.limits.items()})
        self.company = db.get(CICompany, run.company_id)
        self.method = "apify_live" if run.mode == "live" else "apify_mock"
        self.deadline = monotonic() + self.lim.max_total_runtime_s
        self.halt: Optional[str] = None       # reason to stop starting new runs (auth failure, budget, cancel)
        # Live: only approvals this run actually reserved count (the reservation table is authoritative).
        self.approvals = CP.parse_approvals([r.approval for r in db.query(CIApprovalReservation).filter_by(
            run_id=run.id).order_by(CIApprovalReservation.id)]) if run.mode == "live" else []
        self.authorised: dict[int, CP.Authorisation] = {}     # job id -> the approval and limits it ran under
        self._pricing: dict[str, CP.Pricing] = {}

    # ---------------------------------------------------------------- bookkeeping
    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self.run, k, v)
        self.run.updated_at = self.clock()
        self.db.commit()

    def _job(self, phase: str, key: str, platform: str, *, target=None, competitor=None, query=None, status="planned",
             reason=None) -> CICollectionJob:
        spec = self.registry.get(key)
        j = CICollectionJob(public_id=_uid(), workspace_id=self.run.workspace_id, run_id=self.run.id,
                            decision_id=self.run.decision_id, phase=phase, source_kind=key, platform=platform,
                            target=(target or None) and str(target)[:300], competitor=competitor,
                            query=(query or None) and query[:500], actor_key=key if spec else None,
                            actor_id=spec.actor_id if spec else None, collection_mode=self.run.mode, status=status,
                            attempts=0, records_retrieved=0, records_accepted=0, records_rejected=0, duplicates=0,
                            failure_reason=reason, created_at=self.clock())
        self.db.add(j)
        self.db.flush()
        return j

    def _cancelled(self) -> bool:
        self.db.refresh(self.run)
        return self.run.status == "cancelled"

    # ---------------------------------------------------------------- Actor execution
    def _run_jobs(self, jobs: list[tuple[CICollectionJob, dict, Callable]]) -> None:
        """Run (job, params, on_items) entries: at most max_concurrent_runs in flight; spend reserved before start."""
        pending = deque(jobs)
        active: dict[int, tuple] = {}
        while pending or active:
            if self._cancelled():
                self.halt = "cancelled"
            while pending and len(active) < self.lim.max_concurrent_runs and not self.halt:
                job, params, on_items = pending.popleft()
                started = self._start(job, params)
                if started is not None:
                    active[job.id] = (job, params, on_items, started, self.monotonic() + self.lim.max_runtime_s_per_run)
                elif job.status == "planned" and self.halt:
                    pending.appendleft((job, params, on_items))
                    break
            if self.halt:
                for job, *_ in list(pending):
                    job.status = "cancelled" if self.halt == "cancelled" else "blocked_budget" \
                        if self.halt == "budget" else "failed"
                    job.failure_reason = job.failure_reason or {
                        "cancelled": "run cancelled by the analyst",
                        "budget": "spend cap reached before this source started",
                        "auth": "Apify authentication failed",
                        "policy": "stopped: an earlier Actor run was billed differently from its approval",
                    }.get(self.halt, self.halt)
                pending.clear()
            for jid, (job, params, on_items, info, deadline) in list(active.items()):
                try:
                    if self.halt == "cancelled":
                        info = self.api.abort_run(info.run_id)
                        info.status = "ABORTED"
                    elif self.monotonic() >= min(deadline, self.deadline):
                        info = self.api.wait_for_run(info.run_id, deadline_s=0)
                    else:
                        info = self.api.get_run(info.run_id)
                except (ApifyHTTPError, ApifyContractError) as e:
                    self._fail(job, f"status check failed: {e}")
                    del active[jid]
                    continue
                if info.terminal:
                    del active[jid]
                    retry = self._finish(job, info, on_items)
                    if retry:
                        pending.append((job, params, on_items))
            self.db.commit()
            if active:
                self.sleep(self.poll_s)

    SPEND_LIMIT_CODES = ("hard_spend_ceiling", "company_spend_cap")

    def _block(self, job: CICollectionJob, e: CP.PolicyRefusal) -> None:
        """A run refused by the collection policy before anything was started: blocked_policy (blocked_budget for
        spend limits), with the policy's reason. Never recorded as a technical failure."""
        job.status = "blocked_budget" if e.code in self.SPEND_LIMIT_CODES else "blocked_policy"
        job.finished_at = self.clock()
        job.failure_reason = f"blocked by the collection policy ({e.code})" + (f": {e.detail}" if e.detail else "")
        self.db.commit()

    def _current_pricing(self, spec) -> CP.Pricing:
        """Apify's current pricing for the Actor (read-only metadata request; cached for the collection)."""
        if spec.actor_id not in self._pricing:
            try:
                self.api.ensure_authenticated()
                meta = self.api.actor(spec.actor_id)
            except (ApifyHTTPError, ApifyContractError) as e:
                if isinstance(e, ApifyHTTPError) and e.status == 401:
                    self.halt = "auth"
                raise CP.PolicyRefusal("pricing_unverified", f"Apify's pricing could not be read ({e})") from None
            self._pricing[spec.actor_id] = CP.pricing_from_actor(meta)
        return self._pricing[spec.actor_id]

    def _start(self, job: CICollectionJob, params: dict):
        spec = self.registry[job.source_kind]
        why = CP.planning_refusal(job.source_kind, job.platform)
        if why:
            self._block(job, CP.PolicyRefusal("source_outside_policy", why))
            return None
        reserve = min(spec.max_charge_usd, Decimal(str(self.run.spend_cap_usd)) - Decimal(str(self.run.spend_usd)))
        if reserve <= 0:
            self.halt = "budget"
            return None
        if self.monotonic() >= self.deadline:
            self.halt = "runtime limit for the whole collection reached"
            return None
        run_input = AD.INPUT_BUILDERS[spec.input_builder](params)
        run_input = {k: v for k, v in run_input.items() if v is not None}
        try:
            CP.check_run_input(run_input)
        except CP.PolicyRefusal as e:
            self._fail(job, f"input {e.detail} is not permitted ({e.code}: proxy/cookie/login settings and platforms "
                            "outside the collection policy are never sent)")
            return None
        max_items = min(spec.max_items if job.phase == "discovery" else self.lim.max_records_per_actor,
                        self.lim.max_records_per_actor)
        if self.run.mode == "live":
            try:
                if not spec.pricing.reviewed:            # refused before any request to Apify
                    raise CP.PolicyRefusal("pricing_not_reviewed",
                                           "the registry has no reviewed pricing and cost responsibility for this Actor")
                actual = self._current_pricing(spec)     # read-only request, outside the budget lock
                # Check-and-reserve is serialised with every other spend reservation (both Apify paths, all
                # workers) and committed before the run starts, so concurrent collections cannot both fit
                # under the hard ceiling or the company cap.
                self.db.commit()
                if not acquire_budget_lock(self.db):
                    self.db.rollback()
                    raise CP.PolicyRefusal("budget_lock_timeout", "another collection is reserving spend")
                auth = CP.authorise_run(
                    brand=self.run.brand, source_kind=job.source_kind, platform=job.platform, actor_id=spec.actor_id,
                    scope=job.query or params.get("url") or job.target, requested_items=max_items,
                    requested_charge_usd=reserve, declared=spec.pricing, actual=actual,
                    approvals=self.approvals, spent_total_usd=Decimal(str(all_live_spend(self.db))))
                company_left = self.lim.max_spend_per_company_usd - company_spend(self.db, self.run.company_id)
                if auth.max_charge_usd > company_left:
                    raise CP.PolicyRefusal("company_spend_cap", f"{self.lim.max_spend_per_company_usd} USD for this "
                                                                "company across its live collections")
            except CP.PolicyRefusal as e:
                self._block(job, e)                       # commits: releases the budget lock
                return None
            max_items, reserve = auth.max_items, auth.max_charge_usd
            self.authorised[job.id] = auth
        job.actor_input, job.attempts, job.started_at, job.status = run_input, job.attempts + 1, self.clock(), "running"
        job.usage_usd = reserve                           # reserved until Apify reports the real cost
        self.run.spend_usd = Decimal(str(self.run.spend_usd)) + reserve
        self.db.commit()                                  # the reservation is durable before anything is spent
        try:
            info = self.api.start_run(spec.actor_id, run_input, max_items=max_items,
                                      timeout_s=min(spec.timeout_s, self.lim.max_runtime_s_per_run),
                                      memory_mb=spec.memory_mb, max_charge_usd=float(reserve))
        except ApifyHTTPError as e:
            if e.status == 401:
                self.halt = "auth"
            elif e.status == 402:
                self.halt = "budget"
            definite = 400 <= e.status < 500              # Apify refused the request: no run was started
            if definite:
                self._release(job)
            self._fail(job, f"could not start the Actor ({e})" + (
                "" if definite else "; whether a run started is unknown, so its maximum charge stays reserved"))
            return None
        except ApifyContractError as e:
            self._fail(job, f"unexpected Apify response when starting the run: {e}; its maximum charge stays reserved")
            return None
        job.actor_run_id, job.dataset_id = info.run_id, info.dataset_id
        self.db.commit()
        return info

    def _release(self, job: CICollectionJob) -> None:
        self.run.spend_usd = Decimal(str(self.run.spend_usd)) - Decimal(str(job.usage_usd or 0))
        job.usage_usd = None

    def _fail(self, job: CICollectionJob, reason: str) -> None:
        job.status, job.failure_reason, job.finished_at = "failed", reason[:2000], self.clock()
        self.db.commit()

    def _finish(self, job: CICollectionJob, info, on_items) -> bool:
        """Record the run's outcome, fetch its dataset (also for failed / aborted runs: partial results).
        Returns True when the job should be retried."""
        if info.usage_usd is not None:
            self.run.spend_usd = Decimal(str(self.run.spend_usd)) - Decimal(str(job.usage_usd or 0)) + \
                Decimal(str(info.usage_usd))
            job.usage_usd = Decimal(str(info.usage_usd))
        job.dataset_id = info.dataset_id or job.dataset_id
        items, fetch_error = [], None
        if job.dataset_id:
            try:
                items = list(self.api.dataset_items(job.dataset_id, max_items=self.lim.max_records_per_actor))
            except (ApifyHTTPError, ApifyContractError) as e:
                fetch_error = f"dataset retrieval failed: {e}"
        job.records_retrieved = len(items)
        auth = self.authorised.get(job.id)
        mismatch = auth and CP.check_run_billing((info.raw or {}).get("platformUsageBillingModel"),
                                                 auth.cost_responsibility)
        if mismatch:
            self.halt = "policy"
            job.failure_reason = (job.failure_reason + "; " if job.failure_reason else "") + mismatch
        if items:
            on_items(job, items)
        job.finished_at = self.clock()
        if info.status == "SUCCEEDED" and not fetch_error:
            job.status = "succeeded"
            return False
        reason = fetch_error or f"Apify run {info.status}" + (f": {info.status_message}" if info.status_message else "")
        if items:
            job.status, job.failure_reason = "partial", reason
            return False
        if info.status == "FAILED" and job.attempts < self.lim.max_job_attempts and not self.halt and not fetch_error:
            job.status, job.failure_reason = "planned", f"retrying after: {reason}"
            return True
        job.status, job.failure_reason = "failed", reason
        return False

    # ---------------------------------------------------------------- dataset handling
    def _hits_into(self, sink: list):
        def on_items(job, items):
            adapter = AD.HIT_ADAPTERS[self.registry[job.source_kind].adapter]
            ok = bad = 0
            for it in items:
                try:
                    sink.extend(adapter(it, {}))
                    ok += 1
                except AD.Rejected:
                    bad += 1
            job.records_accepted, job.records_rejected = ok, bad
        return on_items

    def _reviews_into(self, product: Optional[str], competitor: Optional[str], source_url: Optional[str],
                      require_match: bool):
        def on_items(job, items):
            spec = self.registry[job.source_kind]
            adapter = AD.REVIEW_ADAPTERS[spec.adapter]
            reviews, rejected = [], 0
            for it in items:
                try:
                    reviews.extend(adapter(it, {"source_url": source_url}))
                except AD.Rejected:
                    rejected += 1
                except Exception:            # an unexpected shape never aborts the collection
                    rejected += 1
            self._ingest(job, spec, reviews, rejected, product, competitor, require_match)
        return on_items

    def _ingest(self, job, spec, reviews: list[AD.Review], rejected: int, product, competitor, require_match) -> None:
        co = self.company
        batch = PL.start_batch(self.db, co, f"apify:{spec.key}", "api", created_by=self.run.created_by, clock=self.clock)
        by_ext: dict[str, AD.Review] = {}
        raws = []
        for r in reviews:
            ext = f"{r.platform}:{r.source_review_id}" if r.source_review_id else "sha:" + hashlib.sha256(
                f"{r.platform}|{r.source_url}|{r.title}|{r.text}".encode()).hexdigest()
            by_ext[ext[:300]] = r
            raws.append(PL.RawItem(platform=r.platform, item_type=r.item_type, external_id=ext, url=r.review_url,
                                   title=r.title, text=r.text, author=r.author, published_at=r.review_date,
                                   parent_external_id=r.parent_id, thread_external_id=r.thread_id))
        res = PL.ingest(self.db, co, batch, raws, discovered_via=f"apify:{spec.key}", require_match=require_match,
                        clock=self.clock)
        b = PL.finish_batch(self.db, res, clock=self.clock)
        job.batch_id = b.id
        ws = co.workspace_id

        def pseudo(v: str) -> str:
            return "anon:" + (PL.author_key(ws, spec.platform, v) or "")[:16]

        for it in self.db.query(CIItem).filter(CIItem.batch_id == b.id):
            r = by_ext.get(it.external_id)
            if r is None:
                continue
            self.db.add(CIReviewMeta(
                item_id=it.id, workspace_id=ws, run_id=self.run.id, job_id=job.id, platform=r.platform,
                source_url=(r.source_url or None) and str(r.source_url)[:2000], source_review_id=r.source_review_id,
                brand=None if competitor else self.run.brand, product=product, competitor=competitor, rating=r.rating,
                rating_scale=r.rating_scale, actor_id=spec.actor_id, actor_run_id=job.actor_run_id,
                dataset_id=job.dataset_id, collection_method=self.method,
                verification_status="unverified" if self.method == "apify_live" else "synthetic",
                raw=AD.redact_raw(r.raw, pseudo), created_at=self.clock()))
        job.records_accepted = b.collected
        job.duplicates = b.duplicates
        job.records_rejected = rejected + b.rejected + b.unmatched
        if b.unmatched:
            job.failure_reason = (job.failure_reason + "; " if job.failure_reason else "") + \
                f"{b.unmatched} record(s) did not mention the brand, products or competitors and were not kept"
        self.db.commit()

    # ---------------------------------------------------------------- stages
    def execute(self) -> CIDiscoveryRun:
        run, inp = self.run, self.run.inputs
        try:
            self._set(status="discovering", stage="search_and_website")
            hits: list[AD.Hit] = []
            disc_jobs = []
            if self.registry.get("google_search") and self.registry["google_search"].enabled:
                qs = DS.search_queries(inp["brand"], inp["products"], inp["competitors"], inp["geography"])
                j = self._job("discovery", "google_search", "web_search", target=inp["brand"], query=" | ".join(qs))
                disc_jobs.append((j, {"queries": qs, "country": inp["geography"]}, self._hits_into(hits)))
            if inp.get("website") and self.registry.get("website_crawler") and self.registry["website_crawler"].enabled:
                site = inp["website"] if "//" in inp["website"] else "https://" + inp["website"]
                j = self._job("discovery", "website_crawler", "website", target=site)
                disc_jobs.append((j, {"url": site, "max_items": self.registry["website_crawler"].max_items},
                                  self._hits_into(hits)))
            self._run_jobs(disc_jobs)
            found = DS.discover(inp, hits)
            ig = next((p for p in found.social_profiles if p["platform"] == "instagram"), None)
            if ig and not self.halt and self.registry.get("instagram_posts") and self.registry["instagram_posts"].enabled:
                self._set(stage="instagram_posts")
                post_hits: list[AD.Hit] = []
                j = self._job("discovery", "instagram_posts", "instagram", target=ig["url"])
                self._run_jobs([(j, {"url": ig["url"], "max_items": self.lim.max_instagram_posts}, self._hits_into(post_hits))])
                found = DS.discover(inp, hits + post_hits)
            self._set(discovered=found.as_dict(), stage="planning")
            add_terms(self.db, self.company, [("product", p["name"]) for p in found.products if p["status"] == "confirmed"])
            plan = DS.plan(found, inp, self.registry, self.unsupported, self.lim)
            self._set(status="collecting", stage="collection")
            todo = []
            for p in plan:
                if p.unavailable_reason:
                    self._job("collection", p.source_kind, p.platform, target=p.target, competitor=p.competitor,
                              query=p.query, status=p.blocked_status, reason=p.unavailable_reason)
                    continue
                params = dict(p.params)
                if p.source_kind == "instagram_comments":
                    posts = [x["url"] for x in found.instagram_posts][:self.lim.max_instagram_posts]
                    if not posts:
                        self._job("collection", p.source_kind, p.platform, target=p.target, status="not_found",
                                  reason="no public posts found on the brand's Instagram profile")
                        continue
                    params["urls"] = posts
                src_url = params.get("url") or (params.get("urls") or [None])[0]
                product = p.target if p.platform == "amazon" and not p.competitor else None
                j = self._job("collection", p.source_kind, p.platform, target=p.target, competitor=p.competitor,
                              query=p.query)
                todo.append((j, params, self._reviews_into(product, p.competitor, src_url, p.require_match)))
            self.db.commit()
            self._run_jobs(todo)
            if self.halt == "cancelled":
                self._set(status="cancelled", stage=None, finished_at=self.clock())
                return run
            self._set(status="analysing", stage="analysis")
            analysed = AN.analyse_pending(self.db, self.company, clock=self.clock)
            self._finalise(analysed)
        except ApifyConfigError as e:
            self._set(status="blocked_config", error=str(e), finished_at=self.clock())
        except Exception as e:  # noqa: BLE001 - recorded on the run, never swallowed silently
            logger.exception("consumer discovery run %s failed", run.public_id)
            self.db.rollback()
            self._set(status="failed", error=f"{type(e).__name__}: {e}"[:2000], finished_at=self.clock())
        return run

    def _finalise(self, analysed: dict) -> None:
        jobs = self.db.query(CICollectionJob).filter_by(run_id=self.run.id).all()
        coll = [j for j in jobs if j.phase == "collection"]
        by = {s: sum(1 for j in coll if j.status == s) for s in CV.JOB_STATUSES if s not in ("planned", "running")}
        accepted = sum(j.records_accepted for j in coll)
        failed_any = by["failed"] or by["blocked_budget"] or any(j.status == "failed" for j in jobs if j.phase == "discovery")
        if self.halt == "policy":
            status, err = "failed", "Stopped by the collection policy: an Actor run was billed differently from its approval"
        elif self.halt == "auth":
            status, err = "failed", ("Apify authentication failed (check the credential the HTTPS proxy injects)"
                                     if getattr(self.api, "auth_mode", "token") == "proxy"
                                     else "Apify authentication failed (check APIFY_API_TOKEN)")
        elif accepted == 0:
            blocked = by["blocked_policy"] + by["blocked_budget"]
            status, err = ("failed", "No consumer records were collected") if (by["failed"] or by["blocked_budget"]) \
                else ("partial", "No consumer records were collected" + (
                    f": {blocked} source(s) were blocked by the collection policy (not a technical failure)"
                    if blocked else " from the available sources"))
        else:
            status, err = ("partial" if failed_any or by["partial"] else "succeeded"), None
        self._set(status=status, error=err, stage=None, finished_at=self.clock(),
                  summary={"jobs": by, "coverage": CV.counts(j.status for j in coll), "records_accepted": accepted,
                           "policy": {"version": CP.POLICY_VERSION,
                                      "blocked_by_policy": sum(1 for j in jobs if j.status in (
                                          "blocked_policy", "blocked_budget")
                                          and (j.failure_reason or "").startswith("blocked by the collection policy")),
                                      "authorisations": [{"job": j.public_id, "source_kind": j.source_kind,
                                                          "approval_ref": self.authorised[j.id].approval_ref,
                                                          "max_items": self.authorised[j.id].max_items,
                                                          "max_charge_usd": str(self.authorised[j.id].max_charge_usd),
                                                          "cost_responsibility":
                                                              self.authorised[j.id].cost_responsibility}
                                                         for j in jobs if j.id in self.authorised]},
                           "records_retrieved": sum(j.records_retrieved for j in coll),
                           "duplicates": sum(j.duplicates for j in coll),
                           "rejected": sum(j.records_rejected for j in coll), "analysis": analysed,
                           "spend_usd": str(self.run.spend_usd), "mode": self.run.mode})


def claim(db, run_public_id: str) -> bool:
    """Atomically move a queued run to 'discovering'. Exactly one caller can claim a run, so its reserved
    approvals are used by one execution only, even if the run is submitted twice."""
    n = db.query(CIDiscoveryRun).filter(CIDiscoveryRun.public_id == run_public_id,
                                        CIDiscoveryRun.status == "queued").update(
        {CIDiscoveryRun.status: "discovering", CIDiscoveryRun.updated_at: utcnow()}, synchronize_session=False)
    db.commit()
    return n == 1


def execute(db, run_public_id: str, api_factory: Callable[[CIDiscoveryRun], ApifyApi], **kw) -> CIDiscoveryRun:
    run = db.query(CIDiscoveryRun).filter_by(public_id=run_public_id).one()
    if run.status != "queued" or not claim(db, run_public_id):
        db.refresh(run)
        return run
    db.refresh(run)
    try:
        api = api_factory(run)
    except ApifyConfigError as e:
        run.status, run.error, run.finished_at = "blocked_config", str(e), utcnow()
        db.commit()
        return run
    return Executor(db, run, api, **kw).execute()
