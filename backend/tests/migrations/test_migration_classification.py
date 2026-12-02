"""Migration classification lint: scripts/check_migration_classification.py."""
import importlib.util
import shutil
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
VERSIONS = REPO_ROOT / "backend" / "alembic" / "versions"


def _lint():
    spec = importlib.util.spec_from_file_location(
        "check_migration_classification", REPO_ROOT / "scripts" / "check_migration_classification.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_repository_migrations_are_classified():
    assert _lint().check() == []


def _copy_with(tmp_path, filename, body):
    d = tmp_path / "versions"
    shutil.copytree(VERSIONS, d, ignore=shutil.ignore_patterns("__pycache__"))
    (d / filename).write_text(body)
    return d


def _migration(classification_attr, doc, downgrade_body="    op.drop_table('x')"):
    return f'''"""Synthetic migration

{doc}

Revision ID: ffff00000001
"""
from alembic import op
revision = 'ffff00000001'
down_revision = 'd2b1e3f4a5c6'
{classification_attr}

def upgrade():
    op.create_table('x')

def downgrade():
{downgrade_body}
'''


@pytest.mark.parametrize("attr, doc, down, expected", [
    ("", "Classification: additive\nForward-fix: x", "    op.drop_table('x')", "module attribute classification"),
    ("classification = 'risky'", "Classification: risky\nForward-fix: x", "    op.drop_table('x')", "module attribute classification"),
    ("classification = 'additive'", "Forward-fix: x", "    op.drop_table('x')", "Classification: additive"),
    ("classification = 'additive'", "Classification: additive", "    op.drop_table('x')", "Forward-fix"),
    ("classification = 'destructive'", "Classification: destructive\nForward-fix: x", "    op.drop_table('x')", "Backup"),
    ("classification = 'transformative'", "Classification: transformative\nForward-fix: x", "    op.drop_table('x')", "Backup"),
    ("classification = 'additive'", "Classification: additive\nForward-fix: x", "    pass", "downgrade()"),
])
def test_lint_rejects_unclassified_or_incomplete_migrations(tmp_path, attr, doc, down, expected):
    d = _copy_with(tmp_path, "ffff00000001_synthetic.py", _migration(attr, doc, down))
    problems = _lint().check(d)
    assert len(problems) == 1 and expected in problems[0], problems


def test_lint_accepts_complete_destructive_migration(tmp_path):
    d = _copy_with(tmp_path, "ffff00000001_synthetic.py", _migration(
        "classification = 'destructive'",
        "Classification: destructive\nBackup: verified PITR point\nForward-fix: re-add the column"))
    assert _lint().check(d) == []


def test_legacy_migrations_are_grandfathered():
    lint = _lint()
    legacy = lint.grandfathered(lint.load(VERSIONS))
    assert lint.P0_HEAD in legacy and len(legacy) == 9
