"""Execute discovery runs off the request thread (local-first: an in-process worker pool).

Collection is network-bound and independent of the LLM worker (whose local mock variant refuses to
start when an Apify token is present), so runs execute in a small thread pool inside the API process.
A run interrupted by a restart stays in its last status; re-run it (incremental: duplicates are linked).
In APP_ENV=test runs execute inline so tests are deterministic.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery.apify_api import ApifyApi
from consumer_intel.discovery.mock_apify import FakeApifyTransport, synthetic_scenario
from core.config import settings

logger = logging.getLogger("apex.consumer_discovery")
_POOL: Optional[ThreadPoolExecutor] = None
MOCK_TOKEN = "synthetic-mock-transport"


def api_for(run) -> ApifyApi:
    if run.mode == "live":
        return ApifyApi()                               # reads APIFY_API_TOKEN; raises ApifyConfigError if absent
    if settings.APP_ENV not in ("development", "test"):     # defence in depth: create_run already refuses
        raise RuntimeError("mock collection is only available in development and test")
    inp = run.inputs
    scripts = synthetic_scenario(inp["brand"], inp.get("products") or [], inp.get("competitors") or [],
                                 inp.get("website"), inp.get("geography") or "IN")
    return ApifyApi(MOCK_TOKEN, transport=FakeApifyTransport(scripts, token=MOCK_TOKEN), sleep=lambda s: None)


def _execute(run_public_id: str) -> None:
    from db.database import SessionLocal

    db = SessionLocal()
    try:
        run = OR.execute(db, run_public_id, api_for, poll_s=0 if _is_mock(db, run_public_id) else OR.POLL_S)
        logger.info("consumer discovery run %s finished: %s", run_public_id, run.status)
    except Exception:  # pragma: no cover - recorded by the orchestrator; logged here as a last resort
        logger.exception("consumer discovery run %s crashed", run_public_id)
    finally:
        db.close()


def _is_mock(db, run_public_id: str) -> bool:
    from db.models import CIDiscoveryRun

    r = db.query(CIDiscoveryRun.mode).filter_by(public_id=run_public_id).first()
    return bool(r and r[0] == "mock")


def submit(run_public_id: str) -> None:
    global _POOL
    if settings.APP_ENV == "test":
        _execute(run_public_id)
        return
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="consumer-discovery")
    _POOL.submit(_execute, run_public_id)
