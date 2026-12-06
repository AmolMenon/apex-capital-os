"""Durable document infrastructure (Phase 3B) on PostgreSQL as apex_app:
stored originals, asynchronous ingestion on the job queue, processing states,
retries, failure handling, crash recovery, reprocessing, database-enforced
evidence integrity, tamper detection, vector scoring fallback, API and logs.
Synthetic documents only; the object store is a local temporary directory."""
import hashlib
import json
import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.pool import NullPool

import db.models as m
from agent_runtime.agent import default_registry
from agent_runtime.common import utcnow
from agent_runtime.service import JobService
from agent_runtime.worker import Worker
from blobstore import store as bs
from blobstore.store import BlobStoreError, LocalBlobStore
from core.config import settings
from docintel import retrieval
from docintel.service import DocumentNotFound, DocumentService, OriginalNotStored, StorageDisabled
from tests.conftest import TestingSessionLocal
from tests.support import database as testdb
from tests.support import doc_fixtures as F

SECRET = "Synthetic Co annual revenue reached 4.2 million dollars"


class Clock:
    def __init__(self):
        self.now = utcnow() + timedelta(seconds=5)   # after any job created during the test setup

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class FlakyStore(LocalBlobStore):
    """Local store whose reads fail transiently `fail_reads` times (or always)."""

    def __init__(self, root, fail_reads=0, retryable=True):
        super().__init__(root)
        self.fail_reads, self.retryable = fail_reads, retryable

    def _get(self, key):
        if self.fail_reads:
            self.fail_reads -= 1
            raise BlobStoreError("object storage read failed (SlowDown)", retryable=self.retryable)
        return super()._get(key)


@pytest.fixture
def store(tmp_path, monkeypatch):
    st = FlakyStore(tmp_path / "blobs")
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    bs.set_blob_store_for_tests(st)
    yield st
    bs.set_blob_store_for_tests(None)


@pytest.fixture
def tenants(clean_db):
    s = TestingSessionLocal()
    out = {}
    for t in ("a", "b"):
        ws = m.Workspace(name=f"Synthetic Fund {t}")
        u = m.User(email=f"durable-{t}@example.test", name=t, hashed_password="x", role="Analyst", is_active=True)
        subj = m.DecisionSubject(name=f"Synthetic Co {t}")
        s.add_all([ws, u, subj]); s.flush()
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Admin"))
        d = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"Deal {t}")
        s.add(d); s.flush()
        out[t] = SimpleNamespace(ws=ws.id, user=SimpleNamespace(id=u.id), decision=d.id)
    s.commit(); s.close()
    return out


_SESSIONS = []


@pytest.fixture(autouse=True)
def _close():
    yield
    while _SESSIONS:
        _SESSIONS.pop().close()


def _s():
    s = TestingSessionLocal()
    _SESSIONS.append(s)
    return s


def _upload(t, data=None, name="deck.pdf"):
    svc = DocumentService(_s())
    v = svc.ingest(t.user, t.decision, name, data if data is not None else F.pdf())
    return v.public_id, svc


def _version(pid):
    return _s().query(m.DocVersion).filter_by(public_id=pid).one()


def _job(pid):
    return _s().query(m.AgentJob).filter_by(idempotency_key=f"ingest:{pid}").one()


def _worker(clock=None, wid="w1", lease=300):
    return Worker(TestingSessionLocal, None, registry=default_registry(), worker_id=wid, lease_seconds=lease,
                  clock=clock or utcnow)


def _segments(pid):
    v = _version(pid)
    return _s().query(m.DocSegment).filter_by(version_id=v.id).count()


