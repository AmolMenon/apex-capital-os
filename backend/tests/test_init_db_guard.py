"""Safety guard for the destructive dev reset script backend/db/init_db.py (SYSTEM_AUDIT S8)."""
import pytest

from db import init_db as reset
from db.init_db import UnsafeDatabaseReset, check_reset_allowed

pytestmark = pytest.mark.unit

NO_ENV = {}  # an empty libpq environment unless a test sets one


# --------------------------------------------------------------------------- refused targets
@pytest.mark.parametrize("url", [
    # Render / managed Postgres, every scheme variant
    "postgres://apex_user:pw@dpg-abc123-a.oregon-postgres.render.com/apex_staging",
    "postgresql://apex_user:pw@dpg-abc123-a.oregon-postgres.render.com/apex_staging",
    "postgresql+psycopg2://apex_user:pw@dpg-abc123-a.oregon-postgres.render.com:5432/apex_staging",
    "postgresql+psycopg://u:p@db.prod.example.com/apex_test",          # remote even if named "test"
    "postgresql+asyncpg://u:p@10.0.0.5/apex_dev",                       # private, not loopback
    "postgresql://u:p@0.0.0.0/apex_dev",
    "postgresql://u:p@localhost.evil.example/apex_dev",                 # look-alike hostname
    "postgresql://u:p@127.0.0.1.nip.io/apex_dev",
    # Local host, but not a disposable database (could be an SSH tunnel to prod)
    "postgresql://u:p@localhost:5432/apex_staging",
    "postgresql://u:p@127.0.0.1/apex_production",
    "postgresql://u:p@localhost/postgres",
    "postgresql://u:p@localhost/apex_contest",                          # "test" not as a word
    "postgresql://u:p@localhost/",
    # Local-looking URL redirected by libpq query parameters
    "postgresql://u:p@localhost/apex_dev?host=prod.example.com",
    "postgresql://u:p@localhost/apex_dev?hostaddr=203.0.113.7",
    "postgresql://u:p@/apex_dev?host=prod.example.com",
    "postgresql://u:p@localhost/apex_dev?service=production",
    "postgresql://u:p@localhost/apex_dev?HOST=prod.example.com",
    # Multi-host
    "postgresql://u:p@localhost,prod.example.com/apex_dev",
    # Other or unknown backends, unparseable or empty
    "mysql://u:p@localhost/apex_dev",
    "mssql+pyodbc://u:p@localhost/apex_dev",
    "sqlite://remote-host/apex_dev.db",
    "not a url",
    "",
    "   ",
])
def test_rejects_non_local_or_non_disposable_urls(url):
    with pytest.raises(UnsafeDatabaseReset):
        check_reset_allowed(url, "development", environ=NO_ENV)


@pytest.mark.parametrize("app_env", ["staging", "production", "prod", "", None, "Development"])
def test_rejects_non_dev_app_env_even_for_local_test_database(app_env):
    with pytest.raises(UnsafeDatabaseReset):
        check_reset_allowed("postgresql://u:p@localhost/apex_test", app_env, environ=NO_ENV)


@pytest.mark.parametrize("env", [
    {"PGHOST": "prod.example.com"},
    {"PGHOST": "localhost,prod.example.com"},
    {"PGHOSTADDR": "203.0.113.7"},
    {"PGSERVICE": "production"},
    {"PGSERVICEFILE": "/etc/pg_service.conf"},
])
def test_hostless_url_rejected_when_libpq_env_can_redirect(env):
    with pytest.raises(UnsafeDatabaseReset):
        check_reset_allowed("postgresql://u:p@/apex_dev", "development", environ=env)


# --------------------------------------------------------------------------- allowed targets
@pytest.mark.parametrize("url, name", [
    ("postgresql://postgres:postgres@localhost:5432/apex_dev", "apex_dev"),
    ("postgres://postgres@127.0.0.1/apex_test", "apex_test"),
    ("postgresql+psycopg2://postgres@[::1]:5432/apex_local", "apex_local"),
    ("postgresql://postgres@LOCALHOST/test_apex", "test_apex"),
    ("postgresql://postgres@127.0.0.2/apex-dev-2", "apex-dev-2"),
    ("postgresql://postgres@/apex_dev", "apex_dev"),                      # Unix socket, no PG* env
    ("postgresql://postgres@localhost/apex_dev?sslmode=disable", "apex_dev"),
    ("sqlite:///./apex_capital.db", "apex_capital.db"),
    ("sqlite:///:memory:", ":memory:"),
])
def test_accepts_local_disposable_databases(url, name):
    assert check_reset_allowed(url, "development", environ=NO_ENV) == name
    assert check_reset_allowed(url, "test", environ=NO_ENV) == name


