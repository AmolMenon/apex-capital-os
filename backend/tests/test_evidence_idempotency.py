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


_OPEN = []


def _run_row(run_id):
    s = TestingSessionLocal()
    _OPEN.append(s)
    run = s.query(m.DiligenceRun).filter_by(public_id=run_id).one()
    return s, run


@pytest.fixture(autouse=True)
def _close_sessions():
    yield
    while _OPEN:          # never leave a transaction open (it would block the per-test TRUNCATE)
        _OPEN.pop().close()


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
def test_identical_bytes_uploaded_again_are_the_same_document_version(client, corvana):
    s, h, did, ws, user = corvana
    run1 = _run(s, user, did, ws)
    _save_and_project(s, run1, _financial(s, did))
    run1.status = "succeeded"
    s.commit()
    before = counts(did)
    from tests.test_evidence_store import DOCS
    for name, (data, prov) in DOCS.items():        # exactly the same bytes
        r = client.post(f"/api/v2/decisions/{did}/documents", headers=h, data={"provenance": prov},
                        files={"file": (name, data, "application/octet-stream")})
        assert r.json()["version_no"] == 1
    run2 = _run(s, user, did, ws)
    _save_and_project(s, run2, _financial(s, did))
    after = counts(did)
    record("4a_identical_bytes_uploaded_again_and_rerun", before, after,
           "run_items: the new run's item ids mapped to the existing statements (expected)")
    assert unchanged(before, after, CORE + ("sources",)) == {}


def test_resaved_documents_with_unchanged_text_create_no_new_statement_versions(completed):
    """Office files regenerated with the same content have different bytes (embedded timestamps):
    a new document version, but the evidence text is unchanged."""
    a = completed.deal.a
    before = counts(a.decision)
    versions = []
    for name, data in DR.files():                  # same content, new bytes (metadata only)
        s = TestingSessionLocal()
        try:
            versions.append(DocumentService(s).ingest(a.user, a.decision, name, _resave(name, data)).version_no)
        finally:
            s.close()
    assert versions == [2] * len(versions)
    gw, _ = gateway()
    run2 = start(a)
    work(gw)
    after = counts(a.decision)
    s, run = _run_row(run2)
    assert run.status == "succeeded"
    chained = s.query(m.EvSource).filter(m.EvSource.decision_id == a.decision,
                                         m.EvSource.supersedes_source_id.isnot(None)).count()
    record("4b_resaved_unchanged_documents_and_second_run", before, after,
           f"sources +{after['sources'] - before['sources']}: new document versions, each linked to the "
           "previous version's source; run_items: the new run")
    assert unchanged(before, after) == {}
    assert after["sources"] > before["sources"] and chained == after["sources"] - before["sources"]
    assert after["run_items"] == 2 * before["run_items"]


def _resave(name: str, data: bytes) -> bytes:
    """The same document saved again: identical text, different file metadata, so the bytes always
    differ (regenerating the files is not enough: their timestamps have one-second resolution)."""
    import io

    out = io.BytesIO()
    if name.endswith(".docx"):
        import docx

        d = docx.Document(io.BytesIO(data))
        d.core_properties.revision, d.core_properties.author = 7, "resaved by the company"
        d.save(out)
    elif name.endswith(".pptx"):
        from pptx import Presentation

        p = Presentation(io.BytesIO(data))
        p.core_properties.revision, p.core_properties.author = 7, "resaved by the company"
        p.save(out)
    else:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data))
        wb.properties.creator, wb.properties.lastModifiedBy = "resaved by the company", "resaved by the company"
        wb.save(out)
    assert out.getvalue() != data
    return out.getvalue()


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
    try:
        v2_no = DocumentService(s).reprocess(t.user, fin).version_no
    finally:
        s.close()
    assert v2_no == 2
    work(gw, limit=20)
    run2 = start(t)
    work(gw)
    s, run = _run_row(run2)
    assert run.status == "succeeded"
    used = {o["version_no"] for r in dstore.stage_rows(s, run) for o in (r.output.get("sources") or {}).values()
            if o["filename"].endswith(".xlsx")}
    assert used == {2}                               # run 2 quoted the reprocessed version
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
    doc_id = r.json()["document_id"]
    run2 = _run(s, user, did, ws)
    _save_and_project(s, run2, _financial(s, did, restated=True))
    after = counts(did)
    s.expire_all()
    short = lambda k: k.rsplit(":", 1)[0] if k.startswith("figure") else k      # noqa: E731
    changed = {st.stmt_key for st, v in _current(store).values() if v.version_no != v_before.get(st.stmt_key)}
    record("6_genuinely_changed_extraction", before, after,
           "new versions: " + ", ".join(sorted(short(k) for k in changed)) + "; COGS row unchanged: no new version; "
           "sources +1: the new workbook version (linked to version 1)")
    # the restated revenue row changed (FY2023 restated; the FY2022 figure quotes the same row) and the
    # growth metric computed from it changed. The unchanged COGS row did not.
    assert {short(k) for k in changed} == {"figure:revenue:FY2022", "figure:revenue:FY2023",
                                           "metric:revenue_growth:FY2023"}
    assert after["versions"] - before["versions"] == 3
    assert after["evidence"] - before["evidence"] == 2           # one quote per new figure version
    assert after["statements"] == before["statements"]
    assert after["events"] - before["events"] == 1               # one "stage_projected" (genuine change)
    for st, v in _current(store).values():
        if st.stmt_key in changed:
            assert v.supersedes_id and v.change_reason
    # traceability between the two document versions
    cmp = client.get(f"/api/v2/decisions/{did}/documents/{doc_id}/evidence-comparison?from_version=1&to_version=2",
                     headers=h).json()
    assert cmp["to"]["supersedes_source"] == cmp["from"]["source"] and not cmp["identical_bytes"]
    by = {short(i["key"]): i for i in cmp["evidence"]}
    cogs = by["figure:cogs:FY2023"]
    assert cogs["status"] == "unchanged" and cogs["new"]["location"].startswith("P&L!")    # still traceable
    rev = by["figure:revenue:FY2023"]
    assert rev["status"] == "changed" and (rev["old"]["value"], rev["new"]["value"]) == ("1800000", "1750000")
    assert rev["old"]["quote"] != rev["new"]["quote"]
    assert cmp["summary"] == {"unchanged": 1, "changed": 2, "missing": 0}
    assert client.get(f"/api/v2/decisions/{did}/documents/{doc_id}/evidence-comparison?from_version=1"
                      f"&to_version=9", headers=h).status_code == 404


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
    s.expire_all()
    store = EvidenceStore(s, ws, did)
    new = [(x.stmt_key, v.version_no) for x in store.statements() for v in [store.latest(x.id)]
           if v.created_at and v.version_no > 1 and v.origin == "calculation"]
    record("7_analyst_override_then_original_reprojected", before, after,
           "versions +1 / events +1: revenue_growth re-versioned once because the analyst reclassified one of "
           "its inputs (inputs_verified true -> false, confidence high -> medium): a genuine downstream change. "
           "The overridden statement itself: unchanged. run_items: the new run; assessments: first assessment")
    cur = store.latest(st.id)
    assert cur.classification == "management_claim" and cur.origin == "analyst"   # override intact
    assert after["versions"] - before["versions"] == 1 and after["evidence"] == before["evidence"]
    growth = store.latest(next(x.id for x in store.statements() if x.stmt_key == "metric:revenue_growth:FY2023"))
    assert growth.attributes["inputs_verified"] is False and growth.confidence == "medium"
    assert ("metric:revenue_growth:FY2023", growth.version_no) in new
    again_before = counts(did)
    project_stage(s, run2, "financial", out)                  # replaying once more: nothing
    s.commit()
    assert unchanged(again_before, counts(did), tuple(SQL)) == {}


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