# --------------------------------------------------------------------------- async ingestion
def test_upload_stores_original_and_queues_ingestion_atomically(tenants, store):
    a = tenants["a"]
    data = F.pdf()
    pid, svc = _upload(a, data)
    v = _version(pid)
    assert svc.created and (v.status, v.segment_count, v.format) == ("queued", None, None)
    assert v.storage_key == f"tenants/{a.ws}/documents/{_s().get(m.DocDocument, v.document_id).public_id}" \
                            f"/originals/{hashlib.sha256(data).hexdigest()}"
    assert store.get(a.ws, v.storage_key, v.content_sha256) == data
    job = _job(pid)
    assert (job.agent_name, job.status, job.workspace_id, job.decision_id) == \
        ("document_ingestion", "queued", a.ws, a.decision)

    assert _worker().run_once()
    v, job = _version(pid), _job(pid)
    assert (v.status, v.error_code, v.format) == ("ready", None, "pdf") and v.segment_count == _segments(pid) > 0
    assert job.status == "succeeded" and json.loads(job.result_json)["status"] == "ready"
    hits = retrieval.search(_s(), workspace_id=a.ws, decision_id=a.decision, query="annual revenue")
    assert hits and hits[0].version_id == pid and hits[0].integrity_verified

    again, svc2 = _upload(a, data)                       # identical bytes: idempotent, no new job
    assert again == pid and not svc2.created
    assert _s().query(m.AgentJob).count() == 1


def test_storage_write_failure_records_nothing(tenants, store, monkeypatch):
    def boom(*a, **k):
        raise BlobStoreError("object storage write failed (SlowDown)", retryable=True)

    monkeypatch.setattr(store, "_put", boom)
    with pytest.raises(BlobStoreError):
        _upload(tenants["a"])
    assert _s().query(m.DocVersion).count() == 0 and _s().query(m.AgentJob).count() == 0


def test_transient_storage_fault_is_retried_with_backoff(tenants, store):
    store.fail_reads = 1
    clock = Clock()
    pid, _ = _upload(tenants["a"])
    w = _worker(clock)
    assert w.run_once()
    v, job = _version(pid), _job(pid)
    assert (v.status, v.error_code) == ("queued", "STORAGE_UNAVAILABLE")
    assert (job.status, job.attempts, job.error_code) == ("queued", 1, "STORAGE_UNAVAILABLE")
    assert not w.run_once()                                # backoff: not due yet
    clock.advance(31)
    assert w.run_once()
    assert (_version(pid).status, _job(pid).status, _job(pid).attempts) == ("ready", "succeeded", 2)


def test_persistent_storage_fault_fails_the_version_on_the_last_attempt(tenants, store):
    store.fail_reads = 10_000
    clock = Clock()
    pid, _ = _upload(tenants["a"])
    w = _worker(clock)
    for _ in range(settings.INGEST_MAX_ATTEMPTS):
        assert w.run_once()
        clock.advance(4000)
    v, job = _version(pid), _job(pid)
    assert (v.status, v.error_code) == ("failed", "STORAGE_UNAVAILABLE") and v.processed_at is not None
    assert job.status == "succeeded" and job.attempts == settings.INGEST_MAX_ATTEMPTS
    assert json.loads(job.result_json)["error_code"] == "STORAGE_UNAVAILABLE"


def test_tampered_original_fails_closed_without_retry(tenants, store):
    import os

    a = tenants["a"]
    pid, _ = _upload(a)
    path = store.root / _version(pid).storage_key
    os.chmod(path, 0o600)
    path.write_bytes(b"%PDF-1.7 tampered synthetic bytes")
    assert _worker().run_once()
    assert (_version(pid).status, _version(pid).error_code, _job(pid).attempts) == ("failed", "INTEGRITY_MISMATCH", 1)
    assert _segments(pid) == 0


def test_parser_outcomes_are_final(tenants, store):
    pid, _ = _upload(tenants["a"], F.macro_docx(), "macro.docx")
    assert _worker().run_once()
    v, job = _version(pid), _job(pid)
    assert v.status == "rejected" and v.error_code and job.status == "succeeded" and job.attempts == 1


# --------------------------------------------------------------------------- crash recovery
def test_worker_crash_before_processing_is_recovered_after_lease_expiry(tenants, store):
    clock = Clock()
    pid, _ = _upload(tenants["a"])
    db = _s()
    assert _worker(clock, "crashed").claim(db) is not None   # claimed, then the process dies
    db.close()
    # It had committed 'processing' before dying.
    s = _s(); v = s.query(m.DocVersion).filter_by(public_id=pid).one(); v.status = "processing"; s.commit()
    assert not _worker(clock, "w2").run_once()               # lease still held
    clock.advance(301)
    assert _worker(clock, "w2").run_once()
    assert (_version(pid).status, _job(pid).status, _job(pid).attempts) == ("ready", "succeeded", 2)
    events = [e.event_type for e in _s().query(m.AgentJobEvent).filter_by(job_id=_job(pid).id)]
    assert "lease_expired" in events


