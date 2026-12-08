"""Stage 5: consumer intelligence validation through the real collection pipeline with the mock Apify transport
(no network, no live collection, no cost). See tests/evaluation/ci_validation.py.

CI_VALIDATION_OUT=<dir> writes ci_validation.json and ci_validation.md. CI_VALIDATION_ALLOW_FAIL=1 records results
without failing (used to capture the before-fix baseline)."""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path

from tests.conftest import TestingSessionLocal
from tests.evaluation import ci_validation as V
from tests.test_diligence_workflow import make_tenant

_SESSIONS: list = []


def _close_sessions():
    while _SESSIONS:
        _SESSIONS.pop().close()     # an open transaction would block the database fixture's TRUNCATE at teardown


def test_consumer_intelligence_validation(clean_db, monkeypatch):
    monkeypatch.delenv("APIFY_AUTH_MODE", raising=False)      # these cases exercise token mode
    n = itertools.count(1)

    def session():
        s = TestingSessionLocal()
        _SESSIONS.append(s)
        return s

    def tenant():
        s = TestingSessionLocal()
        t = make_tenant(s, f"civ{next(n)}")
        s.commit()
        s.close()
        return t

    try:
        sc = V.evaluate(V.Ctx(session, tenant))
    finally:
        _close_sessions()
    out = os.environ.get("CI_VALIDATION_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        Path(out, "ci_validation.json").write_text(json.dumps(sc, indent=1, default=str))
        Path(out, "ci_validation.md").write_text(V.render(sc))
    if os.environ.get("CI_VALIDATION_ALLOW_FAIL") != "1":
        failed = [(c["id"], c["observed"]) for c in sc["cases"] if not c["passed"] and not c["known_limitation"]]
        assert not failed, failed
