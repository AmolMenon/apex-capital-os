"""Deployment preflight (M12): check a staging or production configuration before a deploy.

Offline: it connects to nothing (no database, no model provider, no storage), and it never prints a value, only
whether each setting is acceptable. It reports every problem at once, unlike the API's start-up validation, which
stops at the first. Exit code 0 means no BLOCK items.

    # the values the service will get, from an env file kept outside the repository
    python -m scripts.preflight_deploy --env-file /secure/apex-staging.env --app-env staging
    # or from the current environment
    python -m scripts.preflight_deploy --app-env production

Statuses:
- BLOCK: the API or worker would refuse to start, or a control would be off;
- WARN: allowed, but a decision the owner should confirm;
- PASS / INFO.
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEAK_JWT = ("change_me", "dev_secret_key_change_in_prod")


@dataclass
class Item:
    status: str
    name: str
    detail: str


def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k] = v
    return out


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def checks(env: dict[str, str], app_env: str) -> list[Item]:
    """Independent checks over raw values (so that every problem is listed), then the real Settings validation."""
    g = env.get
    out: list[Item] = []

    def add(status, name, detail):
        out.append(Item(status, name, detail))

    def need(ok, name, good, bad, warn=False):
        add("PASS" if ok else ("WARN" if warn else "BLOCK"), name, good if ok else bad)

    need(g("APP_ENV") == app_env, "APP_ENV", f"set to {app_env}", f"must be set to {app_env}")
    db = g("DATABASE_URL") or ""
    need(db.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")), "DATABASE_URL",
         "a PostgreSQL URL (value not shown)", "missing or not PostgreSQL (SQLite is for local use only)")
    need(_truthy(g("ENABLE_AUTH")), "ENABLE_AUTH", "on", "must be True")
    need(_truthy(g("ENABLE_WORKSPACES")), "ENABLE_WORKSPACES", "on", "must be True")
    cors = g("CORS_ORIGINS") or ""
    need(bool(cors) and cors != "*" and all(o.strip().startswith("https://") for o in cors.split(",")),
         "CORS_ORIGINS", "explicit https origin(s)", "must list the web app's https origin(s), not '*' or empty")
    jwt = g("JWT_SECRET_KEY") or ""
    need(len(jwt) >= 32 and jwt not in WEAK_JWT, "JWT_SECRET_KEY", "set, at least 32 characters (not shown)",
         "missing, a known default, or shorter than 32 characters")
    need((g("JWT_ALGORITHM") or "HS256") in ("HS256", "HS384", "HS512"), "JWT_ALGORITHM", "HMAC-SHA2",
         "must be HS256, HS384 or HS512")
    mode = g("REGISTRATION_MODE") or "open"
    if mode == "closed":
        add("PASS", "REGISTRATION_MODE", "closed: accounts are created by an operator")
    elif mode == "domain":
        need(bool((g("REGISTRATION_ALLOWED_DOMAINS") or "").strip()), "REGISTRATION_ALLOWED_DOMAINS",
             "set (domain list not shown)", "REGISTRATION_MODE=domain needs the firm's email domain(s)")
    else:
        add("BLOCK", "REGISTRATION_MODE", f"'{mode}' is refused in {app_env}; use 'domain' or 'closed'")
    llm_mode = g("APEX_LLM_MODE") or "test"
    need(llm_mode == "live", "APEX_LLM_MODE", "live", "must be 'live' (test providers are refused)")
    budget = _num(g("BUDGET_DEFAULT_MONTHLY_COST_USD"))
    need(budget is not None and budget > 0, "BUDGET_DEFAULT_MONTHLY_COST_USD", f"{budget} USD per workspace per month",
         "must be set above 0 (the default monthly model-cost cap per workspace)")
    storage = g("STORAGE_BACKEND") or "none"
    if storage == "s3":
        need(bool(g("S3_BUCKET")), "STORAGE_BACKEND", "s3 with a bucket", "s3 requires S3_BUCKET")
        ep = g("S3_ENDPOINT_URL")
        if ep:
            need(ep.startswith("https://"), "S3_ENDPOINT_URL", "https", "must use https")
        need(bool(g("S3_ACCESS_KEY_ID")) == bool(g("S3_SECRET_ACCESS_KEY")), "S3 credentials",
             "consistent (or an instance role)", "S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must be set together")
    elif storage == "local":
        add("BLOCK", "STORAGE_BACKEND", "local storage is for development/test only")
    else:
        add("WARN", "STORAGE_BACKEND", "none: originals are not kept and ingestion is synchronous. Durable object "
                                       "storage (docs/runbooks/object-storage.md) needs its own approval.")
    live_ci = g("CI_LIVE_COLLECTION") or "disabled"
    if live_ci == "enabled":
        need(bool(g("CI_LIVE_COLLECTION_APPROVED_AT")), "CI_LIVE_COLLECTION",
             "enabled with a recorded approval (confirm it is current)", "enabled without a recorded approval")
        hmac = g("CI_AUTHOR_HMAC_KEY") or ""
        need(len(hmac) >= 32 and not hmac.startswith("dev-only"), "CI_AUTHOR_HMAC_KEY", "set (not shown)",
             "live collection needs a unique key of at least 32 characters")
    else:
        add("PASS", "CI_LIVE_COLLECTION", "disabled (no web or legacy collection)")
    apify_total = _num(g("APIFY_TOTAL_BUDGET_USD")) or 0.0
    need(apify_total == 0 or bool(g("APIFY_BUDGET_APPROVED_AT")), "APIFY_TOTAL_BUDGET_USD",
         "0 (legacy connector blocked)" if apify_total == 0 else "set with a recorded approval",
         "above 0 without a recorded approval")
    add("INFO", "APIFY_API_TOKEN", "present (not shown)" if g("APIFY_API_TOKEN") else
        "absent: live consumer discovery cannot start")
    need(not _truthy(g("ENABLE_DEMO_CONNECTORS")), "ENABLE_DEMO_CONNECTORS", "off", "must be off outside development")
    add("INFO", "APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED",
        "on: deal data may be sent to the configured model provider (owner approval must be on record)"
        if _truthy(g("APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED")) else "off: no deal data leaves for a model provider")
    role = g("DB_ROLE_ENFORCEMENT") or "off"
    need(role == "enforce", "DB_ROLE_ENFORCEMENT", "enforce (the API runs as the restricted role)",
         "off: the API may run as the database owner until the Stage 1.0b cutover (docs/runbooks/stage-1.0b-setup.md)",
         warn=True)

    # the real start-up validation, exactly as the API runs it
    from pydantic import ValidationError

    from core.config import Settings
    saved = dict(os.environ)
    try:                                   # Settings also reads the process environment: show it exactly `env`
        os.environ.clear()
        os.environ.update({k: v for k, v in env.items() if isinstance(v, str)})
        s = Settings(_env_file=None)
        add("PASS", "start-up validation", "the API would accept this configuration")
    except ValidationError as e:
        s = None
        msgs = "; ".join(str(x.get("msg", "")).removeprefix("Value error, ") for x in e.errors())
        add("BLOCK", "start-up validation", msgs)
    finally:
        os.environ.clear()
        os.environ.update(saved)

    # model gateway readiness (offline)
    if s is not None and s.APEX_LLM_MODE == "live":
        from llm_gateway.readiness import check as llm_check
        r = llm_check(s)
        for b in r["blocking"]:
            add("BLOCK", "model gateway", b)
        if r["ready"]:
            add("PASS", "model gateway", "every purpose has a key and a price; budget, timeout and caps within limits")
    return out


def blueprint_checks() -> list[Item]:
    import subprocess

    out = []
    for mode, path in (("current", "render.yaml"), ("target", "deploy/render.cutover.yaml")):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_render_config.py"), "--mode", mode,
                            str(ROOT / path)], capture_output=True, text=True)
        out.append(Item("PASS" if r.returncode == 0 else "BLOCK", f"blueprint {path} ({mode})",
                        (r.stdout.strip().splitlines() or ["no output"])[-1][:200]))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app-env", choices=("staging", "production"), required=True)
    ap.add_argument("--env-file", type=Path, help="dotenv-style file with the service's values (keep it outside Git)")
    ap.add_argument("--no-blueprint", action="store_true", help="skip the Render blueprint lint")
    a = ap.parse_args(argv)
    env = dict(os.environ)
    if a.env_file:
        env = {**env, **read_env_file(a.env_file)}
    items = checks(env, a.app_env)
    if not a.no_blueprint:
        items += blueprint_checks()
    width = max(len(i.name) for i in items)
    for i in items:
        print(f"{i.status:5}  {i.name:<{width}}  {i.detail}")
    blocks = [i for i in items if i.status == "BLOCK"]
    warns = [i for i in items if i.status == "WARN"]
    print(f"\n{'NOT READY' if blocks else 'READY'} for {a.app_env}: {len(blocks)} blocking, {len(warns)} to confirm.")
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