def test_crash_during_processing_leaves_no_partial_version(tenants, store, monkeypatch):
    original = DocumentService._finish

    def crash(self, version, status, code):
        if status == "ready":
            raise RuntimeError("simulated crash after segments were written")
        return original(self, version, status, code)

    monkeypatch.setattr(DocumentService, "_finish", crash)
    pid, _ = _upload(tenants["a"])
    assert _worker().run_once()
    v, job = _version(pid), _job(pid)
    assert _segments(pid) == 0                              # segments + ready are one transaction
    assert (job.status, job.error_code) == ("failed", "AGENT_FAILED")
    assert (v.status, v.error_code) == ("failed", "INGESTION_FAILED")   # never left pending


def test_repeated_crashes_exhaust_attempts_and_fail_the_version(tenants, store):
    clock = Clock()
    pid, _ = _upload(tenants["a"])
    for i in range(settings.INGEST_MAX_ATTEMPTS):
        db = _s()
        assert _worker(clock, f"crash{i}").claim(db) is not None
        db.close()
        clock.advance(301)
    assert not _worker(clock, "last").run_once()             # nothing runnable: job finalised at claim
    assert (_job(pid).status, _job(pid).error_code) == ("failed", "ATTEMPTS_EXHAUSTED")
    assert (_version(pid).status, _version(pid).error_code) == ("failed", "INGESTION_FAILED")


def test_rerunning_a_finished_ingestion_is_a_no_op(tenants, store):
    a = tenants["a"]
    pid, _ = _upload(a)
    assert _worker().run_once()
    before = _segments(pid)
    out = DocumentService(_s()).process_stored(a.ws, a.decision, pid, attempt=1, max_attempts=1)
    assert out.status == "ready" and _segments(pid) == before


def test_cancelling_a_queued_ingestion_fails_the_version(tenants, store):
    a = tenants["a"]
    pid, _ = _upload(a)
    JobService(_s()).cancel(a.user, _job(pid).public_id)
    assert (_version(pid).status, _version(pid).error_code) == ("failed", "INGESTION_CANCELLED")
    assert not _worker().run_once()


# --------------------------------------------------------------------------- tenancy
def test_ingestion_tool_cannot_touch_another_tenants_version(tenants, store):
    a, b = tenants["a"], tenants["b"]
    pid_b, _ = _upload(b)
    job = JobService(_s()).enqueue(a.user, "document_ingestion", {"version_id": pid_b}, decision_id=a.decision)
    jid = job.public_id
    assert _worker().run_until_idle() == 2                   # b's own ingestion job, then a's job
    j = _s().query(m.AgentJob).filter_by(public_id=jid).one()
    assert (j.status, j.error_code) == ("failed", "TOOL_ERROR")
    assert _version(pid_b).status == "ready"                 # b's own job processed it; a's job could not


def test_reprocess_and_lookup_are_tenant_scoped(tenants, store):
    a, b = tenants["a"], tenants["b"]
    pid, _ = _upload(a)
    with pytest.raises(DocumentNotFound):
        DocumentService(_s()).reprocess(b.user, pid)


# --------------------------------------------------------------------------- reprocessing
def test_reprocess_creates_a_new_version_from_the_stored_original(tenants, store):
    a = tenants["a"]
    pid, _ = _upload(a)
    assert _worker().run_once()
    svc = DocumentService(_s())
    v2 = svc.reprocess(a.user, pid)
    assert svc.created and v2.status == "queued" and v2.version_no == 2
    src = _version(pid)
    assert (v2.content_sha256, v2.storage_key, v2.reprocess_of_id) == (src.content_sha256, src.storage_key, src.id)
    again = DocumentService(_s()).reprocess(a.user, pid)     # pending: idempotent
    assert again.public_id == v2.public_id
    assert _worker().run_once()
    new = _version(v2.public_id)
    assert new.status == "ready" and new.segment_count == src.segment_count
    hits = retrieval.search(_s(), workspace_id=a.ws, decision_id=a.decision, query="annual revenue")
    assert hits and {h.version_id for h in hits} == {v2.public_id}     # latest ready version only
    assert _version(pid).status == "ready"                   # the source version is untouched


