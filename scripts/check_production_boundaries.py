#!/usr/bin/env python3
"""
Production-boundary guard (IMPLEMENTATION_ROADMAP P0, acceptance criterion 3).

Fails if test doubles, mock/fabricated data or test tooling are reachable from
the production entry points:

  * backend: every module statically reachable from ``backend/main.py``
    (all imports, including function-local ones, are followed).
  * frontend: every source file under the Next.js app, components, context,
    hooks, lib, services and types directories.

The check is static (``ast`` / text only). It never imports or runs application
code, so it is safe to run anywhere.

A small number of references are allowed *by design* because a runtime guard
already stops them serving users. Each allowance names that guard. Adding to
ALLOWED needs the same justification and should be reviewed.

Usage: python scripts/check_production_boundaries.py [repo_root]
Exit status 0 = clean, 1 = violations found.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

# --------------------------------------------------------------------------- backend rules
BACKEND_ENTRYPOINTS = ["main"]

# Test tooling that must never be imported by production code.
FORBIDDEN_IMPORT_ROOTS = {"unittest.mock", "mock", "pytest", "faker", "factory", "freezegun", "responses"}
# Local packages that are not part of the deployed application.
NON_PRODUCTION_PACKAGES = {"tests", "evaluation", "scripts"}

# Identifiers / string constants that indicate test doubles or fabricated data.
FORBIDDEN_TOKEN = re.compile(r"(?i)^(mock|mocked|deterministic|fake)|magicmock|extended_?deals|MOCK_LLM_PROVIDER")

# module -> {token: runtime guard that makes it safe}
ALLOWED: dict[str, dict[str, str]] = {
    "services.llm_provider": {
        "DeterministicTestProvider": "constructor raises unless APP_ENV=test",
        "MOCK_SCENARIO": "only read inside DeterministicTestProvider (APP_ENV=test only)",
    },
    "main": {
        "MockGitHubConnector": "behind ENABLE_DEMO_CONNECTORS (Settings forbids it outside APP_ENV=development)",
        "MockLinkedInConnector": "behind ENABLE_DEMO_CONNECTORS (development only)",
        "MockNewsConnector": "behind ENABLE_DEMO_CONNECTORS (development only)",
        "MockRegulatoryConnector": "behind ENABLE_DEMO_CONNECTORS (development only)",
        "MockRSSConnector": "behind ENABLE_DEMO_CONNECTORS (development only)",
    },
    # Consumer discovery: the synthetic Apify transport serves only runs created in mode 'mock', which
    # orchestrator.create_run refuses outside APP_ENV development/test, and runner.api_for re-checks.
    "consumer_intel.discovery.runner": {
        "FakeApifyTransport": "only for mode='mock' runs; api_for raises outside APP_ENV development/test",
        "MOCK_TOKEN": "token of the in-memory transport for mode='mock' runs (development/test only)",
    },
    "consumer_intel.discovery.orchestrator": {
        "MOCK_NOT_ALLOWED": "the error code returned when mock mode is requested outside development/test",
    },
}
# Whole modules that exist only behind a runtime gate (see ALLOWED["main"]).
GATED_MODULES = re.compile(r"^(core\.connectors\.mock_\w+|consumer_intel\.discovery\.mock_apify)$")

# --------------------------------------------------------------------------- frontend rules
FRONTEND_SOURCE_DIRS = ["app", "components", "context", "hooks", "lib", "services", "types"]
FRONTEND_FORBIDDEN = [
    (re.compile(r"""from\s+['"][^'"]*(/|^|@/)(data|e2e|__mocks__|mocks?|fixtures?)(/|['"])"""), "imports mock/fixture/test data"),
    (re.compile(r"""from\s+['"](msw|@faker-js/faker|faker|@playwright/test|vitest|jest)['"/]"""), "imports test tooling"),
    (re.compile(r"extended_?[dD]eals|extendedDeals"), "references the removed fabricated deal dataset"),
    (re.compile(r"""\b(mockData|MOCK_\w+|fakeData)\b"""), "references mock data"),
]
FRONTEND_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs"}


