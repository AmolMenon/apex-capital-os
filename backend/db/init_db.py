"""Developer-only database reset: DROPS every table, then recreates them from the models.

This is destructive and bypasses Alembic. It exists for throwaway local databases
only (normal setup is ``alembic upgrade head``). It refuses to run unless *all* of
the following hold (SYSTEM_AUDIT S8):

1. ``APP_ENV`` is ``development`` or ``test``.
2. The database is local:
   * SQLite: a local file path (or in-memory); or
   * PostgreSQL: host is a loopback address (``localhost``, ``127.0.0.0/8``,
     ``::1``) or a local Unix socket, with no URL query parameter or libpq
     environment variable that could redirect the connection elsewhere
     (``host``, ``hostaddr``, ``service``, ``PGHOST``, ``PGHOSTADDR``,
     ``PGSERVICE``, ...), and no multi-host list.
   Any other dialect, or a URL that cannot be parsed, is refused.
3. PostgreSQL only: the database name marks it as disposable: it contains
   ``dev``, ``test`` or ``local`` as a ``_``/``-``-separated word (e.g.
   ``apex_dev``, ``apex_test``). A loopback host alone is not enough, because an
   SSH tunnel on localhost can reach a remote server.
4. The caller confirms by naming the exact database (SQLite: the file name):
   ``python db/init_db.py --confirm-reset <database name>``

Usage:  python db/init_db.py --confirm-reset apex_dev
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import sys
from typing import Mapping, Optional

# Ensure backend directory is in the path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from core.config import normalize_database_url, settings

ALLOWED_APP_ENVS = ("development", "test")
DISPOSABLE_NAME = re.compile(r"(?:^|[_\-])(dev|test|local)(?:$|[_\-\d])", re.IGNORECASE)
LOCAL_HOSTNAMES = {"localhost"}
# libpq connection parameters that can change *where* a connection goes when
# given as URL query parameters.
REDIRECTING_QUERY_KEYS = {"host", "hostaddr", "service", "servicefile", "port"}
# libpq environment variables with the same effect (used when the URL omits them).
REDIRECTING_ENV_VARS = ("PGHOST", "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE")


class UnsafeDatabaseReset(RuntimeError):
    """Raised instead of resetting a database that is not provably local and disposable."""


def _is_local_host(host: str) -> bool:
    if host in LOCAL_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_reset_allowed(database_url: Optional[str], app_env: Optional[str],
                        environ: Optional[Mapping[str, str]] = None) -> str:
    """Validate a reset target. Returns the database name; raises UnsafeDatabaseReset."""
    environ = os.environ if environ is None else environ

    if app_env not in ALLOWED_APP_ENVS:
        raise UnsafeDatabaseReset(f"APP_ENV={app_env!r}: database resets are only allowed in {ALLOWED_APP_ENVS}")
    if not database_url or not database_url.strip():
        raise UnsafeDatabaseReset("No database URL configured")

    try:
        url = make_url(normalize_database_url(database_url.strip()))
    except Exception:
        raise UnsafeDatabaseReset("Database URL could not be parsed; refusing to reset") from None

    backend = url.get_backend_name().lower()
    if backend == "sqlite":
        if url.host or url.port:
            raise UnsafeDatabaseReset("SQLite URL with a host is not a local file; refusing to reset")
        # A SQLite file is local by construction; confirmation still names it.
        return os.path.basename(url.database or "") or ":memory:"

    if backend != "postgresql":
        raise UnsafeDatabaseReset(f"Unsupported database backend {backend!r}; refusing to reset")

    redirecting = sorted(k for k in url.query if k.lower() in REDIRECTING_QUERY_KEYS)
    if redirecting:
        raise UnsafeDatabaseReset(f"URL query parameters {redirecting} can redirect the connection; refusing to reset")

    host = (url.host or "").lower()
    if "," in host:
        raise UnsafeDatabaseReset("Multi-host URLs are not allowed for resets")
    if host:
        if not _is_local_host(host):
            raise UnsafeDatabaseReset(f"Host {host!r} is not local; refusing to reset")
    else:
        # No host in the URL: libpq falls back to PGHOST/PGHOSTADDR/PGSERVICE.
        set_vars = [v for v in REDIRECTING_ENV_VARS if environ.get(v)]
        remote = [v for v in set_vars if v != "PGHOST" or not all(
            h.startswith("/") or _is_local_host(h) for h in environ["PGHOST"].split(","))]
        if remote:
            raise UnsafeDatabaseReset(f"Environment {remote} may point the connection elsewhere; refusing to reset")

    name = url.database or ""
    if not name or not DISPOSABLE_NAME.search(name):
        raise UnsafeDatabaseReset(
            f"Database {name!r} is not marked disposable (needs dev/test/local in its name); refusing to reset")
    return name


def init_db(confirm: Optional[str] = None, database_url: Optional[str] = None,
            app_env: Optional[str] = None) -> None:
    """Drop and recreate all tables, after every safety check passes."""
    database_url = database_url if database_url is not None else settings.DATABASE_URL
    app_env = app_env if app_env is not None else settings.APP_ENV
    name = check_reset_allowed(database_url, app_env)
    if confirm != name:
        raise UnsafeDatabaseReset(
            f"Confirmation required: re-run with --confirm-reset {name} (exact database name)")

    from db.database import Base
    from db import models  # noqa: F401  (register every model)

    engine = create_engine(normalize_database_url(database_url))
    try:
        print(f"Dropping existing tables in local database {name!r}...")
        Base.metadata.drop_all(bind=engine)
        print("Creating database tables...")
        Base.metadata.create_all(bind=engine)
        print("Database tables created successfully.")
    finally:
        engine.dispose()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="DROP and recreate all tables in a local, disposable database.")
    parser.add_argument("--confirm-reset", metavar="DATABASE_NAME",
                        help="exact name of the database to destroy (required)")
    args = parser.parse_args(argv)
    try:
        init_db(confirm=args.confirm_reset)
    except UnsafeDatabaseReset as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