def test_reprocess_requires_storage_and_a_stored_original(tenants, store, monkeypatch):
    a = tenants["a"]
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "none")
    sync_pid, _ = _upload(a, F.docx_file(), "memo.docx")     # Phase 3A path: nothing stored
    assert _version(sync_pid).status == "ready" and _version(sync_pid).storage_key is None
    with pytest.raises(StorageDisabled):
        DocumentService(_s()).reprocess(a.user, sync_pid)
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    with pytest.raises(OriginalNotStored):
        DocumentService(_s()).reprocess(a.user, sync_pid)


# --------------------------------------------------------------------------- evidence integrity (database)
@pytest.fixture
def ready_version(tenants, store):
    pid, _ = _upload(tenants["a"])
    assert _worker().run_once()
    v = _version(pid)
    seg = _s().query(m.DocSegment).filter_by(version_id=v.id).order_by(m.DocSegment.seq).first()
    return SimpleNamespace(pid=pid, id=v.id, doc=v.document_id, ws=v.workspace_id, seg=seg.id,
                           decision=tenants["a"].decision, t=tenants["a"])


def _raw(url, sql, params=None):
    eng = create_engine(url, poolclass=NullPool)
    try:
        with eng.begin() as c:
            return c.execute(text(sql), params or {})
    finally:
        eng.dispose()


APP = lambda: testdb.app_url(testdb.owner_url())      # noqa: E731
OWNER = lambda: testdb.owner_url()                    # noqa: E731


@pytest.mark.parametrize("sql", [
    "UPDATE doc_segments SET text = 'Synthetic forged evidence' WHERE id = :seg",
    "UPDATE doc_segments SET anchor_label = 'p. 99' WHERE id = :seg",
])
def test_runtime_role_cannot_modify_segments(ready_version, sql):
    with pytest.raises(ProgrammingError, match="permission denied"):
        _raw(APP(), sql, {"seg": ready_version.seg})


@pytest.mark.parametrize("sql", [
    "UPDATE doc_segments SET text = 'Synthetic forged evidence' WHERE id = :seg",
    "UPDATE doc_segments SET text_sha256 = repeat('0', 64) WHERE id = :seg",
    "UPDATE doc_segments SET anchor = '{\"type\": \"pdf_page\", \"page\": 9}' WHERE id = :seg",
])
def test_segments_are_immutable_even_for_the_owner(ready_version, sql):
    with pytest.raises(IntegrityError, match="immutable evidence"):
        _raw(OWNER(), sql, {"seg": ready_version.seg})


def _insert_segment(rv, text_value, sha=None, ws=None):
    sha = sha or hashlib.sha256(text_value.encode()).hexdigest()
    _raw(APP(), """INSERT INTO doc_segments (version_id, document_id, workspace_id, decision_id, seq, kind, anchor,
                                            anchor_label, text, text_sha256, created_at)
                   VALUES (:v, :d, :ws, :dec, 9999, 'text', '{}', 'p. 1', :t, :sha, now())""",
         {"v": rv.id, "d": rv.doc, "ws": ws or rv.ws, "dec": rv.decision, "t": text_value, "sha": sha})


def test_segments_cannot_be_added_to_a_finished_version(ready_version):
    with pytest.raises(IntegrityError, match="only be added to a version that is processing"):
        _insert_segment(ready_version, "Synthetic injected evidence")


def test_segment_hash_and_scope_are_checked_on_insert(ready_version):
    _raw(OWNER(), "ALTER TABLE doc_versions DISABLE TRIGGER doc_versions_integrity")
    try:
        _raw(OWNER(), "UPDATE doc_versions SET status = 'processing' WHERE id = :v", {"v": ready_version.id})
    finally:
        _raw(OWNER(), "ALTER TABLE doc_versions ENABLE TRIGGER doc_versions_integrity")
    with pytest.raises(IntegrityError, match="text_sha256 does not match"):
        _insert_segment(ready_version, "Synthetic text", sha="0" * 64)
    with pytest.raises(IntegrityError, match="scope does not match"):
        _insert_segment(ready_version, "Synthetic text", ws=ready_version.ws + 1000)


