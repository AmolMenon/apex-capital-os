"""M12: the deployment preflight lists every problem at once and never prints a value. Offline; synthetic values."""
from __future__ import annotations

import os

from scripts import preflight_deploy as P

SECRET = "synthetic-jwt-secret-value-0123456789abcdef"
GOOD = {"APP_ENV": "staging", "DATABASE_URL": "postgresql://u:synthetic-db-password@db.example:5432/apex",
        "ENABLE_AUTH": "True", "ENABLE_WORKSPACES": "True", "CORS_ORIGINS": "https://app.fund.example",
        "JWT_SECRET_KEY": SECRET, "REGISTRATION_MODE": "domain", "REGISTRATION_ALLOWED_DOMAINS": "fund.example",
        "APEX_LLM_MODE": "live", "BUDGET_DEFAULT_MONTHLY_COST_USD": "50", "ANTHROPIC_API_KEY": "sk-synthetic-key",
        "LLM_PRICES_JSON": '{"anthropic:claude-sonnet-5-5": {"input_per_mtok": 3, "output_per_mtok": 15}}'}


def _by(items):
    return {i.name: i.status for i in items}


def test_a_complete_staging_configuration_has_no_blocking_items():
    items = P.checks(dict(GOOD), "staging")
    assert [i for i in items if i.status == "BLOCK"] == []
    st = _by(items)
    assert st["start-up validation"] == "PASS" and st["model gateway"] == "PASS"
    assert st["STORAGE_BACKEND"] == "WARN" and st["DB_ROLE_ENFORCEMENT"] == "WARN"     # owner decisions, listed


def test_every_problem_is_listed_at_once():
    bad = {**GOOD, "CORS_ORIGINS": "*", "JWT_SECRET_KEY": "change_me", "REGISTRATION_MODE": "open",
           "BUDGET_DEFAULT_MONTHLY_COST_USD": "", "DATABASE_URL": "sqlite:///./x.db", "STORAGE_BACKEND": "local",
           "CI_LIVE_COLLECTION": "enabled"}
    blocked = {i.name for i in P.checks(bad, "staging") if i.status == "BLOCK"}
    assert {"CORS_ORIGINS", "JWT_SECRET_KEY", "REGISTRATION_MODE", "BUDGET_DEFAULT_MONTHLY_COST_USD", "DATABASE_URL",
            "STORAGE_BACKEND", "CI_LIVE_COLLECTION", "start-up validation"} <= blocked


def test_the_process_environment_does_not_leak_into_the_check_and_is_restored(monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "open")          # would fail if Settings read the real environment
    before = dict(os.environ)
    items = P.checks(dict(GOOD), "staging")
    assert _by(items)["start-up validation"] == "PASS"
    assert dict(os.environ) == before


def test_no_value_is_ever_printed(tmp_path, capsys):
    f = tmp_path / "staging.env"
    f.write_text("\n".join(f"{k}={v!r}" if k == "LLM_PRICES_JSON" else f"{k}={v}" for k, v in GOOD.items()))
    P.main(["--app-env", "staging", "--env-file", str(f), "--no-blueprint"])
    out = capsys.readouterr().out
    for v in (SECRET, "synthetic-db-password", "sk-synthetic-key", "fund.example"):
        assert v not in out
    assert "READY for staging" in out
