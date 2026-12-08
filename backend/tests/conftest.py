"""Shared test configuration (Phase 0 guard + Phase 1 Stage 1.0a harness).

Two tiers:

* **postgres** (default): every test not marked ``unit``. The schema is built by
  ``alembic upgrade head`` as the owner role, then the application *and* the
  tests connect as the unprivileged ``apex_app`` role (tests/support/database.py).
  Requires ``TEST_DATABASE_URL`` to point at a Postgres database whose name
  contains "test", e.g. ``postgresql://postgres:postgres@localhost:5432/apex_test``
  (``docker compose up -d db``).
* **unit** (``@pytest.mark.unit``): pure logic and model tests that do not need
  Postgres semantics. They may use the in-memory SQLite ``db`` fixture.

Without a Postgres ``TEST_DATABASE_URL`` only the unit tier runs and the
postgres tier is skipped with an explicit reason. CI sets
``APEX_REQUIRE_POSTGRES_TESTS=1``, which turns that skip into a hard error so the
Postgres tier can never be silently dropped.

Isolation: the database is rebuilt from migrations once per session; all
application data is truncated (by the owner role) before every test module, and
the ``clean_db`` fixture truncates before an individual test.
"""
# --- Test environment guard (Phase 0) -------------------------------------
# Must run before the application (and its settings / engine) is imported.
# Forces an isolated test database so the suite can never create/drop tables
# in a development, staging or production database.
import os

os.environ["APP_ENV"] = "test"
os.environ.setdefault("APEX_LLM_MODE", "test")
# No real LLM calls from the test suite: provider keys are never visible to tests.
for _key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
    os.environ.pop(_key, None)


def assert_safe_test_database_url(url: str) -> None:
    """Refuse to run the suite against anything that is not clearly a test database."""
    if url.startswith("sqlite") and ("test" in url or ":memory:" in url):
        return
    if "test" in url.split("?", 1)[0].rsplit("/", 1)[-1]:
        return
    raise RuntimeError(f"Refusing to run tests against non-test database: {url.split('@')[-1]}")


from tests.support import database as testdb  # noqa: E402  (no app imports)

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "sqlite:///:memory:")
assert_safe_test_database_url(_TEST_DB_URL)
POSTGRES = testdb.is_postgres_url(_TEST_DB_URL)
REQUIRE_POSTGRES = os.environ.get("APEX_REQUIRE_POSTGRES_TESTS") == "1"

os.environ["DATABASE_URL"] = testdb.app_url(testdb.owner_url()) if POSTGRES else "sqlite:///:memory:"
assert_safe_test_database_url(os.environ["DATABASE_URL"])

# tests.support imported core.config, so the settings singleton already exists;
# make it agree with the environment *before* anything imports db.database (which
# builds the application engine from it). Alembic's env.py imports db.database,
# so this must also precede the schema rebuild below.
from core.config import normalize_database_url, settings  # noqa: E402

settings.DATABASE_URL = normalize_database_url(os.environ["DATABASE_URL"])

if POSTGRES:
    # Build the schema from migrations as the owner. The application itself only
    # ever connects as the unprivileged runtime role (DATABASE_URL above).
    _OWNER_ENGINE = testdb.owner_engine()
    testdb.rebuild_schema(_OWNER_ENGINE)
else:
    _OWNER_ENGINE = None
# ---------------------------------------------------------------------------

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from db.database import Base, engine as app_engine  # noqa: E402
from main import app  # noqa: E402

# Sessions on the application's own engine (the apex_app role under Postgres).
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=app_engine)


# Runtime DDL detection: any DDL sent through the application engine fails the
# test that caused it (the database would also refuse it under apex_app; this
# makes the cause explicit). Static counterpart: scripts/check_runtime_ddl.py.
import re as _re  # noqa: E402

from sqlalchemy import event as _event  # noqa: E402

_DDL_STATEMENT = _re.compile(
    r"^\s*(CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|COMMENT\s+ON|REINDEX|CLUSTER|SET\s+ROLE)\b", _re.I)


@_event.listens_for(app_engine, "before_cursor_execute")
def _forbid_runtime_ddl(conn, cursor, statement, parameters, context, executemany):
    if _DDL_STATEMENT.match(statement or ""):
        raise AssertionError(f"Application issued DDL at runtime: {statement.strip()[:120]!r}")


def pytest_collection_modifyitems(config, items):
    if POSTGRES:
        return
    if REQUIRE_POSTGRES:
        raise pytest.UsageError(
            "APEX_REQUIRE_POSTGRES_TESTS=1 but TEST_DATABASE_URL is not a Postgres URL; "
            "the postgres test tier would be skipped."
        )
    skip = pytest.mark.skip(reason="postgres tier: set TEST_DATABASE_URL to a Postgres test database")
    for item in items:
        if "unit" not in item.keywords:
            item.add_marker(skip)


LLM_HOSTS = ("api.anthropic.com", "api.openai.com", "generativelanguage.googleapis.com")


@pytest.fixture(scope="session", autouse=True)
def _no_real_llm_calls():
    """Any HTTP request to an LLM provider fails the test: CI never calls a real model."""
    import requests.adapters

    original = requests.adapters.HTTPAdapter.send

    def guarded(self, request, *args, **kwargs):
        if any(h in (request.url or "") for h in LLM_HOSTS):
            raise AssertionError(f"real LLM provider call attempted in tests: {request.url.split('?')[0]}")
        return original(self, request, *args, **kwargs)

    requests.adapters.HTTPAdapter.send = guarded
    yield
    requests.adapters.HTTPAdapter.send = original


@pytest.fixture(autouse=True)
def _reset_login_throttle():
    """The failed-login throttle (M9) is per process; one test's failures must not lock out another's."""
    from auth import throttle

    throttle.reset()
    yield


@pytest.fixture(scope="module", autouse=True)
def _fresh_data_per_module(request):
    """Every postgres-tier module starts from an empty, fully migrated database."""
    if POSTGRES and request.node.get_closest_marker("unit") is None:
        testdb.truncate_all(_OWNER_ENGINE)
    yield


@pytest.fixture
def clean_db():
    """Truncate all application data before this test (postgres tier)."""
    if not POSTGRES:
        pytest.skip("requires Postgres")
    testdb.truncate_all(_OWNER_ENGINE)
    yield


@pytest.fixture
def owner_engine():
    """Schema-owner engine, for tests that must inspect or reset the database."""
    if not POSTGRES:
        pytest.skip("requires Postgres")
    return _OWNER_ENGINE


@pytest.fixture
def pg_session():
    """Session on the application engine (apex_app role)."""
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


# In-memory SQLite engine for the unit tier (model and logic tests only).
_UNIT_ENGINE = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
_UnitSession = sessionmaker(autocommit=False, autoflush=False, bind=_UNIT_ENGINE)


@pytest.fixture(scope="session")
def db():
    """Unit-tier session on an in-memory SQLite database built from the models."""
    Base.metadata.create_all(bind=_UNIT_ENGINE)
    s = _UnitSession()
    try:
        yield s
    finally:
        s.close()
        Base.metadata.drop_all(bind=_UNIT_ENGINE)


@pytest.fixture(scope="module")
def client():
    """API client against the real application and database (postgres tier)."""
    with TestClient(app) as c:
        yield c
