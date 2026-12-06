"""Phase 1 release blocker: re-projection idempotency of the evidence store.

Every scenario snapshots, per deal, the number of statements, statement versions, evidence
rows, links, audit events, coverage assessments, sources and run-item mappings, before and
after. Expected:
  * identical evidence creates no statement versions, evidence rows, links, audit events or
    coverage snapshots;
  * changed source content creates new versions (only where content changed);
  * analyst overrides are never silently overwritten.
Run-item mappings (which statement each item id of a NEW run maps to) and a source row for a
NEW document version are expected records, not duplicates; they are reported separately.

With IDEMPOTENCY_REPORT=<path>, the before/after counts are written to that JSON file
(docs/PHASE1_RESULTS.md reproduces them).
"""
import json
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

import db.models as m
from agent_runtime import tools as T
from blobstore import store as bs
from blobstore.store import LocalBlobStore
from core.config import settings
from diligence import store as dstore
from docintel.service import DocumentService
from evidence.project import project_stage
from evidence.store import EvidenceStore
from tests.conftest import TestingSessionLocal
from tests.support import database as testdb
from tests.support import synthetic_dataroom as DR
from tests.support.diligence_fakes import RuleBasedAnalyst
from tests.test_diligence_workflow import api, completed, deal, gateway, make_tenant, start, work  # noqa: F401
from tests.test_evidence_store import FIN_V2, _assess, _current, _financial, _run, _save_and_project, corvana  # noqa: F401

REPORT: dict = {}
SQL = {
    "statements": "SELECT count(*) FROM ev_statements WHERE decision_id = :d",
    "versions": "SELECT count(*) FROM ev_statement_versions v JOIN ev_statements s ON s.id = v.statement_id "
                "WHERE s.decision_id = :d",
    "evidence": "SELECT count(*) FROM ev_evidence e JOIN ev_statement_versions v ON v.id = e.version_id "
                "JOIN ev_statements s ON s.id = v.statement_id WHERE s.decision_id = :d",
    "links": "SELECT count(*) FROM ev_links WHERE decision_id = :d",
    "events": "SELECT count(*) FROM ev_events WHERE decision_id = :d",
    "assessments": "SELECT count(*) FROM ev_assessments WHERE decision_id = :d",
    "sources": "SELECT count(*) FROM ev_sources WHERE decision_id = :d",
    "run_items": "SELECT count(*) FROM ev_run_items r JOIN ev_statements s ON s.id = r.statement_id "
                 "WHERE s.decision_id = :d",
}
CORE = ("statements", "versions", "evidence", "links", "events", "assessments")


def counts(decision_id: int) -> dict:
    s = TestingSessionLocal()
    try:
        return {k: s.execute(text(q), {"d": decision_id}).scalar() for k, q in SQL.items()}
    finally:
        s.close()


def record(name: str, before: dict, after: dict, note: str = "") -> None:
    REPORT[name] = {"before": before, "after": after,
                    "delta": {k: after[k] - before[k] for k in before}, "note": note}
    path = os.environ.get("IDEMPOTENCY_REPORT")
    if path:
        existing = json.load(open(path)) if os.path.exists(path) else {}
        existing.update(REPORT)
        json.dump(existing, open(path, "w"), indent=2, sort_keys=True)


def unchanged(before, after, keys=CORE):
    return {k: (before[k], after[k]) for k in keys if before[k] != after[k]}


def _run_row(run_id):
    s = TestingSessionLocal()
    run = s.query(m.DiligenceRun).filter_by(public_id=run_id).one()
    return s, run


# --------------------------------------------------------------------------- 1. same output twice
def test_projecting_the_same_workflow_output_twice_changes_nothing(completed):
    dec = completed.deal.a.decision
    before = counts(dec)
    s, run = _run_row(completed.run_id)
    for _ in range(2):
        for row in dstore.stage_rows(s, run):
            project_stage(s, run, row.stage, row.output)
        s.commit()
    s.close()
    after = counts(dec)
    record("1_same_workflow_output_projected_twice", before, after)
    assert unchanged(before, after, tuple(SQL)) == {}


# --------------------------------------------------------------------------- 2. re-run completed stages
def test_rerunning_completed_stages_through_the_worker_tool_changes_nothing(completed):
    """Exactly what a duplicated or replayed job does: diligence_save_stage for stages that
    already exist (the stage record is kept; projection and coverage replay)."""
    dec = completed.deal.a.decision
    before = counts(dec)
    s, run = _run_row(completed.run_id)
    ctx = SimpleNamespace(db=s, workspace_id=run.workspace_id, decision_id=run.decision_id, job_id="replay")
    for row in dstore.stage_rows(s, run):
        T.diligence_save_stage(ctx, run.public_id, row.stage, row.seq, row.output, row.model)
    s.close()
    after = counts(dec)
    record("2_completed_stages_re_run_via_worker_tool", before, after)
    assert unchanged(before, after, tuple(SQL)) == {}


