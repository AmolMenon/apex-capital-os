"""Document intelligence on PostgreSQL as apex_app: ingestion, versioning, hybrid
retrieval, citations, tenant isolation, agent tools, v2 API, logs and grants."""
import hashlib
import logging
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

import db.models as m
from agent_runtime.agent import Agent, AgentRegistry
from agent_runtime.schemas import AgentInput, AgentOutput, Citation
from agent_runtime.service import JobService
from agent_runtime.worker import Worker
from core.config import settings
from docintel import retrieval
from docintel.retrieval import SegmentNotFound
from docintel.service import DocumentService
from tests.conftest import TestingSessionLocal
from tests.support import doc_fixtures as F

SECRET_SENTENCE = "Synthetic Co annual revenue reached 4.2 million dollars in fiscal 2025."


@pytest.fixture
def tenants(clean_db):
    s = TestingSessionLocal()
    out = {}
    for t in ("a", "b"):
        ws = m.Workspace(name=f"Synthetic Fund {t}")
        u = m.User(email=f"doc-{t}@example.test", name=t, hashed_password="x", role="Analyst", is_active=True)
        subj = m.DecisionSubject(name=f"Synthetic Co {t}")
        s.add_all([ws, u, subj]); s.flush()
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Admin"))
        d1 = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"Deal {t}1")
        d2 = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"Deal {t}2")
        s.add_all([d1, d2]); s.flush()
        out[t] = SimpleNamespace(ws=ws.id, user=SimpleNamespace(id=u.id), decision=d1.id, other_decision=d2.id)
    s.commit(); s.close()
    return out


_SESSIONS = []


@pytest.fixture(autouse=True)
def _close():
    yield
    while _SESSIONS:
        _SESSIONS.pop().close()


def _session():
    s = TestingSessionLocal()
    _SESSIONS.append(s)
    return s


def _ingest(t, data, name, decision=None):
    svc = DocumentService(_session())
    return svc.ingest(t.user, decision or t.decision, name, data), svc


def _search(t, q, mode="hybrid", decision=None, k=8):
    return retrieval.search(_session(), workspace_id=t.ws, decision_id=decision or t.decision, query=q, mode=mode, k=k)


# --------------------------------------------------------------------------- ingestion & versions
@pytest.mark.parametrize("builder, name, fmt", [
    (lambda: F.pdf(table=True), "deck.pdf", "pdf"), (F.docx_file, "memo.docx", "docx"),
    (F.pptx_file, "pitch.pptx", "pptx"), (F.xlsx_file, "model.xlsx", "xlsx"),
])
def test_each_format_ingests_with_anchored_segments(tenants, builder, name, fmt):
    data = builder()
    v, svc = _ingest(tenants["a"], data, name)
    assert (v.status, v.format, v.error_code, v.version_no) == ("ready", fmt, None, 1)
    assert v.content_sha256 == hashlib.sha256(data).hexdigest() and v.embedding_model == "local-hash-v1"
    segs = svc.db.query(m.DocSegment).filter_by(version_id=v.id).order_by(m.DocSegment.seq).all()
    assert len(segs) == v.segment_count > 0
    for seg in segs:
        assert seg.anchor["type"].startswith(fmt) and seg.anchor_label
        assert seg.text_sha256 == hashlib.sha256(seg.text.encode()).hexdigest()
        assert seg.workspace_id == tenants["a"].ws and seg.decision_id == tenants["a"].decision


def test_versioning_and_content_dedupe(tenants):
    a = tenants["a"]
    original = F.pdf()
    v1, svc1 = _ingest(a, original, "deck.pdf")
    assert svc1.created
    again, svc2 = _ingest(a, original, "deck.pdf")
    assert again.id == v1.id and not svc2.created              # identical bytes: same version
    v2, _ = _ingest(a, F.pdf(pages=["Revised: revenue reached 5.0 million dollars."]), "deck.pdf")
    assert (v2.version_no, v2.document_id) == (2, v1.document_id)
    hits = _search(a, "revenue million dollars", mode="keyword")
    assert {h.version_no for h in hits} == {2}                 # only the latest ready version is searched
    assert "5.0 million" in hits[0].text


