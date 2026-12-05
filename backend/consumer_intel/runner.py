"""Collection runner (standalone; not the decision-scoped agent-job runtime).

run_subscription() executes one approved subscription through its connector and the
common pipeline. run_due() picks active subscriptions whose next_run_at has passed
(FOR UPDATE SKIP LOCKED, so several workers never run the same subscription).

Network reach is decided here, never by a connector:
* catalog official hosts for the source;
* config URLs (api_base, token_url, feed_url, instance) only when they are loopback
  (synthetic mocks) or, for RSS / Mastodon / Talkwalker feeds, an APPROVED allowlist
  domain of the same workspace;
* allowlisted_web: only the approved allowlist entry named by config.allowlist_id.
Secrets: secret_ref must name an environment variable CI_SECRET_<NAME>; it is read only
for approved/active subscriptions and never stored, logged or returned.
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import timedelta
from typing import Callable
from urllib.parse import urlsplit

from agent_runtime.common import utcnow
from consumer_intel import catalog
from consumer_intel.connectors.base import CollectContext
from consumer_intel.connectors.registry import CONNECTORS, connector_for
from consumer_intel.fetcher import AccessFailed, PoliteFetcher, PolicyBlocked, Scope, dev_environment, is_loopback
from consumer_intel.health import record_health
from consumer_intel.pipeline import IngestionRefused, finish_batch, ingest, start_batch
from db.models import CIAllowlistEntry, CICompany, CIEvent, CISubscription

logger = logging.getLogger("apex.consumer_intel")
SECRET_REF = re.compile(r"^CI_SECRET_[A-Z0-9_]{1,80}$")
RUNNABLE = ("approved", "active")
# Sources whose subscription is already specific to the company (its own alert query or
# its own channels): items are kept even without a term match. Search-style sources
# must match a company term.
SUBSCRIPTION_SCOPED = {"google_alerts", "talkwalker_alerts", "f5bot", "social_searcher", "meta_graph_owned",
                       "google_business_profile_owned", "google_play_developer_owned", "apple_app_store_reviews"}
URL_KEYS = ("api_base", "token_url", "feed_url", "instance")
ALLOWLIST_HOSTED = {"rss_feed", "mastodon_api", "talkwalker_alerts"}
MIN_INTERVAL_FLOOR_S = 1.0


class RunRefused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def resolve_secret(sub: CISubscription):
    if sub.source_id == "apify_actor":
        if sub.secret_ref:
            raise PolicyBlocked("invalid_secret_ref")        # the Apify token is deployment-level only
        if sub.status not in RUNNABLE:
            raise PolicyBlocked("subscription_not_approved")
        from consumer_intel.apify.credentials import read_token

        return read_token()                                  # opaque; never logged or stored
    if not sub.secret_ref:
        return None
    if not SECRET_REF.match(sub.secret_ref):
        raise PolicyBlocked("invalid_secret_ref")
    if sub.status not in RUNNABLE:
        raise PolicyBlocked("subscription_not_approved")
    value = os.environ.get(sub.secret_ref)
    if not value:
        raise PolicyBlocked("secret_not_configured")
    return value


def approved_domains(db, workspace_id: int) -> set[str]:
    return {d.lower() for (d,) in db.query(CIAllowlistEntry.domain).filter_by(workspace_id=workspace_id,
                                                                                status="approved")}


def _last_event_actor(db, sub: CISubscription, action: str):
    for e in (db.query(CIEvent).filter_by(workspace_id=sub.workspace_id, action=action)
              .order_by(CIEvent.id.desc()).limit(500)):
        if (e.detail or {}).get("subscription") == sub.public_id:
            return e.actor
    return None


def build_scope(db, sub: CISubscription) -> tuple[Scope, dict]:
    src = catalog.source(sub.source_id)
    config = dict(sub.config or {})
    hosts = set(src.api_hosts)
    allowed_domains = approved_domains(db, sub.workspace_id)
    allowlisted, obey_robots = set(), False
    for key in URL_KEYS:
        if not config.get(key):
            continue
        p = urlsplit(str(config[key]))
        if p.scheme not in ("http", "https") or not p.hostname:
            raise PolicyBlocked("invalid_config_url")
        host = p.netloc.lower()
        if is_loopback(p.hostname):
            if not dev_environment():                 # mocks only: never in staging/production
                raise PolicyBlocked("internal_destination")
            hosts.add(host)
        elif host in hosts or p.hostname in hosts:
            pass
        elif sub.source_id in ALLOWLIST_HOSTED and (p.hostname or "").lower() in allowed_domains:
            allowlisted.add(host)
            obey_robots = sub.source_id == "rss_feed"
        else:
            raise PolicyBlocked("config_host_not_allowed")
    if sub.source_id == "apify_actor":
        from consumer_intel.apify.ledger import total_budget
        from consumer_intel.apify.policy import validate_actor
        from db.models import CIApifyActor

        a = db.query(CIApifyActor).filter_by(public_id=str(config.get("actor_entry_id")),
                                             workspace_id=sub.workspace_id).first()
        if a is None or a.status != "approved":
            raise PolicyBlocked("apify_actor_not_approved")
        # two-person rule, re-checked at run time (not only when the approval was recorded)
        if a.approved_by is None or a.approved_at is None or a.approved_by == a.created_by:
            raise PolicyBlocked("apify_actor_two_person_approval_missing")
        requester = _last_event_actor(db, sub, "activation_requested")
        if sub.approved_by is None or requester is None or requester == f"user:{sub.approved_by}":
            raise PolicyBlocked("subscription_two_person_approval_missing")
        actor = {c.name: getattr(a, c.name) for c in CIApifyActor.__table__.columns}
        try:                       # re-validated at run time: allowlist or policy may have changed
            validate_actor(actor, allowed_domains, total_budget())
        except Exception as exc:   # noqa: BLE001
            raise PolicyBlocked("apify_actor_no_longer_valid:" + getattr(exc, "code", "invalid"))
        config["_apify"] = {"actor": actor}
        config["_discovered_via"] = f"apify:{a.actor_id}@{a.build}"
    if sub.source_id == "allowlisted_web":
        entry = db.query(CIAllowlistEntry).filter_by(public_id=config.get("allowlist_id"),
                                                     workspace_id=sub.workspace_id).first()
        if entry is None or entry.status != "approved":
            raise PolicyBlocked("allowlist_not_approved")
        allowlisted.add(entry.domain.lower())
        obey_robots = True
        config["allowlist"] = {"domain": entry.domain, "status": entry.status, "extraction": entry.extraction,
                               "render_js": entry.render_js, "crawl_delay_s": entry.crawl_delay_s,
                               "max_pages": entry.max_pages}
        interval = entry.crawl_delay_s
    else:
        interval = float(config.get("min_interval_s", 1.0))
    all_hosts = hosts | allowlisted
    loopback_only = bool(all_hosts) and all(is_loopback(urlsplit("//" + h).hostname or "") for h in all_hosts)
    floor = 0.0 if loopback_only else MIN_INTERVAL_FLOOR_S      # synthetic mocks may run fast
    return Scope(api_hosts=tuple(sorted(hosts)), allowlisted_hosts=tuple(sorted(allowlisted)),
                 obey_robots=obey_robots, min_interval_s=max(float(interval), floor)), config


def run_subscription(db_factory: Callable, subscription_id: int, *, actor: str = "scheduler",
                     sleep: Callable[[float], None] = time.sleep, clock=utcnow, max_items: int = 5000) -> dict:
    db = db_factory()
    try:
        sub = db.get(CISubscription, subscription_id)
        if sub is None:
            raise RunRefused("not_found")
        if sub.status not in RUNNABLE:
            raise RunRefused("subscription_not_approved")
        src = catalog.source(sub.source_id)
        if sub.mode != "automated" or not src.automated or sub.source_id not in CONNECTORS:
            raise RunRefused("no_automated_connector")
        company = db.get(CICompany, sub.company_id)
        try:
            batch = start_batch(db, company, sub.source_id, src.ingestion[0], subscription_id=sub.id, clock=clock)
        except IngestionRefused as exc:
            raise RunRefused(exc.code)
        ctx = None
        items, error_code, health_status = [], None, "healthy"
        try:
            scope, config = build_scope(db, sub)
            fetcher = PoliteFetcher(db_factory, scope, sleep=sleep, clock=clock)
            if sub.source_id == "apify_actor":
                from consumer_intel.apify.ledger import ApifyLedger

                config["_apify"]["ledger"] = ApifyLedger(db_factory, workspace_id=sub.workspace_id,
                                                         subscription_id=sub.id, actor=config["_apify"]["actor"],
                                                         clock=clock)
            ctx = CollectContext(fetcher, config, resolve_secret(sub), max_items=max_items)
            for it in connector_for(sub.source_id).collect(ctx):
                items.append(it)
                if len(items) >= max_items:
                    ctx.gap("max_items_reached")
                    break
        except PolicyBlocked as exc:
            error_code, health_status = exc.code, "blocked_policy"
        except AccessFailed as exc:
            error_code = exc.code
            health_status = "blocked_access" if exc.status in (401, 403) else "broken"
        except Exception as exc:  # noqa: BLE001 - unexpected payload shape = contract violation
            error_code, health_status = "contract_violation", "broken"
            logger.warning("ci contract violation source=%s sub=%s type=%s", sub.source_id, sub.public_id,
                           type(exc).__name__)
        result = ingest(db, company, batch, items,
                        discovered_via=(ctx.config.get("_discovered_via") if ctx else None) or sub.source_id,
                        require_match=sub.source_id not in SUBSCRIPTION_SCOPED, clock=clock)
        gaps = dict(ctx.gaps) if ctx else {}
        if error_code:
            batch.failed += 1
            status = "blocked" if health_status == "blocked_policy" and not batch.collected else None
            finish_batch(db, result, status=status or ("partial" if batch.collected else "failed"),
                         error_code=error_code, clock=clock)
        else:
            finish_batch(db, result, clock=clock)
            if gaps and health_status == "healthy":
                health_status = "degraded" if any(k.endswith(("_truncated", "_not_fetched", "_reached",
                                                              "quota_exhausted")) for k in gaps) else "healthy"
        record_health(db, sub, "run", health_status,
                      {"batch": batch.public_id, "error": error_code, "gaps": gaps,
                       "requests": len(ctx.fetcher.requests_made) if ctx else 0, "units": ctx.units if ctx else 0,
                       "discovered": batch.discovered, "collected": batch.collected}, clock=clock)
        now = clock()
        sub.last_run_at = now
        if sub.interval_minutes:
            sub.next_run_at = now + timedelta(minutes=sub.interval_minutes)
        db.add(CIEvent(workspace_id=sub.workspace_id, company_id=sub.company_id, actor=actor, action="run",
                       detail={"subscription": sub.public_id, "batch": batch.public_id, "status": batch.status,
                               "error": error_code}, created_at=now))
        db.commit()
        return {"batch": batch.public_id, "status": batch.status, "error": error_code, "health": health_status,
                "collected": batch.collected, "discovered": batch.discovered, "gaps": gaps}
    finally:
        db.close()


def run_due(db_factory: Callable, *, limit: int = 10, clock=utcnow, sleep=time.sleep) -> list[dict]:
    db = db_factory()
    try:
        now = clock()
        ids = [s.id for s in db.query(CISubscription).filter(
            CISubscription.status == "active", CISubscription.mode == "automated",
            CISubscription.next_run_at.isnot(None), CISubscription.next_run_at <= now)
            .order_by(CISubscription.next_run_at).with_for_update(skip_locked=True).limit(limit)]
        # claim: push next_run_at forward so a concurrent worker skips them once we commit
        for s in db.query(CISubscription).filter(CISubscription.id.in_(ids)):
            s.next_run_at = now + timedelta(minutes=max(s.interval_minutes or 60, 5))
        db.commit()
    finally:
        db.close()
    results = []
    for i in ids:
        try:
            results.append(run_subscription(db_factory, i, sleep=sleep, clock=clock))
        except RunRefused as exc:            # one refusal never stops the other subscriptions
            results.append({"subscription_id": i, "refused": exc.code})
    return results