# --------------------------------------------------------------------------- 3. worker restart / job replay
def test_worker_restart_replaying_an_existing_job_changes_nothing(completed):
    dec = completed.deal.a.decision
    before = counts(dec)
    s, run = _run_row(completed.run_id)
    job_id, run_pk = run.job_id, run.id
    s.close()
    eng = create_engine(testdb.owner_url(), poolclass=NullPool)
    with eng.begin() as c:    # the worker died mid-job: its lease has expired
        c.execute(text("UPDATE agent_jobs SET status = 'running', lease_owner = 'dead-worker', "
                       "lease_expires_at = now() - interval '1 hour' WHERE id = :j"), {"j": job_id})
        c.execute(text("UPDATE diligence_runs SET status = 'running' WHERE id = :r"), {"r": run_pk})
    eng.dispose()
    gw, provider = gateway()
    work(gw)
    s, run = _run_row(completed.run_id)
    job = s.get(m.AgentJob, job_id)
    assert (job.status, run.status) == ("succeeded", "succeeded") and provider.calls == []   # nothing re-run
    s.close()
    after = counts(dec)
    record("3_worker_restart_replays_existing_job", before, after)
    assert unchanged(before, after, tuple(SQL)) == {}


def test_interrupted_and_resumed_run_records_exactly_what_an_uninterrupted_run_does(deal, monkeypatch):
    a, b = deal.a, deal.b
    for name, data in DR.files():
        s = TestingSessionLocal()
        DocumentService(s).ingest(b.user, b.decision, name, data)
        s.close()
    gw, _ = gateway()
    start(a)
    work(gw)
    original = RuleBasedAnalyst._founders

    def crash(self):
        raise RuntimeError("worker crashed")

    monkeypatch.setattr(RuleBasedAnalyst, "_founders", crash)
    run_b = start(b)
    work(gw)
    monkeypatch.setattr(RuleBasedAnalyst, "_founders", original)
    s = TestingSessionLocal()
    dstore.resume_run(s, b.user, dstore.get_run(s, run_b))
    s.close()
    work(gw)
    ca, cb = counts(a.decision), counts(b.decision)
    record("3b_interrupted_and_resumed_vs_uninterrupted", ca, cb, "before = uninterrupted deal, after = resumed deal")
    assert unchanged(ca, cb, tuple(SQL)) == {}


# --------------------------------------------------------------------------- 4. same document again
def test_same_documents_uploaded_again_and_rerun_create_no_new_versions(completed):
    a = completed.deal.a
    before = counts(a.decision)
    for name, data in DR.files():                  # identical bytes: the same document version
        s = TestingSessionLocal()
        v = DocumentService(s).ingest(a.user, a.decision, name, data)
        assert v.version_no == 1
        s.close()
    gw, _ = gateway()
    run2 = start(a)
    work(gw)
    after = counts(a.decision)
    s, run = _run_row(run2)
    assert run.status == "succeeded"
    s.close()
    record("4_same_documents_again_and_second_run", before, after,
           "run_items: the new run's item ids mapped to the existing statements (expected)")
    assert unchanged(before, after, CORE + ("sources",)) == {}
    assert after["run_items"] == 2 * before["run_items"]


# --------------------------------------------------------------------------- 5. reprocess unchanged
@pytest.fixture
def blobs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    bs.set_blob_store_for_tests(LocalBlobStore(tmp_path / "blobs"))
    yield
    bs.set_blob_store_for_tests(None)


def test_reprocessing_identical_bytes_creates_no_new_statement_versions(clean_db, blobs):
    s = TestingSessionLocal()
    t = make_tenant(s, "rp")
    s.commit()
    s.close()
    fin = None
    for name, data in DR.files():
        s = TestingSessionLocal()
        v = DocumentService(s).ingest(t.user, t.decision, name, data)
        if name.endswith(".xlsx"):
            fin = v.public_id
        s.close()
    gw, _ = gateway()
    work(gw, limit=20)                               # asynchronous ingestion (stored originals)
    start(t)
    work(gw)
    before = counts(t.decision)
    s = TestingSessionLocal()
    v2 = DocumentService(s).reprocess(t.user, fin)
    assert v2.version_no == 2
    s.close()
    work(gw, limit=20)
    run2 = start(t)
    work(gw)
    s, run = _run_row(run2)
    assert run.status == "succeeded"
    used = {o for r in dstore.stage_rows(s, run) for o in (r.output.get("sources") or {}).values()
            if o["filename"].endswith(".xlsx")}
    s.close()
    after = counts(t.decision)
    record("5_reprocessed_identical_bytes_and_rerun", before, after,
           "sources +1: the reprocessed document version is a new source record; run_items: the new run")
    assert unchanged(before, after) == {}
    assert after["sources"] == before["sources"] + 1


