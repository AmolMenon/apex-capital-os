"""Allow-listed operations runner (Phase 1 plan §M, Stage 1.0b).

Executed only by the approved ``db-ops`` GitHub workflow, connected as
``apex_ops`` via ``OPS_DATABASE_URL``. Only the subcommands in ``COMMANDS`` exist;
inputs are validated here (the workflow passes them as environment variables,
never interpolated into shell). Operational ``ops.*`` database functions arrive in
Stage 1.5; until then the only command is the read-only ``whoami`` connectivity
check. Never prints the URL.

Usage: OPS_REASON="..." python -m ops_runner <command>
"""
from __future__ import annotations

import os
import re
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from core.config import normalize_database_url

APPLICATION_NAME = "apex-ops-gha"
EXPECTED_ROLE = "apex_ops"
REASON = re.compile(r"^[\w .,:;()'\"/#@+-]{10,500}$")


class OpsRefused(RuntimeError):
    pass


def _engine(env):
    url = env.get("OPS_DATABASE_URL", "").strip()
    if not url:
        raise OpsRefused("OPS_DATABASE_URL is not set")
    url = normalize_database_url(url)
    if not url.startswith("postgresql"):
        raise OpsRefused("OPS_DATABASE_URL must be a PostgreSQL URL")
    return create_engine(url, poolclass=NullPool, connect_args={"application_name": APPLICATION_NAME})


def whoami(env) -> int:
    engine = _engine(env)
    try:
        with engine.connect() as conn:
            role = conn.execute(text("SELECT current_user")).scalar()
        if role != EXPECTED_ROLE:
            raise OpsRefused(f"connected as {role}, expected {EXPECTED_ROLE}")
        print(f"connected role: {role}")
        return 0
    finally:
        engine.dispose()


COMMANDS = {"whoami": whoami}


def main(argv=None, env=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    if len(argv) != 1 or argv[0] not in COMMANDS:
        print(f"usage: python -m ops_runner {{{'|'.join(COMMANDS)}}}", file=sys.stderr)
        return 2
    reason = env.get("OPS_REASON", "")
    if not REASON.fullmatch(reason):
        print("REFUSED: OPS_REASON must be 10-500 printable characters", file=sys.stderr)
        return 3
    try:
        return COMMANDS[argv[0]](env)
    except OpsRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