def test_analyst_override_survives_reprocessing_of_a_changed_document(client, corvana):
    """An override on evidence whose text did not change survives a new document version; an
    override on evidence that DID change is not silently replaced (new version, flagged)."""
    s, h, did, ws, user = corvana
    run1 = _run(s, user, did, ws)
    _save_and_project(s, run1, _financial(s, did))
    run1.status = "succeeded"
    s.commit()
    store = EvidenceStore(s, ws, did)
    cogs = next(st for st, v in _current(store, "figure:cogs:FY2023").values())
    rev = next(st for st, v in _current(store, "figure:revenue:FY2023").values()
               if v.classification == "verified_fact")
    for st in (cogs, rev):
        assert client.post(f"/api/v2/statements/{st.public_id}/verification", headers=h,
                           json={"status": "analyst_verified", "reason": "tied to the bank statements"}).status_code == 200
    n_cogs = EvidenceStore(s, ws, did).latest(cogs.id).version_no
    client.post(f"/api/v2/decisions/{did}/documents", headers=h, data={"provenance": "record"},
                files={"file": ("Corvana_financials.xlsx", FIN_V2, "application/octet-stream")})
    run2 = _run(s, user, did, ws)
    _save_and_project(s, run2, _financial(s, did, restated=True))
    s.expire_all()
    st2 = EvidenceStore(s, ws, did)
    c = st2.latest(cogs.id)
    assert (c.version_no, c.origin, c.verification) == (n_cogs, "analyst", "analyst_verified")
    r = st2.latest(rev.id)
    assert r.origin == "extraction" and r.attributes.get("analyst_review_required") is True
    assert any(e.action == "extraction_changed_after_review" for e in st2.events(rev.id))


def test_concurrent_projections_of_the_same_output_cannot_duplicate_records(corvana):
    import threading

    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    out = _financial(s, did)
    row = dstore.save_stage(s, run, "financial", 6, out, "test")
    s.commit()
    run_pk = run.id
    barrier, errors = threading.Barrier(4), []

    def worker():
        x = TestingSessionLocal()
        try:
            r = x.get(m.DiligenceRun, run_pk)
            barrier.wait()
            project_stage(x, r, "financial", row.output)
            x.commit()
        except Exception as exc:          # noqa: BLE001
            errors.append(repr(exc))
            x.rollback()
        finally:
            x.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    concurrent = counts(did)
    project_stage(s, run, "financial", row.output)        # and once more, sequentially
    s.commit()
    again = counts(did)
    record("9_four_concurrent_projections_then_one_more", concurrent, again,
           "before = after four simultaneous projections of the same output")
    assert unchanged(concurrent, again, tuple(SQL)) == {}
    store = EvidenceStore(s, ws, did)
    assert all(v.version_no <= 2 for v in store.latest_many().values())   # 1 extraction (+1 dispute rule)
    keys = [st.stmt_key for st in store.statements()]
    assert len(keys) == len(set(keys))
