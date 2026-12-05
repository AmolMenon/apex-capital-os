#!/usr/bin/env python3
"""Privileged-workflow lint (Phase 1 plan §M E-3/E-5/E-6; Stage 1.0b).

Every workflow in .github/workflows:
  W1  never uses ``pull_request_target``;
  W2  privileged secrets (MIGRATION_DATABASE_URL, OPS_DATABASE_URL,
      AUDIT_READER_DATABASE_URL, APEX_*_PASSWORD, LLM provider API keys) appear only
      in PRIVILEGED files.

Each privileged workflow (db-migrate.yml, db-ops.yml, llm-smoke.yml, diligence-eval.yml):
  P1  is triggered by ``workflow_dispatch`` only;
  P2  declares top-level ``permissions: {}`` and job permissions within
      {contents: read, actions: read};
  P3  every job is gated: ``if`` requires the workflow's enable variable == 'true'
      and github.ref == 'refs/heads/main';
  P4  every job runs on the expected runner (DB workflows: [self-hosted, apex-db-private]);
  P5  every job uses the expected protected environment (``<env>-migrate`` / ``<env>-ops``)
      and the environment input is a closed choice from ALLOWED_ENVIRONMENTS;
  P6  every ``uses:`` is pinned to a full 40-character commit SHA;
  P7  no ``run:`` contains a ``${{ }}`` expression (inputs reach scripts only via env);
  P8  every input is a ``choice`` except the documented free-text ones, which are
      only passed through ``env``;
  P9  checkout uses ``persist-credentials: false``; no ``continue-on-error``;
      a non-cancelling concurrency group is set.

Usage: python scripts/check_db_workflows.py [workflows_dir]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
PRIVILEGED = {
    "db-migrate.yml": {"environment": "${{ inputs.environment }}-migrate", "free_text": set(),
                       "runner": ["self-hosted", "apex-db-private"], "gate": "vars.APEX_DB_WORKFLOWS_ENABLED == 'true'",
                       "env_input": True},
    "db-ops.yml": {"environment": "${{ inputs.environment }}-ops", "free_text": {"reason"},
                   "runner": ["self-hosted", "apex-db-private"], "gate": "vars.APEX_DB_WORKFLOWS_ENABLED == 'true'",
                   "env_input": True},
    # Phase 2b: live provider smoke test. No database access, so a GitHub-hosted runner.
    "llm-smoke.yml": {"environment": "llm-smoke", "free_text": set(), "runner": ["ubuntu-latest"],
                      "gate": "vars.APEX_LLM_SMOKE_ENABLED == 'true'", "env_input": False},
    # Phase 4B: live-model evaluation on the synthetic dataset (throwaway service DB).
    "diligence-eval.yml": {"environment": "diligence-eval", "free_text": set(), "runner": ["ubuntu-latest"],
                           "gate": "vars.APEX_DILIGENCE_EVAL_ENABLED == 'true'", "env_input": False},
}
ALLOWED_ENVIRONMENTS = {"staging"}
ALLOWED_JOB_PERMISSIONS = {"contents": "read", "actions": "read"}
PRIVILEGED_SECRET = re.compile(
    r"secrets\.(MIGRATION_DATABASE_URL|OPS_DATABASE_URL|AUDIT_READER_DATABASE_URL|APEX_\w*PASSWORD"
    r"|ANTHROPIC_API_KEY|OPENAI_API_KEY|GEMINI_API_KEY)")
SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")
GATE_REF = "github.ref == 'refs/heads/main'"


def _on(doc):
    # PyYAML parses the bare key `on` as boolean True.
    return doc.get("on", doc.get(True))


def check_privileged(name: str, doc: dict) -> list[str]:
    rules = PRIVILEGED[name]
    p: list[str] = []
    on = _on(doc)
    triggers = set(on) if isinstance(on, dict) else {on} if isinstance(on, str) else set(on or [])
    if triggers != {"workflow_dispatch"}:
        p.append(f"P1 triggers must be workflow_dispatch only, got {sorted(map(str, triggers))}")
    inputs = ((on or {}).get("workflow_dispatch") or {}).get("inputs") or {} if isinstance(on, dict) else {}
    env_input = inputs.get("environment") or {}
    if rules["env_input"] and (env_input.get("type") != "choice" or not env_input.get("options")
                               or not set(env_input.get("options") or []) <= ALLOWED_ENVIRONMENTS):
        p.append(f"P5 'environment' input must be a choice within {sorted(ALLOWED_ENVIRONMENTS)}")
    for key, spec in inputs.items():
        if key not in rules["free_text"] and (spec or {}).get("type") != "choice":
            p.append(f"P8 input '{key}' must be type: choice")
    if doc.get("permissions") != {}:
        p.append("P2 top-level permissions must be {}")
    conc = doc.get("concurrency")
    if not isinstance(conc, dict) or conc.get("cancel-in-progress") is not False:
        p.append("P9 concurrency with cancel-in-progress: false is required")
    for job_name, job in (doc.get("jobs") or {}).items():
        where = f"job {job_name}"
        perms = job.get("permissions")
        if not isinstance(perms, dict) or any(ALLOWED_JOB_PERMISSIONS.get(k) != v for k, v in perms.items()):
            p.append(f"P2 {where}: permissions must be a subset of {ALLOWED_JOB_PERMISSIONS}")
        cond = str(job.get("if", ""))
        if rules["gate"] not in cond or GATE_REF not in cond or "||" in cond:
            p.append(f"P3 {where}: if must require {rules['gate']} && {GATE_REF}")
        runs_on = job.get("runs-on")
        if (runs_on if isinstance(runs_on, list) else [runs_on]) != rules["runner"]:
            p.append(f"P4 {where}: runs-on must be {rules['runner']}")
        if job.get("environment") != rules["environment"]:
            p.append(f"P5 {where}: environment must be '{rules['environment']}'")
        if "continue-on-error" in job:
            p.append(f"P9 {where}: continue-on-error is not allowed")
        for i, step in enumerate(job.get("steps") or []):
            sw = f"{where} step {i + 1}"
            uses = step.get("uses")
            if uses and not SHA_PIN.match(uses.split(" ")[0]):
                p.append(f"P6 {sw}: '{uses}' must be pinned to a 40-character commit SHA")
            if uses and uses.startswith("actions/checkout@") and (step.get("with") or {}).get(
                    "persist-credentials") is not False:
                p.append(f"P9 {sw}: checkout must set persist-credentials: false")
            if "${{" in str(step.get("run", "")):
                p.append(f"P7 {sw}: run: must not contain ${{{{ }}}} expressions; pass values via env")
            if "continue-on-error" in step:
                p.append(f"P9 {sw}: continue-on-error is not allowed")
    return p


def check(workflows: Path) -> list[str]:
    problems: list[str] = []
    seen = set()
    for path in sorted(list(workflows.glob("*.yml")) + list(workflows.glob("*.yaml"))):
        raw = path.read_text()
        doc = yaml.safe_load(raw) or {}
        on = _on(doc)
        if "pull_request_target" in (on if isinstance(on, (dict, list)) else [on]):
            problems.append(f"{path.name}: W1 pull_request_target is not allowed")
        if path.name in PRIVILEGED:
            seen.add(path.name)
            problems += [f"{path.name}: {x}" for x in check_privileged(path.name, doc)]
        elif PRIVILEGED_SECRET.search(raw):
            problems.append(f"{path.name}: W2 privileged secrets may only be used in {sorted(PRIVILEGED)}")
    for missing in sorted(set(PRIVILEGED) - seen):
        problems.append(f"{missing}: expected privileged workflow is missing")
    return problems


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    workflows = Path(argv[1]) if len(argv) > 1 else REPO / ".github" / "workflows"
    problems = check(workflows)
    for p in problems:
        print(f"DB WORKFLOWS: {p}")
    if not problems:
        print(f"Privileged workflow lint: OK ({workflows})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