@pytest.mark.parametrize("sql, match", [
    ("UPDATE doc_versions SET content_sha256 = repeat('a', 64) WHERE id = :v", "immutable"),
    ("UPDATE doc_versions SET storage_key = NULL WHERE id = :v", "immutable"),
    ("UPDATE doc_versions SET status = 'failed' WHERE id = :v", "frozen"),
    ("UPDATE doc_versions SET segment_count = 1 WHERE id = :v", "frozen"),
    ("UPDATE doc_versions SET embedding_model = 'other-v1' WHERE id = :v", "frozen"),
    ("UPDATE doc_versions SET created_by = created_by + 1 WHERE id = :v", "created_by is immutable"),
])
def test_finished_versions_are_frozen(ready_version, sql, match):
    with pytest.raises(IntegrityError, match=match):
        _raw(APP(), sql, {"v": ready_version.id})


def test_created_by_may_still_be_cleared_when_a_user_is_deleted(ready_version):
    _raw(APP(), "UPDATE doc_versions SET created_by = NULL WHERE id = :v", {"v": ready_version.id})


def test_version_status_transitions_and_ready_count_are_enforced(tenants, store):
    pid, _ = _upload(tenants["a"])
    vid = _version(pid).id
    with pytest.raises(IntegrityError, match="invalid version status transition"):
        _raw(APP(), "UPDATE doc_versions SET status = 'ready' WHERE id = :v", {"v": vid})
    _raw(APP(), "UPDATE doc_versions SET status = 'processing' WHERE id = :v", {"v": vid})
    with pytest.raises(IntegrityError, match="stored segment count"):
        _raw(APP(), "UPDATE doc_versions SET status = 'ready', segment_count = 3, processed_at = now() "
                    "WHERE id = :v", {"v": vid})
    with pytest.raises(IntegrityError, match="must start queued or processing"):
        _raw(APP(), """INSERT INTO doc_versions (public_id, document_id, workspace_id, version_no, content_sha256,
                       size_bytes, status, created_at) SELECT gen_random_uuid()::text, document_id, workspace_id, 99,
                       repeat('b', 64), 1, 'ready', now() FROM doc_versions WHERE id = :v""", {"v": vid})


def test_tampered_segment_is_never_cited(ready_version):
    """Only a superuser/owner bypassing the triggers can change stored text; reads
    recompute the hash, so tampered evidence is excluded and never verifies."""
    rv = ready_version
    before = retrieval.search(_s(), workspace_id=rv.ws, decision_id=rv.decision, query="annual revenue", k=50)
    target = before[0].segment_id
    _raw(OWNER(), "ALTER TABLE doc_segments DISABLE TRIGGER doc_segments_integrity")
    try:
        _raw(OWNER(), "UPDATE doc_segments SET text = text || ' and 9 billion more' WHERE id = :s", {"s": target})
    finally:
        _raw(OWNER(), "ALTER TABLE doc_segments ENABLE TRIGGER doc_segments_integrity")
    after = retrieval.search(_s(), workspace_id=rv.ws, decision_id=rv.decision, query="annual revenue", k=50)
    assert target not in [e.segment_id for e in after]
    seg = retrieval.get_segment(_s(), workspace_id=rv.ws, decision_id=rv.decision, segment_id=target)
    assert seg.integrity_verified is False
    assert not retrieval.verify_quote(_s(), workspace_id=rv.ws, decision_id=rv.decision, segment_id=target,
                                      quote="9 billion")


# --------------------------------------------------------------------------- vector scoring
def test_array_fallback_ranks_exactly_like_pgvector(tenants, store, monkeypatch):
    a = tenants["a"]
    for i, name in enumerate(["deck.pdf", "memo.docx", "pitch.pptx", "model.xlsx"]):
        data = [F.pdf(table=True), F.docx_file(), F.pptx_file(), F.xlsx_file()][i]
        _upload(a, data, name)
    _worker().run_until_idle()
    s = _s()
    assert retrieval.vector_backend(s) == "pgvector"          # CI image ships the extension
    queries = ["annual revenue", "gross margin by quarter", "team and hiring plan", "customer churn"]
    ranked = {}
    for mode in ("pgvector", "array"):
        monkeypatch.setattr(settings, "VECTOR_SEARCH", mode)
        assert retrieval.vector_backend(s) == mode
        ranked[mode] = [[e.segment_id for e in retrieval.search(s, workspace_id=a.ws, decision_id=a.decision,
                                                                 query=q, mode="semantic", k=10)] for q in queries]
    assert ranked["pgvector"] == ranked["array"] and all(ranked["array"])


