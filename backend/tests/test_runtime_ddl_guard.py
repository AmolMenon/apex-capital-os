"""Runtime DDL guard: scripts/check_runtime_ddl.py (Phase 1 Stage 1.0a)."""
import ast
import importlib.util
import shutil
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
# Never copied into pytest's temporary directories: caches and environments, plus local-only directories
# that can hold raw consumer evidence (data/consumer_evidence) or live Apify run output (live_test_output).
BACKEND_COPY_IGNORE = ("__pycache__", "tests", "venv", "*.db", "node_modules", "data", "live_test_output")
LOCAL_EVIDENCE_DIRS = ("data", "live_test_output")


def _copy_backend(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*BACKEND_COPY_IGNORE))


def _guard():
    spec = importlib.util.spec_from_file_location("check_runtime_ddl", REPO_ROOT / "scripts" / "check_runtime_ddl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_repository_has_no_runtime_ddl():
    problems, n_modules = _guard().check(REPO_ROOT)
    assert problems == []
    assert n_modules > 20  # the walk really followed main.py's imports


@pytest.mark.parametrize("source, expected", [
    ("from db.database import Base, engine\nBase.metadata.create_all(bind=engine)\n", ".create_all()"),
    ("def f(e):\n    e.drop_all()\n", ".drop_all()"),
    ("def f(t, engine):\n    t.create(engine)\n", ".create(bind)"),
    ("import alembic.command\n", "imports alembic"),
    ("from sqlalchemy import text\nq = text('ALTER TABLE users ADD COLUMN x int')\n", "DDL in SQL string"),
    ("q = 'create index ix on users(email)'\n", "DDL in SQL string"),
    ("q = 'TRUNCATE users'\n", "DDL in SQL string"),
    ("q = 'GRANT SELECT ON users TO someone'\n", "DDL in SQL string"),
    ("t = 'users'\nq = f'DROP TABLE {t}'\n", "DDL in f-string"),
    ("q = 'SET ROLE apex_owner'\n", "DDL in SQL string"),
])
def test_detects_ddl(source, expected):
    findings = _guard().ddl_findings(ast.parse(source))
    assert findings and expected in findings[0][1], findings


@pytest.mark.parametrize("source", [
    '"""Docstrings may say: create table via migrations."""\n',
    "q = 'SELECT * FROM users WHERE name = :n'\n",
    "q = 'UPDATE decisions SET status = :s'\n",
    "msg = 'Please drop the user a note'\n",
])
def test_ignores_dml_and_prose(source):
    assert _guard().ddl_findings(ast.parse(source)) == []


def test_flags_runtime_module_and_unlisted_offline_script(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(REPO_ROOT / "scripts", repo / "scripts")
    backend = repo / "backend"
    _copy_backend(REPO_ROOT / "backend", backend)
    main = backend / "main.py"
    main.write_text(main.read_text() + "\nBase.metadata.create_all(bind=engine)\n")
    (backend / "tools_extra.py").write_text("q = 'DROP TABLE users'\n")
    problems, _ = _guard().check(repo)
    assert any("main.py" in p and "create_all" in p for p in problems), problems
    assert any("tools_extra.py" in p and "not allow-listed" in p for p in problems), problems


def test_backend_copy_excludes_local_evidence_directories(tmp_path):
    src = tmp_path / "src"
    (src / "live_test_output").mkdir(parents=True)
    (src / "live_test_output" / "run.json").write_text("{}")
    (src / "data" / "consumer_evidence" / "collections" / "c").mkdir(parents=True)
    (src / "data" / "consumer_evidence" / "registry.jsonl").write_text("{}")
    (src / "pkg").mkdir()
    (src / "pkg" / "mod.py").write_text("x = 1\n")
    _copy_backend(src, tmp_path / "copy")
    assert (tmp_path / "copy" / "pkg" / "mod.py").exists()
    for d in LOCAL_EVIDENCE_DIRS:
        assert not (tmp_path / "copy" / d).exists(), d


def test_real_backend_copy_contains_no_local_evidence(tmp_path):
    dst = tmp_path / "backend"
    _copy_backend(REPO_ROOT / "backend", dst)
    assert (dst / "main.py").exists()
    leaked = [p for p in dst.rglob("*") if p.is_dir() and p.name in LOCAL_EVIDENCE_DIRS]
    assert leaked == []
