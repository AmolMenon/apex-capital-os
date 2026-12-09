"""Local-only agent worker that uses the rule-based LLM stand-in instead of a live provider.

For the local synthetic-data pilot only. The normal worker (`python -m agent_runtime.worker`)
builds the live LLM gateway; without a provider key every diligence run fails closed with
LLM_NOT_CONFIGURED. This worker processes the same durable jobs (document extraction and
diligence runs) with the deterministic stand-in used by the test suite and the pilot demo
(`tests.support.diligence_fakes`). It makes no LLM, Apify or other external call.

Refuses to start unless every one of these holds:
  * APP_ENV=development
  * DATABASE_URL points at localhost / 127.0.0.1 / ::1, and its name does not contain 'eval'
    (a live-model evaluation database must never be served by the stand-in)
  * STORAGE_BACKEND is not s3
  * no LLM provider key, no APIFY_TOKEN and no APIFY_AUTH_MODE=proxy in the environment (so nothing live can be reached)

Output is produced by a rule-based stand-in tuned to the synthetic Brightleaf data room.
It demonstrates the workflow mechanics, not model judgement. Never use it on real documents.

    cd backend && python -m scripts.local_mock_worker
"""
from __future__ import annotations

import logging
import os
import sys
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}
LIVE_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "APIFY_TOKEN", "APIFY_API_TOKEN")
AUTH_MODE_KEY = "APIFY_AUTH_MODE"
STANDIN_TAG = "rulebased-standin"     # ends this worker's id, so its jobs are never mistaken for a model's


def refusal(settings) -> str | None:
    if settings.APP_ENV != "development":
        return "APP_ENV must be 'development'"
    host = urlparse(settings.DATABASE_URL).hostname or ""
    if host not in LOCAL_HOSTS:
        return "DATABASE_URL must point at a local database"
    if "eval" in (urlparse(settings.DATABASE_URL).path or "").lower():
        # a live-model evaluation database: rule-based output there would be scored as the model's
        return "DATABASE_URL names a live-model evaluation database; the stand-in must never serve it"
    if settings.STORAGE_BACKEND == "s3":
        return "STORAGE_BACKEND must not be s3"
    present = [k for k in LIVE_KEYS if os.environ.get(k) or getattr(settings, k, None)]
    if present:
        return "unset live credentials before using the mock worker: " + ", ".join(present)
    if (os.environ.get(AUTH_MODE_KEY) or "").strip().lower() == "proxy":
        # Proxy mode is a credential path too: an HTTPS proxy injects the Apify credential.
        return f"unset {AUTH_MODE_KEY}=proxy before using the mock worker (it lets a proxy supply Apify credentials)"
    return None


def main() -> int:  # pragma: no cover - long-running process
    from core.config import settings

    logging.basicConfig(level=logging.INFO)
    reason = refusal(settings)
    if reason:
        print(f"local_mock_worker refused to start: {reason}", file=sys.stderr)
        return 2

    from agent_runtime.worker import Worker, WorkerProcess
    from db.database import SessionLocal
    from tests.support.diligence_fakes import analyst_gateway

    from agent_runtime.worker import tagged_worker_id

    gateway, _ = analyst_gateway()
    worker = Worker(SessionLocal, gateway, worker_id=tagged_worker_id(STANDIN_TAG),
                    lease_seconds=settings.WORKER_LEASE_SECONDS)
    process = WorkerProcess(worker, settings.WORKER_POLL_SECONDS)
    process.install_signal_handlers()
    logging.getLogger("apex.agent_runtime").warning(
        "LOCAL MOCK WORKER %s: rule-based LLM stand-in, synthetic data only, no external calls", worker.worker_id)
    return process.run()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
