#!/usr/bin/env python3
"""Migration classification lint (Phase 1 plan §C, Stage 1.0a).

Every Alembic migration added after the Phase 0 head must declare how risky it is
and how it would be repaired in production:

* module attribute ``classification = "additive" | "transformative" | "destructive"``
* a docstring line ``Classification: <same value>``
* a docstring line ``Forward-fix: ...`` (production repairs forward, never by
  downgrading after live writes)
* transformative / destructive migrations also need ``Backup: ...`` naming the
  verified pre-migration backup / PITR requirement
* a real ``downgrade()`` (tested in CI by tests/migrations; *not* a production
  rollback procedure)

Migrations up to and including the Phase 0 head are grandfathered.

Static analysis only (stdlib ``ast``); never imports the migrations.
Usage: python scripts/check_migration_classification.py [versions_dir]
Exit status 1 and one line per violation when any migration fails.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VERSIONS = REPO_ROOT / "backend" / "alembic" / "versions"

# Head of the chain when Phase 0 merged (main @ e19d756).
P0_HEAD = "b4b2d545a4e0"
ALLOWED = ("additive", "transformative", "destructive")


def _module_str(tree: ast.Module, name: str):
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        if name in targets and node.value is not None:
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                return None
    return None


def _function(tree: ast.Module, name: str):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def _is_noop(fn: ast.FunctionDef) -> bool:
    body = [n for n in fn.body if not (isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant))]
    return all(isinstance(n, ast.Pass) for n in body)


def load(versions_dir: Path) -> dict[str, dict]:
    migrations = {}
    for path in sorted(versions_dir.glob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        rev = _module_str(tree, "revision")
        if rev is None:
            continue
        migrations[rev] = {
            "path": path,
            "tree": tree,
            "down": _module_str(tree, "down_revision"),
            "doc": ast.get_docstring(tree) or "",
        }
    return migrations


def grandfathered(migrations: dict[str, dict], p0_head: str = P0_HEAD) -> set[str]:
    """P0 head and every revision it descends from."""
    seen, rev = set(), p0_head
    while rev and rev in migrations and rev not in seen:
        seen.add(rev)
        down = migrations[rev]["down"]
        rev = down if isinstance(down, str) else None
    return seen


def check(versions_dir: Path = DEFAULT_VERSIONS, p0_head: str = P0_HEAD) -> list[str]:
    migrations = load(versions_dir)
    if p0_head not in migrations:
        return [f"P0 head {p0_head} not found in {versions_dir}"]
    legacy = grandfathered(migrations, p0_head)
    problems = []
    for rev, m in sorted(migrations.items()):
        if rev in legacy:
            continue
        name = m["path"].name
        cls = _module_str(m["tree"], "classification")
        doc = m["doc"]
        if cls not in ALLOWED:
            problems.append(f"{name}: module attribute classification must be one of {ALLOWED}, got {cls!r}")
            continue
        if f"Classification: {cls}" not in doc:
            problems.append(f"{name}: docstring must contain 'Classification: {cls}'")
        if "Forward-fix:" not in doc:
            problems.append(f"{name}: docstring must describe the production repair ('Forward-fix: ...')")
        if cls in ("transformative", "destructive") and "Backup:" not in doc:
            problems.append(f"{name}: {cls} migrations must state the backup / PITR requirement ('Backup: ...')")
        down = _function(m["tree"], "downgrade")
        if down is None or _is_noop(down):
            problems.append(f"{name}: downgrade() must exist and do something (it is exercised by tests/migrations)")
    return problems


def main(argv: list[str]) -> int:
    versions_dir = Path(argv[1]) if len(argv) > 1 else DEFAULT_VERSIONS
    problems = check(versions_dir)
    for p in problems:
        print(f"MIGRATION CLASSIFICATION: {p}")
    if not problems:
        print(f"Migration classification: OK ({versions_dir})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