def _module_path(root: Path, module: str) -> Path | None:
    base = root.joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _resolve_relative(module: str, is_pkg: bool, level: int, target: str | None) -> str:
    parts = module.split(".")
    if not is_pkg:
        parts = parts[:-1]
    if level > 1:
        parts = parts[: len(parts) - (level - 1)]
    return ".".join(p for p in parts + ([target] if target else []) if p)


def _imports(tree: ast.AST, module: str, is_pkg: bool) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = _resolve_relative(module, is_pkg, node.level, node.module)
            found.append(base)
            # `from pkg import name` may import a submodule.
            found.extend(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    return [f for f in found if f]


def _tokens(tree: ast.AST) -> set[str]:
    tokens: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            tokens.add(node.id)
        elif isinstance(node, ast.Attribute):
            tokens.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            tokens.add(node.name)
        elif isinstance(node, ast.alias):
            tokens.add(node.asname or node.name.split(".")[-1])
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]+", node.value):
            tokens.add(node.value)  # environment-variable style constants
    return tokens


def check_backend(backend: Path) -> tuple[list[str], int]:
    violations: list[str] = []
    seen: set[str] = set()
    queue = list(BACKEND_ENTRYPOINTS)
    while queue:
        module = queue.pop()
        if module in seen:
            continue
        path = _module_path(backend, module)
        if path is None:
            continue  # third-party or stdlib
        seen.add(module)
        rel = path.relative_to(backend)
        if module.split(".")[0] in NON_PRODUCTION_PACKAGES:
            violations.append(f"backend/{rel}: non-production module '{module}' is reachable from main.py")
            continue
        if GATED_MODULES.match(module):
            continue  # fabricated by design; reachability is gated at runtime (see ALLOWED["main"])
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for imported in _imports(tree, module, path.name == "__init__.py"):
            root = imported.split(".")[0]
            if imported in FORBIDDEN_IMPORT_ROOTS or root in FORBIDDEN_IMPORT_ROOTS or any(
                imported.startswith(f + ".") for f in FORBIDDEN_IMPORT_ROOTS
            ):
                violations.append(f"backend/{rel}: imports test tooling '{imported}'")
            queue.append(imported)
        allowed = ALLOWED.get(module, {})
        for token in sorted(_tokens(tree)):
            if FORBIDDEN_TOKEN.search(token) and token not in allowed:
                violations.append(f"backend/{rel}: test/mock identifier '{token}' in production code")
    return violations, len(seen)


def check_frontend(frontend: Path) -> tuple[list[str], int]:
    violations: list[str] = []
    count = 0
    for d in FRONTEND_SOURCE_DIRS:
        for path in sorted((frontend / d).rglob("*")) if (frontend / d).is_dir() else []:
            if path.suffix not in FRONTEND_EXTS or "node_modules" in path.parts:
                continue
            if re.search(r"\.(test|spec)\.[jt]sx?$", path.name):
                violations.append(f"frontend/{path.relative_to(frontend)}: test file inside production source")
                continue
            count += 1
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for pattern, reason in FRONTEND_FORBIDDEN:
                    if pattern.search(line):
                        violations.append(f"frontend/{path.relative_to(frontend)}:{lineno}: {reason}")
    return violations, count


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parent.parent
    backend_violations, n_modules = check_backend(root / "backend")
    frontend_violations, n_files = check_frontend(root / "frontend")
    violations = backend_violations + frontend_violations
    print(f"Checked {n_modules} backend modules reachable from main.py and {n_files} frontend source files.")
    if n_modules == 0 or n_files == 0:
        print("ERROR: nothing was checked; is the repository root correct?")
        return 1
    for v in violations:
        print(f"VIOLATION {v}")
    if violations:
        print(f"{len(violations)} production-boundary violation(s).")
        return 1
    print("No test or mock providers reachable from production entry points (outside documented runtime gates).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