@pytest.mark.parametrize("data, name, status, code", [
    (F.pdf(encrypt=True), "locked.pdf", "rejected", "ENCRYPTED_OR_PASSWORD_PROTECTED"),
    (F.macro_docx(), "macro.docx", "rejected", "MACROS_NOT_ALLOWED"),
    (F.zip_bomb_docx(), "bomb.docx", "rejected", "ARCHIVE_UNSAFE"),
    (F.OLE_LEGACY, "legacy.docx", "rejected", "LEGACY_OR_ENCRYPTED_OFFICE_FILE"),
    (b"just text", "notes.txt", "rejected", "UNSUPPORTED_FORMAT"),
    (F.truncated_docx(), "cut.docx", "failed", "MALFORMED_FILE"),
    (F.scanned_pdf(), "scan.pdf", "failed", "NO_EXTRACTABLE_TEXT"),
])
def test_unsafe_files_are_recorded_without_segments(tenants, data, name, status, code):
    v, svc = _ingest(tenants["a"], data, name)
    assert (v.status, v.error_code) == (status, code)
    assert svc.db.query(m.DocSegment).filter_by(version_id=v.id).count() == 0


def test_rejected_versions_are_never_searchable(tenants):
    a = tenants["a"]
    _ingest(a, F.pdf(encrypt=True), "locked.pdf")
    assert _search(a, "revenue", mode="keyword") == []


# --------------------------------------------------------------------------- retrieval & citations
def test_hybrid_keyword_and_semantic_return_anchored_evidence(tenants):
    a = tenants["a"]
    _ingest(a, F.pdf(table=True), "deck.pdf")
    _ingest(a, F.docx_file(), "memo.docx")
    _ingest(a, F.pptx_file(), "pitch.pptx")
    _ingest(a, F.xlsx_file(), "model.xlsx")
    for mode in ("keyword", "semantic", "hybrid"):
        hits = _search(a, "pre-money valuation raising", mode=mode)
        assert hits, mode
        top = hits[0]
        assert top.filename == "pitch.pptx" and top.anchor == {"type": "pptx_slide", "slide": 1}
        assert "15 million pre-money" in top.text
    hybrid = _search(a, "net revenue retention")
    assert hybrid[0].anchor == {"type": "docx_table", "table": 1}
    assert hybrid[0].keyword_rank == 1 and hybrid[0].score > 0
    cell = _search(a, "COGS FY2025", mode="keyword")[0]
    assert cell.anchor == {"type": "xlsx_range", "sheet": "P&L", "range": "A1:C3"}


def test_every_result_is_verifiable_against_storage(tenants):
    a = tenants["a"]
    _ingest(a, F.pdf(), "deck.pdf")
    s = _session()
    for ev in _search(a, "revenue margin burn"):
        seg = s.get(m.DocSegment, ev.segment_id)
        ver = s.query(m.DocVersion).filter_by(public_id=ev.version_id).one()
        assert seg.text == ev.text and hashlib.sha256(ev.text.encode()).hexdigest() == ev.text_sha256
        assert seg.anchor == ev.anchor and ver.content_sha256 == ev.content_sha256
    ev = _search(a, "annual revenue")[0]
    kw = dict(workspace_id=a.ws, decision_id=a.decision, segment_id=ev.segment_id)
    assert retrieval.verify_quote(_session(), quote="revenue reached 4.2 million", **kw)
    assert not retrieval.verify_quote(_session(), quote="revenue reached 9.9 million", **kw)
    assert not retrieval.verify_quote(_session(), quote="", **kw)


def test_query_validation(tenants):
    with pytest.raises(ValueError):
        _search(tenants["a"], "")
    with pytest.raises(ValueError):
        _search(tenants["a"], "x" * 1001)


