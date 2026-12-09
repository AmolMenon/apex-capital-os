"""The local mock worker (scripts/local_mock_worker.py) refuses to start whenever anything live could be reached:
a non-development environment, a non-local database, S3 storage, or any model or Apify credential, including
APIFY_API_TOKEN, the name the Apify discovery client reads. Pure: no database, no network."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts.local_mock_worker import AUTH_MODE_KEY, LIVE_KEYS, refusal

LOCAL = dict(APP_ENV="development", DATABASE_URL="postgresql://me@127.0.0.1:5432/apex_dev", STORAGE_BACKEND="local")


@pytest.fixture(autouse=True)
def _no_live_env(monkeypatch):
    for k in (*LIVE_KEYS, AUTH_MODE_KEY):
        monkeypatch.delenv(k, raising=False)


def test_local_settings_are_accepted():
    assert refusal(SimpleNamespace(**LOCAL)) is None


@pytest.mark.parametrize("change, reason", [
    ({"APP_ENV": "production"}, "APP_ENV"),
    ({"DATABASE_URL": "postgresql://u@db.example.com/apex"}, "local database"),
    ({"STORAGE_BACKEND": "s3"}, "s3"),
    ({"DATABASE_URL": "postgresql://me@127.0.0.1:5433/apex_eval_live"}, "evaluation database"),
])
def test_unsafe_settings_are_refused(change, reason):
    assert reason in (refusal(SimpleNamespace(**{**LOCAL, **change})) or "")


@pytest.mark.parametrize("key", ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "APIFY_TOKEN",
                                 "APIFY_API_TOKEN"])
def test_any_live_credential_is_refused(monkeypatch, key):
    monkeypatch.setenv(key, "x")
    assert key in (refusal(SimpleNamespace(**LOCAL)) or "")


def test_apify_proxy_auth_mode_is_refused(monkeypatch):
    """Proxy mode lets an HTTPS proxy inject the Apify credential, so it is as live as a token."""
    monkeypatch.setenv(AUTH_MODE_KEY, "proxy")
    assert AUTH_MODE_KEY in (refusal(SimpleNamespace(**LOCAL)) or "")
    monkeypatch.setenv(AUTH_MODE_KEY, "token")
    assert refusal(SimpleNamespace(**LOCAL)) is None