# --------------------------------------------------------------------------- API
@pytest.fixture
def api(client, monkeypatch, clean_db, store):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)

    def tenant(name):
        email = f"{name}@example.test"
        client.post("/api/v1/auth/register", json={"email": email, "password": "pw-Docs-123", "name": name})
        tok = client.post("/api/v1/auth/login", data={"username": email, "password": "pw-Docs-123"}).json()
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        did = client.post("/api/v1/decisions/", json={"title": f"Deal {name}"}, headers=h).json()["id"]
        return h, did

    return tenant


def _post(client, h, did, data, name):
    return client.post(f"/api/v2/decisions/{did}/documents", headers=h,
                       files={"file": (name, data, "application/octet-stream")})


def test_api_async_upload_status_and_reprocess(client, api):
    h, did = api("durable-api-a")
    hb, _ = api("durable-api-b")
    r = _post(client, h, did, F.docx_file(), "memo.docx")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "queued" and body["stored_original"] and body["job_id"]
    job = client.get(f"/api/v2/jobs/{body['job_id']}", headers=h).json()
    assert job["agent"] == "document_ingestion" and job["status"] == "queued"
    assert _post(client, h, did, F.docx_file(), "memo.docx").status_code in (200, 202)

    _worker().run_until_idle()
    versions = client.get(f"/api/v2/documents/{body['document_id']}", headers=h).json()
    assert [v["status"] for v in versions] == ["ready"]

    url = f"/api/v2/documents/versions/{body['id']}/reprocess"
    assert client.post(url, headers=hb).status_code == 404               # other tenant
    r = client.post(url, headers=h)
    assert r.status_code == 202 and r.json()["reprocess_of"] == body["id"] and r.json()["version_no"] == 2
    assert client.post(url, headers=h).status_code == 200                # already pending
    _worker().run_until_idle()
    versions = client.get(f"/api/v2/documents/{body['document_id']}", headers=h).json()
    assert [(v["version_no"], v["status"]) for v in versions] == [(2, "ready"), (1, "ready")]


def test_api_storage_errors_and_disabled_storage(client, api, store, monkeypatch):
    h, did = api("durable-api-c")

    def boom(*a, **k):
        raise BlobStoreError("object storage write failed (SlowDown)", retryable=True)

    monkeypatch.setattr(store, "_put", boom)
    r = _post(client, h, did, F.pdf(), "deck.pdf")
    assert r.status_code == 503 and r.json()["code"] == "STORAGE_UNAVAILABLE" and r.headers["retry-after"]
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "none")
    v = _post(client, h, did, F.pdf(), "deck.pdf").json()
    assert v["status"] == "ready" and not v["stored_original"]
    r = client.post(f"/api/v2/documents/versions/{v['id']}/reprocess", headers=h)
    assert r.status_code == 409 and r.json()["code"] == "STORAGE_DISABLED"


def test_api_does_not_expose_the_system_ingestion_agent(client, api):
    h, did = api("durable-api-d")
    r = client.post(f"/api/v2/decisions/{did}/jobs", headers=h,
                    json={"agent": "document_ingestion", "input": {"version_id": "0" * 8 + "-0000-0000-0000-" + "0" * 12}})
    assert r.status_code in (404, 422) and r.json()["code"] == "UNKNOWN_AGENT"
    r = client.post(f"/api/v2/decisions/{did}/jobs", headers={**h, "Idempotency-Key": "ingest:x"},
                    json={"agent": "evidence_extraction", "input": {"document_id": 1}})
    assert r.status_code == 422


# --------------------------------------------------------------------------- logs
def test_async_pipeline_logs_no_content_keys_or_credentials(tenants, store, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(settings, "S3_SECRET_ACCESS_KEY", "synthetic-secret-never-logged")
    store.fail_reads = 1
    clock = Clock()
    pid, _ = _upload(tenants["a"], F.pdf(pages=[SECRET + "."]))
    w = _worker(clock)
    w.run_once(); clock.advance(31); w.run_once()
    assert _version(pid).status == "ready"
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "queued for ingestion" in logged and "ready" in logged
    for secret in (SECRET, "4.2 million", "synthetic-secret-never-logged", _version(pid).storage_key):
        assert secret not in logged