# --------------------------------------------------------------------------- tenant isolation
def test_retrieval_never_crosses_tenants_or_decisions(tenants):
    a, b = tenants["a"], tenants["b"]
    _ingest(a, F.pdf(), "deck.pdf")
    _ingest(a, F.docx_file(), "memo.docx", decision=a.other_decision)
    _ingest(b, F.pdf(pages=["Synthetic Co annual revenue reached 7.7 million dollars."]), "deck.pdf")
    for mode in ("keyword", "semantic", "hybrid"):
        a_hits = _search(a, "annual revenue million dollars", mode=mode)
        assert a_hits and all("7.7" not in h.text for h in a_hits)
        assert all(h.filename == "deck.pdf" for h in a_hits)          # not the other decision's memo
        b_hits = _search(b, "annual revenue million dollars", mode=mode)
        assert b_hits and all("4.2" not in h.text for h in b_hits)
    a_seg = _search(a, "annual revenue")[0].segment_id
    for ws, dec in ((b.ws, b.decision), (a.ws, a.other_decision)):
        with pytest.raises(SegmentNotFound):
            retrieval.get_segment(_session(), workspace_id=ws, decision_id=dec, segment_id=a_seg)
        with pytest.raises(SegmentNotFound):
            retrieval.verify_quote(_session(), workspace_id=ws, decision_id=dec, segment_id=a_seg, quote="revenue")


def test_ingestion_requires_membership(tenants):
    from docintel.service import DocumentNotFound

    with pytest.raises(DocumentNotFound):
        DocumentService(_session()).ingest(tenants["b"].user, tenants["a"].decision, "x.pdf", F.pdf())


# --------------------------------------------------------------------------- agent tools
class In(AgentInput):
    query: str


class Out(AgentOutput):
    texts: list[str] = []


class SearchAgent(Agent):
    name, version, input_model, output_model = "doc_search_test", "1", In, Out
    allowed_tools = frozenset({"search_documents", "verify_quote"})

    def run(self, ctx, inp):
        hits = ctx.tool("search_documents", query=inp.query, k=3)
        cites = [Citation(source_type="chunk", source_id=str(h["segment_id"]), quote=h["text"][:200],
                          page=h["anchor"].get("page"),
                          verified=ctx.tool("verify_quote", segment_id=h["segment_id"], quote=h["text"][:200]))
                 for h in hits]
        return Out(texts=[h["text"] for h in hits], citations=cites)


class SneakyAgent(Agent):
    name, version, input_model, output_model = "doc_sneaky_test", "1", In, Out
    allowed_tools = frozenset({"search_documents"})

    def run(self, ctx, inp):
        ctx.tool("get_segment", segment_id=int(inp.query))
        return Out()


REGISTRY = AgentRegistry([SearchAgent(), SneakyAgent()])


def _run_agent(t, agent, query):
    svc = JobService(_session(), registry=REGISTRY)
    pid = svc.enqueue(t.user, agent, {"query": query}, decision_id=t.decision).public_id
    Worker(TestingSessionLocal, None, registry=REGISTRY, worker_id="docs").run_once()
    return _session().query(m.AgentJob).filter_by(public_id=pid).one()


def test_agent_search_tool_returns_verified_citations_in_scope(tenants):
    import json

    a, b = tenants["a"], tenants["b"]
    _ingest(a, F.pdf(), "deck.pdf")
    _ingest(b, F.pdf(pages=["Synthetic Co annual revenue reached 7.7 million dollars."]), "deck.pdf")
    job = _run_agent(a, "doc_search_test", "annual revenue")
    assert job.status == "succeeded", job.error_code
    out = json.loads(job.result_json)
    assert out["texts"] and all("7.7" not in t for t in out["texts"])
    assert all(c["verified"] and c["page"] for c in out["citations"])


def test_document_tools_respect_the_allow_list(tenants):
    a = tenants["a"]
    _ingest(a, F.pdf(), "deck.pdf")
    seg = _search(a, "revenue")[0].segment_id
    job = _run_agent(a, "doc_sneaky_test", str(seg))
    assert (job.status, job.error_code) == ("failed", "TOOL_NOT_ALLOWED")