# --------------------------------------------------------------------------- 6. genuinely changed
def test_genuinely_changed_extraction_creates_versions_only_where_content_changed(client, corvana):
    s, h, did, ws, user = corvana
    run1 = _run(s, user, did, ws)
    _save_and_project(s, run1, _financial(s, did))
    run1.status = "succeeded"
    s.commit()
    before = counts(did)
    store = EvidenceStore(s, ws, did)
    v_before = {st.stmt_key: v.version_no for st, v in _current(store).values()}
    r = client.post(f"/api/v2/decisions/{did}/documents", headers=h, data={"provenance": "record"},
                    files={"file": ("Corvana_financials.xlsx", FIN_V2, "application/octet-stream")})
    assert r.json()["version_no"] == 2
    run2 = _run(s, user, did, ws)
    _save_and_project(s, run2, _financial(s, did, restated=True))
    after = counts(did)
    s.expire_all()
    changed = {st.stmt_key for st, v in _current(store).values() if v.version_no != v_before.get(st.stmt_key)}
    record("6_genuinely_changed_extraction", before, after,
           "new versions: " + ", ".join(sorted(k.rsplit(":", 1)[0] if k.startswith("figure") else k for k in changed)))
    # the restated workbook row changed (FY2023 restated; the FY2022 figure's quoted row changed
    # with it) and the growth metric computed from it changed. Nothing else.
    assert {k.rsplit(":", 1)[0] if k.startswith("figure") else k for k in changed} == \
        {"figure:revenue:FY2022", "figure:revenue:FY2023", "metric:revenue_growth:FY2023"}
    assert after["versions"] - before["versions"] == 3
    assert after["evidence"] - before["evidence"] == 2           # one quote per new figure version
    assert after["statements"] == before["statements"]
    for st, v in _current(store).values():
        if st.stmt_key in changed:
            assert v.supersedes_id and v.change_reason
    assert after["events"] - before["events"] == 1               # one "stage_projected" (genuine change)


# --------------------------------------------------------------------------- 7. analyst override
def test_analyst_override_survives_reprojection_of_the_original_extraction(client, corvana):
    s, h, did, ws, user = corvana
    run1 = _run(s, user, did, ws)
    out = _financial(s, did)
    _save_and_project(s, run1, out)
    store = EvidenceStore(s, ws, did)
    st, v = next(x for x in _current(store, "figure:revenue:FY2023").values()
                 if x[1].classification == "verified_fact")
    assert client.post(f"/api/v2/statements/{st.public_id}/classification", headers=h,
                       json={"classification": "management_claim", "reason": "forecast, not actuals"}).status_code == 200
    before = counts(did)
    for _ in range(2):                                           # same run, twice
        project_stage(s, run1, "financial", out)
        s.commit()
    run1.status = "succeeded"
    s.commit()
    run2 = _run(s, user, did, ws)                                # and a new run with the same extraction
    _save_and_project(s, run2, out)
    _assess(s, run2)
    after = counts(did)
    record("7_analyst_override_then_original_reprojected", before, after,
           "run_items: the new run; assessments: the first coverage assessment of this deal")
    assert unchanged(before, after, ("statements", "versions", "evidence", "links", "events")) == {}
    s.expire_all()
    cur = EvidenceStore(s, ws, did).latest(st.id)
    assert cur.classification == "management_claim" and cur.origin == "analyst"


def test_analyst_no_op_actions_record_nothing(client, corvana):
    s, h, did, ws, user = corvana
    run1 = _run(s, user, did, ws)
    _save_and_project(s, run1, _financial(s, did))
    store = EvidenceStore(s, ws, did)
    (a, _), (b, _) = list(_current(store, "figure:revenue:FY2023").values())[:2]
    assert client.post(f"/api/v2/statements/{a.public_id}/verification", headers=h,
                       json={"status": "analyst_verified", "reason": "checked bank statements"}).status_code == 200
    assert client.post(f"/api/v2/statements/{a.public_id}/links", headers=h,
                       json={"to": b.public_id, "relation": "related"}).status_code == 201
    before = counts(did)
    client.post(f"/api/v2/statements/{a.public_id}/verification", headers=h,
                json={"status": "analyst_verified", "reason": "checked again"})
    client.post(f"/api/v2/statements/{a.public_id}/links", headers=h, json={"to": b.public_id, "relation": "related"})
    client.post(f"/api/v2/statements/{a.public_id}/classification", headers=h,
                json={"classification": EvidenceStore(s, ws, did).latest(a.id).classification, "reason": "same"})
    client.post(f"/api/v2/decisions/{did}/coverage/assess", headers=h)
    client.post(f"/api/v2/decisions/{did}/coverage/assess", headers=h)
    after = counts(did)
    record("8_analyst_no_op_actions", before, after, "assessments +1: the first assess after the run")
    assert unchanged(before, after, ("statements", "versions", "evidence", "links", "events")) == {}
    assert after["assessments"] - before["assessments"] <= 1     # the second assess is identical
