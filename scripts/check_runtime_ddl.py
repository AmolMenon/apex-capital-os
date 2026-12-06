#!/usr/bin/env python3
"""Runtime DDL guard (Phase 1 plan, Stage 1.0a).

The application must run as a role that cannot change the schema (plan §A).
Schema changes belong in Alembic migrations, executed out of process. This guard
fails when DDL can be issued by application code:

1. **Runtime graph:** no module statically reachable from ``backend/main.py``
   (the same import-graph walk as scripts/check_production_boundaries.py) may
   * call ``create_all`` / ``drop_all`` / ``create`` / ``drop`` on SQLAlchemy
     metadata or tables, or ``alembic`` APIs; or
   * contain a SQL string that issues DDL (CREATE/ALTER/DROP <object>, TRUNCATE,
     GRANT/REVOKE, SET ROLE).
2. **Repository:** outside ``backend/alembic/versions`` and ``backend/tests``,
   DDL may appear only in the offline developer scripts listed in
   ``OFFLINE_ALLOWED`` (each with a reason). New occurrences need review.

Static analysis only; never imports application code. Complemented at runtime by
the test-suite hook in backend/tests/conftest.py (fails any test that sends DDL
through the application engine) and by the database grants themselves.

Usage: python scripts/check_runtime_ddl.py [repo_root]
"""
from __future__ import annotations

import ast
import importlib.util
import re
import sys
from pathlib import Path

DDL_SQL = re.compile(
    r"(?is)\b(?:create|alter|drop)\s+(?:or\s+replace\s+)?(?:unique\s+)?(?:temp(?:orary)?\s+)?"
    r"(?:table|index|schema|role|user|sequence|view|materialized\s+view|function|procedure|extension|"
    r"database|policy|trigger|type|domain|rule)\b"
    r"|\btruncate\s+(?:table\s+)?[\"\w]"
    r"|\b(?:grant|revoke)\s+[\w ,]+\s+on\b"
    r"|\bset\s+role\b"
)
DDL_CALLS = {"create_all", "drop_all"}
# `.create(bind)` / `.drop(bind)` on Table/MetaData-like objects
DDL_BIND_CALLS = {"create", "drop"}

# Offline developer tooling that issues DDL by design. None of it is reachable
# from main.py, and it cannot work against a deployed database (the runtime role
# has no DDL rights). Keep this list short; every entry needs a reason.
OFFLINE_ALLOWED = {
    "backend/db/init_db.py": "dev-only reset script (drop_all/create_all); superseded by `alembic upgrade head`",
    "backend/db/seed_demo_data.py": "dev-only destructive demo seeder (drop_all/create_all)",
    "backend/evaluation/pilot_harness.py": "offline evaluation harness; creates tables in TEST_DATABASE_URL",
    "backend/migrate_runner.py": "privileged fixed-command runner; executed only by the approved db-migrate "
                                 "workflow as the schema owner (Stage 1.0b, plan §M)",
}


def _load_boundaries(repo: Path):
    spec = importlib.util.spec_from_file_location(
        "check_production_boundaries", repo / "scripts" / "check_production_boundaries.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
                ids.add(id(body[0].value))
    return ids


def ddl_findings(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    docstrings = _docstring_nodes(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name = node.func.attr
            if name in DDL_CALLS:
                found.append((node.lineno, f"call to .{name}()"))
            elif name in DDL_BIND_CALLS and (
                any(k.arg == "bind" for k in node.keywords) or (node.args and _looks_like_bind(node.args[0]))
            ):
                found.append((node.lineno, f"call to .{name}(bind)"))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(n == "alembic" or n.startswith("alembic.") for n in names):
                found.append((node.lineno, "imports alembic (migrations run out of process)"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            if DDL_SQL.search(node.value):
                found.append((node.lineno, f"DDL in SQL string: {node.value.strip()[:60]!r}"))
        elif isinstance(node, ast.JoinedStr):
            literal = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if DDL_SQL.search(literal):
                found.append((node.lineno, f"DDL in f-string: {literal.strip()[:60]!r}"))
    return found


def _looks_like_bind(arg: ast.AST) -> bool:
    return isinstance(arg, ast.Name) and arg.id in {"engine", "bind", "connection", "conn"}


def runtime_modules(repo: Path) -> dict[str, Path]:
    b = _load_boundaries(repo)
    backend = repo / "backend"
    seen: dict[str, Path] = {}
    queue = list(b.BACKEND_ENTRYPOINTS)
    while queue:
        module = queue.pop()
        if module in seen:
            continue
        path = b._module_path(backend, module)
        if path is None:
            continue
        seen[module] = path
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        queue.extend(b._imports(tree, module, path.name == "__init__.py"))
    return seen


def check(repo: Path) -> tuple[list[str], int]:
    problems: list[str] = []
    modules = runtime_modules(repo)
    for module, path in sorted(modules.items()):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for line, what in ddl_findings(tree):
            problems.append(f"{path.relative_to(repo)}:{line}: runtime module '{module}' issues DDL: {what}")

    backend = repo / "backend"
    runtime_paths = {p.resolve() for p in modules.values()}
    for path in sorted(backend.rglob("*.py")):
        rel = path.relative_to(repo).as_posix()
        if rel.startswith(("backend/alembic/", "backend/tests/")) or "/venv/" in rel or "/." in rel:
            continue
        if path.resolve() in runtime_paths:
            continue  # already reported above
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        findings = ddl_findings(tree)
        if findings and rel not in OFFLINE_ALLOWED:
            for line, what in findings:
                problems.append(f"{rel}:{line}: DDL outside migrations and not allow-listed: {what}")
    for rel in OFFLINE_ALLOWED:
        if not (repo / rel).is_file():
            problems.append(f"OFFLINE_ALLOWED entry no longer exists: {rel} (remove it)")
    return problems, len(modules)


def main(argv: list[str]) -> int:
    repo = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parents[1]
    problems, n = check(repo)
    for p in problems:
        print(f"RUNTIME DDL: {p}")
    if not problems:
        print(f"Runtime DDL guard: OK ({n} runtime modules, {len(OFFLINE_ALLOWED)} allow-listed offline scripts)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