def test_hostless_url_accepted_with_local_socket_pghost():
    assert check_reset_allowed("postgresql://u@/apex_dev", "development",
                               environ={"PGHOST": "/var/run/postgresql"}) == "apex_dev"


# --------------------------------------------------------------------------- confirmation & no side effects
@pytest.fixture
def no_ddl(monkeypatch):
    """Fail loudly if the script reaches drop_all/create_all."""
    from db.database import Base

    def boom(*a, **k):
        raise AssertionError("destructive operation reached")

    monkeypatch.setattr(Base.metadata, "drop_all", boom)
    monkeypatch.setattr(Base.metadata, "create_all", boom)


@pytest.mark.parametrize("confirm", [None, "", "apex_dev_other", "APEX_DEV", " apex_dev"])
def test_requires_exact_confirmation(no_ddl, confirm):
    with pytest.raises(UnsafeDatabaseReset, match="Confirmation required"):
        reset.init_db(confirm=confirm, database_url="postgresql://u@localhost/apex_dev", app_env="development")


def test_refusal_happens_before_any_connection_or_ddl(no_ddl, monkeypatch):
    def no_engine(*a, **k):
        raise AssertionError("connection attempted")

    monkeypatch.setattr(reset, "create_engine", no_engine)
    with pytest.raises(UnsafeDatabaseReset):
        reset.init_db(confirm="apex_staging",
                      database_url="postgres://u:p@dpg-x.oregon-postgres.render.com/apex_staging",
                      app_env="development")


def test_cli_refuses_staging_without_touching_database(no_ddl, monkeypatch, capsys):
    monkeypatch.setattr(reset.settings, "APP_ENV", "staging")
    monkeypatch.setattr(reset.settings, "DATABASE_URL", "postgresql+psycopg2://u:p@dpg-x.render.com/apex_staging")
    assert reset.main(["--confirm-reset", "apex_staging"]) == 2
    assert "REFUSED" in capsys.readouterr().err


def test_cli_without_confirmation_is_refused(no_ddl, monkeypatch, capsys):
    monkeypatch.setattr(reset.settings, "APP_ENV", "development")
    monkeypatch.setattr(reset.settings, "DATABASE_URL", "postgresql://u@localhost/apex_dev")
    assert reset.main([]) == 2
    assert "--confirm-reset apex_dev" in capsys.readouterr().err


def test_confirmed_local_reset_runs(tmp_path):
    db_file = tmp_path / "apex_dev.db"
    reset.init_db(confirm="apex_dev.db", database_url=f"sqlite:///{db_file}", app_env="development")
    from sqlalchemy import create_engine, inspect

    eng = create_engine(f"sqlite:///{db_file}")
    try:
        assert "decisions" in inspect(eng).get_table_names()
    finally:
        eng.dispose()


# --------------------------------------------------------------------------- seed_demo_data.py shares the gate
@pytest.mark.parametrize("app_env, url, confirm", [
    ("development", "postgres://u:p@dpg-x.oregon-postgres.render.com/apex_staging", "apex_staging"),
    ("development", "postgresql://u:p@localhost/apex_production", "apex_production"),
    ("development", "postgresql://u:p@localhost/apex_dev?host=prod.example.com", "apex_dev"),
    ("production", "postgresql://u:p@localhost/apex_dev", "apex_dev"),
    ("development", "postgresql://u:p@localhost/apex_dev", None),
    ("development", "postgresql://u:p@localhost/apex_dev", "apex_dev_other"),
])
def test_seed_demo_data_refuses_before_any_ddl(no_ddl, monkeypatch, app_env, url, confirm):
    from db import seed_demo_data as seed

    monkeypatch.setattr(seed.settings, "APP_ENV", app_env)
    monkeypatch.setattr(seed.settings, "DATABASE_URL", url)
    with pytest.raises(UnsafeDatabaseReset):
        seed.seed_demo_data(confirm=confirm)
    argv = ["--confirm-reset", confirm] if confirm else []
    assert seed.main(argv) == 2
