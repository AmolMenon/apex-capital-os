#!/usr/bin/env python3
"""Render Blueprint lint (Phase 1 plan §A invariant 2, §M E-8; Stage 1.0b).

Rules for a blueprint (``API`` = the backend web service):

R1  no service uses ``fromDatabase`` (it resolves to the database *owner*);
R2  only runtime services (API, agent worker) declare database credentials
    (DATABASE_URL / *_DATABASE_URL / *PASSWORD* / PG* keys);
R3  runtime services run no migrations (alembic / migrate_runner) at start;
R4  no service holds privileged-execution credentials (MIGRATION_DATABASE_URL,
    OPS_DATABASE_URL, AUDIT_READER_DATABASE_URL, RENDER_API_KEY, GITHUB_TOKEN, GH_TOKEN);
R5  runtime services have ``autoDeploy: false`` (deploy order: migrate, then services);
R6  runtime services set ``DB_ROLE_ENFORCEMENT=enforce``;
R7  runtime services' DATABASE_URL is a dashboard secret (``sync: false``);
R8  (cutover-ready only) no database uses the free plan (no backups / PITR).

Modes:
  --mode current        /render.yaml: violations must be a subset of the documented
                        pre-cutover exceptions (PRE_CUTOVER); anything new fails.
  --mode target         deploy/render.cutover.yaml: R1-R7 must all pass.
  --mode cutover-ready  target plus R8; run at cutover, after D1/D2 are approved.

Usage: python scripts/check_render_config.py --mode {current,target,cutover-ready} [file]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
API_SERVICE = "apex-backend"
# Services that run application code against the database as the runtime role.
WORKER_SERVICE = "apex-agent-worker"
RUNTIME_SERVICES = {API_SERVICE, WORKER_SERVICE}
DB_CREDENTIAL_KEY = re.compile(r"(^|_)DATABASE_URL$|PASSWORD|^PG[A-Z]+$")
PRIVILEGED_KEYS = {"MIGRATION_DATABASE_URL", "OPS_DATABASE_URL", "AUDIT_READER_DATABASE_URL",
                   "RENDER_API_KEY", "GITHUB_TOKEN", "GH_TOKEN"}
MIGRATION_COMMAND = re.compile(r"\balembic\b|\bmigrate_runner\b")

# Known violations of the *current* /render.yaml that the Stage 1.0b cutover removes
# (by replacing it with deploy/render.cutover.yaml). New violations are not allowed.
PRE_CUTOVER = {
    ("R1", API_SERVICE), ("R3", API_SERVICE), ("R5", API_SERVICE), ("R6", API_SERVICE), ("R7", API_SERVICE),
}


def _env(service):
    return {e.get("key"): e for e in service.get("envVars", []) or [] if isinstance(e, dict)}


def violations(blueprint: dict, cutover_ready: bool = False) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    services = blueprint.get("services", []) or []
    names = [s.get("name") for s in services]
    if API_SERVICE not in names:
        found.add(("R0", f"missing service {API_SERVICE}"))
    for s in services:
        name, env = s.get("name"), _env(s)
        for key, e in env.items():
            if "fromDatabase" in e:
                found.add(("R1", name))
            if key and DB_CREDENTIAL_KEY.search(key) and name not in RUNTIME_SERVICES:
                found.add(("R2", name))
            if key in PRIVILEGED_KEYS:
                found.add(("R4", name))
        for group in s.get("envVarGroups", []) or []:
            found.add(("R4", f"{name}: env groups not allowed ({group})"))
        if name in RUNTIME_SERVICES:
            if MIGRATION_COMMAND.search(str(s.get("startCommand", ""))) or \
               MIGRATION_COMMAND.search(str(s.get("preDeployCommand", ""))):
                found.add(("R3", name))
            if s.get("autoDeploy") is not False:
                found.add(("R5", name))
            if (env.get("DB_ROLE_ENFORCEMENT") or {}).get("value") != "enforce":
                found.add(("R6", name))
            db = env.get("DATABASE_URL") or {}
            if db.get("sync") is not False or "value" in db or "fromDatabase" in db:
                found.add(("R7", name))
    if cutover_ready:
        for d in blueprint.get("databases", []) or []:
            if str(d.get("plan", "free")).lower() == "free":
                found.add(("R8", d.get("name")))
    return found


def check(path: Path, mode: str) -> list[str]:
    blueprint = yaml.safe_load(path.read_text())
    found = violations(blueprint, cutover_ready=(mode == "cutover-ready"))
    if mode == "current":
        found -= PRE_CUTOVER
    return [f"{rule}: {where}" for rule, where in sorted(found)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["current", "target", "cutover-ready"], required=True)
    ap.add_argument("file", nargs="?")
    args = ap.parse_args(argv)
    default = REPO / ("render.yaml" if args.mode == "current" else "deploy/render.cutover.yaml")
    path = Path(args.file) if args.file else default
    problems = check(path, args.mode)
    for p in problems:
        print(f"RENDER CONFIG ({args.mode}) {path.name}: {p}")
    if not problems:
        print(f"Render config ({args.mode}): OK ({path.relative_to(REPO) if path.is_relative_to(REPO) else path})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
