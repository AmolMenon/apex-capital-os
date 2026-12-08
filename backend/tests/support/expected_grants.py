"""Expected privileges of the runtime database role, per stage (Phase 1 plan §J).

The catalog test (tests/test_expected_grants.py) compares the live Postgres
catalog with this specification, so any grant drift (a new privilege, a missing
one, a new table without a decision) fails CI. Later stages add their rows here
as grants tighten (e.g. Stage 1.1 makes the workspace tables SELECT-only).
"""

STAGE = "1.0b"

# Default for every application table not listed below.
DEFAULT_TABLE_PRIVILEGES = frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"})

# Tables with a non-default privilege set.
TABLE_PRIVILEGES = {
    # Only migrations (the owner) may write the migration version.
    "alembic_version": frozenset({"SELECT"}),
    # Phase 2: append-only audit trail and LLM ledger.
    "agent_job_events": frozenset({"SELECT", "INSERT"}),
    "llm_calls": frozenset({"SELECT", "INSERT"}),
    # Phase 2b: limits are operator-set; usage rows are never deleted by the app.
    "workspace_budgets": frozenset({"SELECT"}),
    "workspace_usage": frozenset({"SELECT", "INSERT", "UPDATE"}),
    # Phase 3A: extracted evidence and version history are never deleted by the app.
    "doc_versions": frozenset({"SELECT", "INSERT", "UPDATE"}),
    # Phase 3B: segments are immutable evidence (also enforced by trigger).
    "doc_segments": frozenset({"SELECT", "INSERT"}),
    # Phase 4: runs are never deleted by the app; stage results are an insert-only audit record.
    "diligence_runs": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "diligence_stage_results": frozenset({"SELECT", "INSERT"}),
    # Phase 4B: append-only audit trail of diligence runs.
    "diligence_run_events": frozenset({"SELECT", "INSERT"}),
    # Consumer intelligence: collected evidence and configuration are never deleted by the
    # app; health observations and the audit trail are append-only.
    **{t: frozenset({"SELECT", "INSERT", "UPDATE"}) for t in (
        "ci_companies", "ci_terms", "ci_subscriptions", "ci_allowlist", "ci_batches", "ci_items", "ci_rate_state",
        "ci_apify_actors", "ci_apify_runs")},
    "ci_source_health": frozenset({"SELECT", "INSERT"}),
    "ci_events": frozenset({"SELECT", "INSERT"}),
    # Pilot: rule-based consumer analysis and per-run consumer snapshots are append-only.
    "ci_item_analysis": frozenset({"SELECT", "INSERT"}),
    "diligence_consumer_snapshots": frozenset({"SELECT", "INSERT"}),
    # Report platform Phase 1: the evidence store is append-only (corrections are new
    # statement versions or audit events; also enforced by trigger).
    **{t: frozenset({"SELECT", "INSERT"}) for t in (
        "ev_sources", "ev_statements", "ev_statement_versions", "ev_evidence", "ev_links", "ev_run_items",
        "ev_events", "ev_assessments", "ev_coverage")},
    # Report platform Phase 2 Step 2.1: financial ingestion is append-only (new fact, mapping and
    # policy versions and new runs; also enforced by trigger).
    **{t: frozenset({"SELECT", "INSERT"}) for t in (
        "fin_policies", "fin_entities", "fin_label_mappings", "fin_ingest_runs", "fin_tables", "fin_facts",
        "fin_ingest_issues")},
    # Delivery sprint: discovery runs, collection jobs and IC reports carry status (no delete);
    # review metadata and report sections are append-only (versions).
    **{t: frozenset({"SELECT", "INSERT", "UPDATE"}) for t in ("ci_discovery_runs", "ci_collection_jobs", "ic_reports")},
    **{t: frozenset({"SELECT", "INSERT"}) for t in ("ci_review_meta", "ic_report_sections")},
    # Collection-specific approvals are reserved once per live collection and never changed (append-only).
    "ci_approval_reservations": frozenset({"SELECT", "INSERT"}),
    # Deal workspace: records carry status and are never deleted; notes and activity are append-only.
    **{t: frozenset({"SELECT", "INSERT", "UPDATE"}) for t in (
        "deal_profiles", "deal_team_members", "deal_people", "deal_tasks")},
    **{t: frozenset({"SELECT", "INSERT"}) for t in ("deal_notes", "deal_activity")},
    # Financial engine: model versions, calculation runs and calculations are append-only.
    **{t: frozenset({"SELECT", "INSERT"}) for t in ("fin_models", "fin_calc_runs", "fin_calculations")},
    "doc_classifications": frozenset({"SELECT", "INSERT"}),
    "market_competitors": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "deal_risks": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "ic_report_reviews": frozenset({"SELECT", "INSERT"}),
    "research_runs": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "research_sources": frozenset({"SELECT", "INSERT", "UPDATE"}),
    "research_source_reviews": frozenset({"SELECT", "INSERT"}),
    "doc_exclusions": frozenset({"SELECT", "INSERT"}),
    "specialist_review_actions": frozenset({"SELECT", "INSERT"}),
}

# Privileges that must never be held on any table by the runtime role.
FORBIDDEN_TABLE_PRIVILEGES = frozenset({"TRUNCATE", "REFERENCES", "TRIGGER"})

SEQUENCE_PRIVILEGES = frozenset({"USAGE", "SELECT"})

# Role attributes: all must be false.
FORBIDDEN_ROLE_ATTRIBUTES = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")