# --------------------------------------------------------------------------- logs, grants
def test_document_content_never_reaches_logs(tenants, caplog):
    caplog.set_level(logging.DEBUG)
    a = tenants["a"]
    _ingest(a, F.pdf(), "deck.pdf")
    _ingest(a, F.pdf(encrypt=True), "locked.pdf")
    _ingest(a, F.truncated_docx(), "cut.docx")
    _search(a, "annual revenue")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "ready" in logged                                   # processing is logged...
    assert SECRET_SENTENCE not in logged and "4.2 million" not in logged   # ...content is not


@pytest.mark.parametrize("statement", ["DELETE FROM doc_segments", "DELETE FROM doc_versions",
                                       "TRUNCATE doc_segments"])
def test_runtime_role_cannot_delete_extracted_evidence(tenants, statement):
    # Raw apex_app connection: bypasses the test suite's runtime-DDL hook so the
    # database's own privilege check is what is tested.
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from tests.support import database as testdb

    eng = create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool)
    try:
        with eng.connect() as c:
            with pytest.raises(ProgrammingError, match="permission denied"):
                c.execute(text(statement))
    finally:
        eng.dispose()


# --------------------------------------------------------------------------- v2 API
@pytest.fixture
def api(client, monkeypatch, clean_db):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)

    def tenant(name):
        email = f"{name}@example.test"
        client.post("/api/v1/auth/register", json={"email": email, "password": "pw-Docs-123", "name": name})
        tok = client.post("/api/v1/auth/login", data={"username": email, "password": "pw-Docs-123"}).json()
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        did = client.post("/api/v1/decisions/", json={"title": f"Deal {name}"}, headers=h).json()["id"]
        return h, did

    return tenant


def _upload(client, h, did, data, name):
    return client.post(f"/api/v2/decisions/{did}/documents", headers=h, files={"file": (name, data, "application/octet-stream")})


def test_api_upload_status_segments_and_search(client, api):
    h, did = api("docs-a")
    memo = F.docx_file()
    r = _upload(client, h, did, memo, "memo.docx")
    assert r.status_code == 201 and r.json()["status"] == "ready" and r.json()["format"] == "docx"
    assert _upload(client, h, did, memo, "memo.docx").status_code == 200   # identical bytes: dedupe
    v = r.json()
    versions = client.get(f"/api/v2/documents/{v['document_id']}", headers=h).json()
    assert [x["version_no"] for x in versions] == [1]
    segs = client.get(f"/api/v2/documents/versions/{v['id']}/segments", headers=h, params={"limit": 2}).json()
    assert len(segs["items"]) == 2 and segs["next_after_seq"] == 2 and segs["items"][0]["anchor"]["type"]
    hits = client.post(f"/api/v2/decisions/{did}/search", headers=h, json={"query": "payback months"}).json()
    assert hits["items"][0]["anchor"]["type"].startswith("docx_") and "14 months" in hits["items"][0]["text"]


def test_api_rejections_are_problems(client, api, monkeypatch):
    h, did = api("docs-rej")
    r = _upload(client, h, did, F.macro_docx(), "macro.docx")
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "MACROS_NOT_ALLOWED" and r.json()["version_id"]
    monkeypatch.setattr(settings, "DOCINTEL_MAX_BYTES", 1000)
    big = _upload(client, h, did, F.pdf(), "big.pdf")
    assert big.status_code == 413 and big.json()["code"] == "FILE_TOO_LARGE"
    bad = client.post(f"/api/v2/decisions/{did}/search", headers=h, json={"query": ""})
    assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"


def test_api_cross_tenant_access_is_404(client, api):
    ha, da = api("docs-x")
    hb, db_ = api("docs-y")
    v = _upload(client, ha, da, F.pdf(), "deck.pdf").json()
    assert _upload(client, hb, da, F.pdf(), "deck.pdf").status_code == 404
    for url in (f"/api/v2/documents/{v['document_id']}", f"/api/v2/documents/versions/{v['id']}/segments"):
        r = client.get(url, headers=hb)
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    assert client.post(f"/api/v2/decisions/{da}/search", headers=hb, json={"query": "revenue"}).status_code == 404
    assert client.post(f"/api/v2/decisions/{db_}/search", headers=hb, json={"query": "revenue"}).json()["items"] == []
    assert client.get(f"/api/v2/documents/{v['document_id']}").status_code == 401
