"""Governed research runs: connector -> source register -> data room -> claims -> conflicts -> analyst review.

Rules (each is tested in tests/test_research_governed.py):
* Every collected source is registered with its connector, URL (and canonical URL), publisher, author, publication
  date, retrieval time, content hash, provenance, quality (with the reason), staleness threshold and data status
  (synthetic | live). Collection is logged page by page in the run.
* Duplicates (same content already collected for the deal) are registered as duplicates and not ingested again.
  The same canonical URL with changed content becomes a new version of the same data-room document.
* A source becomes a data-room document whose provenance is fixed by its type: the company's own website and
  catalogue are company narrative; everything else is third-party. No research source is a company record, so no
  claim from research is ever classified as a verified fact.
* Claims carried by a source are recorded in the evidence store with a verbatim quote anchored to the ingested
  text. A claim whose quote is not in the source is recorded as a hypothesis, unverified.
* A figure that differs (beyond the 1% figure tolerance) from a current figure for the same metric and period is
  linked to it as a contradiction, and disputed if its source is not more reliable. Conflicts are listed on the
  source and the run.
* Cost: each run has a budget (at most RESEARCH_MAX_RUN_USD) and a deal-level cap (RESEARCH_MAX_DEAL_USD); a run
  whose worst-case cost exceeds either is refused before collecting anything, and collection stops if spending
  reaches the budget.
* An analyst can accept, reject or reopen a source. Rejecting excludes its document from retrieval and finance and
  rejects its claims, so later diligence runs do not use it; reopening restores both.
"""
from __future__ import annotations

import hashlib
import io
import re
import uuid
from decimal import Decimal
from typing import Optional

from agent_runtime.common import utcnow
from core.config import settings
from db.models import (Decision, DocDocument, DocSegment, DocVersion, EvStatement, ResearchRun, ResearchSource,
                       ResearchSourceReview)
from diligence import support as SUP
from docintel import exclusions as X
from evidence import classify as C
from evidence.store import EvidenceStore
from research import connectors as K
from research import quality as Q

FIGURE_TOLERANCE = Decimal("0.01")      # same tolerance as the diligence projection (evidence/project.py)
CLAIM_KINDS = ("figure", "market_size", "claim")


class ResearchError(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str = ""):
        super().__init__(code)
        self.status, self.code, self.title, self.detail = status, code, title, detail


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80] or "source"


def _log(run: ResearchRun, event: str, **detail) -> None:
    run.log = [*(run.log or []), {"at": utcnow().isoformat(timespec="seconds"), "event": event, **detail}]


def _count(run: ResearchRun, key: str, n: int = 1) -> None:
    c = dict(run.counts or {})
    c[key] = c.get(key, 0) + n
    run.counts = c


def spent_on_deal(db, decision_id: int) -> Decimal:
    return sum((r.cost_usd or Decimal(0) for r in db.query(ResearchRun).filter_by(decision_id=decision_id)),
               Decimal(0))


# ---------------------------------------------------------------------------------------------------------- runs
def start_run(db, decision: Decision, user, connector_key: str, query: dict, *, max_items: int = 20,
              budget_usd: float = 0.0, db_factory=None) -> ResearchRun:
    """Validate, budget-check and run a collection synchronously. A refused run is recorded with its reason."""
    cat = K.BY_KEY.get(connector_key)
    if cat is None:
        raise ResearchError(422, "UNKNOWN_CONNECTOR", "Unknown research connector", connector_key)
    if cat["status"] != "implemented":
        raise ResearchError(409, f"CONNECTOR_{cat['status'].upper()}", "This connector cannot run",
                            cat["description"])
    if not 1 <= max_items <= settings.RESEARCH_MAX_ITEMS_PER_RUN:
        raise ResearchError(422, "INVALID_MAX_ITEMS", "max_items is out of range",
                            f"1 to {settings.RESEARCH_MAX_ITEMS_PER_RUN}")
    budget = Decimal(str(budget_usd))
    run = ResearchRun(public_id=str(uuid.uuid4()), workspace_id=decision.workspace_id, decision_id=decision.id,
                      connector=connector_key, mode=cat["mode"], query=query, status="running", max_items=max_items,
                      budget_usd=budget, cost_usd=Decimal(0), counts={}, log=[], created_by=user.id,
                      created_at=utcnow())
    db.add(run)
    db.flush()
    worst = Decimal(str(cat["cost_per_item_usd"] or 0)) * max_items
    refusal = None
    if budget < 0 or budget > Decimal(str(settings.RESEARCH_MAX_RUN_USD)):
        refusal = f"budget must be between 0 and {settings.RESEARCH_MAX_RUN_USD} USD per run"
    elif worst > budget:
        refusal = f"worst-case cost {worst} USD exceeds the run budget {budget} USD"
    elif spent_on_deal(db, decision.id) + worst > Decimal(str(settings.RESEARCH_MAX_DEAL_USD)):
        refusal = f"the deal's research spending cap ({settings.RESEARCH_MAX_DEAL_USD} USD) would be exceeded"
    if refusal:
        return _finish(db, run, "refused", f"budget_exceeded: {refusal}")
    try:
        conn = K.connector(connector_key, db_factory=db_factory,
                           allowlist=tuple(str(h) for h in (query.get("allowlist") or [])))
    except K.ConnectorError as e:
        return _finish(db, run, "refused", f"{e.code}: {e.detail}")
    _log(run, "started", connector=connector_key, mode=run.mode, max_items=max_items, budget_usd=str(budget))
    db.commit()
    taken, page_no = 0, 0
    try:
        for page in conn.pages(query):
            page_no += 1
            run.cost_usd = (run.cost_usd or Decimal(0)) + Decimal(str(page.cost_usd))
            _log(run, "page", page=page_no, items=len(page.items), next_cursor=page.cursor, note=page.note)
            if page.not_fetched:                 # counted so the run cannot read as complete (M10)
                _count(run, "not_fetched", page.not_fetched)
            for raw in page.items:
                if taken >= max_items:
                    break
                taken += 1
                _ingest_item(db, run, user, raw, page_no)
                db.commit()
            if taken >= max_items and page.cursor:
                _log(run, "stopped", reason="max_items reached", next_cursor=page.cursor)
                break
            if run.cost_usd >= budget and budget > 0:
                _log(run, "stopped", reason="budget reached")
                break
    except K.ConnectorError as e:
        status = "refused" if e.code == "policy_blocked" and not (run.counts or {}).get("stored") else (
            "partial" if (run.counts or {}).get("stored") else "failed")
        return _finish(db, run, status, f"{e.code}: {e.detail}")
    failed = (run.counts or {}).get("failed", 0) + (run.counts or {}).get("not_fetched", 0)
    if failed and not (run.counts or {}).get("stored"):
        return _finish(db, run, "failed", "nothing collected: " + "; ".join(
            str(e.get("note")) for e in (run.log or []) if e.get("note"))[:500])
    return _finish(db, run, "partial" if failed else "succeeded", None)


def _finish(db, run: ResearchRun, status: str, error: Optional[str]) -> ResearchRun:
    run.status, run.error, run.finished_at = status, error, utcnow()
    _log(run, "finished", status=status, error=error)
    db.commit()
    return run


def _ingest_item(db, run: ResearchRun, user, raw: K.RawSource, page_no: int) -> ResearchSource:
    now = utcnow()
    content = _norm(raw.content)
    digest = _sha(content.encode("utf-8"))
    canon = K.canonical_url(raw.url)
    try:
        prov = Q.provenance(raw.source_type)
    except ValueError:
        prov = None
    q, basis = Q.quality(raw.source_type, publisher=raw.publisher, published_at=raw.published_at,
                         url=raw.url) if prov else ("low", "unknown source type")
    src = ResearchSource(public_id=str(uuid.uuid4()), workspace_id=run.workspace_id, decision_id=run.decision_id,
                         run_id=run.id, connector=run.connector, source_type=raw.source_type[:30], url=raw.url,
                         canonical_url=canon, title=(raw.title or "")[:500], publisher=raw.publisher,
                         author=raw.author, published_at=raw.published_at, retrieved_at=now, content_sha256=digest,
                         provenance=prov or "third_party", quality=q, quality_basis=basis,
                         stale_after_days=Q.STALE_AFTER_DAYS.get(raw.source_type, 365), data_status=raw.data_status,
                         licence=raw.licence, status="stored", attributes={"page": page_no}, created_at=now)
    db.add(src)
    if prov is None or not content:
        src.status = "failed"
        src.attributes = {**src.attributes, "error": "unknown_source_type" if prov is None else "empty_content"}
        _count(run, "failed")
        _log(run, "item_failed", title=src.title, error=src.attributes["error"])
        db.flush()
        return src
    dup = (db.query(ResearchSource).filter(ResearchSource.decision_id == run.decision_id,
                                           ResearchSource.content_sha256 == digest,
                                           ResearchSource.status == "stored").order_by(ResearchSource.id).first())
    if dup is not None:
        src.status, src.duplicate_of_id, src.document_id = "duplicate", dup.id, dup.document_id
        _count(run, "duplicates")
        _log(run, "duplicate", title=src.title, duplicate_of=dup.public_id)
        db.flush()
        return src
    filename = f"research_{raw.source_type}_{_slug((canon or raw.title).split('://')[-1])}.docx"
    existing = db.query(DocDocument).filter_by(decision_id=run.decision_id, filename=filename).first()
    if existing is not None and not db.query(ResearchSource).filter_by(document_id=existing.id).first():
        src.status = "failed"
        src.attributes = {**src.attributes, "error": "filename_taken_by_another_document"}
        _count(run, "failed")
        db.flush()
        return src
    from docintel.service import DocumentService
    from docintel import errors as DE
    db.flush()
    try:
        version = DocumentService(db).ingest(user, run.decision_id, filename, _docx(src, content))
    except DE.DocumentRejected as e:
        src.status = "failed"
        src.attributes = {**src.attributes, "error": f"document_rejected: {e}"}
        _count(run, "failed")
        db.flush()
        return src
    doc = db.get(DocDocument, version.document_id)
    doc.provenance = prov
    src.document_id = doc.id
    src.attributes = {**src.attributes, "document_version": version.public_id, "filename": filename}
    _count(run, "stored")
    _log(run, "stored", title=src.title, source_type=src.source_type, quality=q, provenance=prov)
    db.flush()
    if version.status == "ready":
        record_claims(db, src, raw.claims, run=run)
    else:
        src.attributes = {**src.attributes, "pending_claims": list(raw.claims or [])}
        _count(run, "claims_pending", len(raw.claims or []))
    return src


def _docx(src: ResearchSource, content: str) -> bytes:
    from docx import Document
    d = Document()
    d.add_heading(src.title or "Research source", 1)
    banner = "SYNTHETIC TEST CONTENT - not a real company or publication." if src.data_status == "synthetic" \
        else "Collected public web content."
    d.add_paragraph(banner)
    for label, val in (("Source type", src.source_type), ("URL", src.url), ("Publisher", src.publisher),
                       ("Author", src.author),
                       ("Published", src.published_at.date().isoformat() if src.published_at else "unknown"),
                       ("Retrieved", src.retrieved_at.isoformat(timespec="seconds") + "Z"),
                       ("Connector", src.connector), ("Provenance", src.provenance),
                       ("Quality", f"{src.quality} ({src.quality_basis})"), ("Licence", src.licence)):
        d.add_paragraph(f"{label}: {val or 'not stated'}")
    d.add_heading("Content", 2)
    d.add_paragraph(content)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------------------- claims
def _find_quote(db, version_id: int, quote: str) -> Optional[DocSegment]:
    q = _norm(quote)
    if not q:
        return None
    for seg in db.query(DocSegment).filter_by(version_id=version_id).order_by(DocSegment.seq):
        if q in _norm(seg.text):
            return seg
    return None


def record_claims(db, src: ResearchSource, claims: list[dict], run: ResearchRun | None = None) -> list[int]:
    """Record a source's claims in the evidence store. Idempotent (content-hashed versions)."""
    if not claims or src.document_id is None:
        return []
    version = (db.query(DocVersion).filter_by(public_id=src.attributes.get("document_version")).first())
    if version is None or version.status != "ready":
        return []
    store = EvidenceStore(db, src.workspace_id, src.decision_id)
    store.lock()
    ev_src = store.source_for_version(version.public_id)
    stale = Q.is_stale(src.published_at, src.stale_after_days, utcnow())
    ids, conflicts = [], list(src.attributes.get("conflicts") or [])
    for c in claims:
        kind = c.get("kind") if c.get("kind") in CLAIM_KINDS else "claim"
        text_ = _norm(c.get("text") or "")[:2000]
        if not text_:
            continue
        seg = _find_quote(db, version.id, c.get("quote") or "")
        support = SUP.assess(text_, c["quote"]) if seg is not None else None
        if seg is not None and not support.keeps_citation:
            # the quote exists but does not say what the claim says (M7): kept as a hypothesis, never as the claim
            cls, ver = "hypothesis", "unverified"
            evidence = [{"source": ev_src, "segment_id": seg.id, "anchor": seg.anchor, "anchor_label": seg.anchor_label,
                         "quote": _norm(c["quote"]), "quote_verified": True}]
        elif seg is not None:
            cls, ver = C.classify("evidence", [src.provenance]), "source_verified"
            evidence = [{"source": ev_src, "segment_id": seg.id, "anchor": seg.anchor, "anchor_label": seg.anchor_label,
                         "quote": _norm(c["quote"]), "quote_verified": True}]
        else:
            cls, ver = "hypothesis", "unverified"
            evidence = [{"source": ev_src, "quote": None, "quote_verified": False}]
        assert cls != "verified_fact", "research sources are never company records"
        key = f"research:{src.document_id}:{hashlib.sha256(text_.encode()).hexdigest()[:16]}"
        st = store.statement(key, kind=kind, module=str(c.get("module") or "research")[:40],
                             subject=str(c.get("subject") or "company"), metric=c.get("metric"),
                             period=c.get("period"))
        db.flush()
        attrs = {"research_source": src.public_id, "source_type": src.source_type, "quality": src.quality,
                 "stale": stale, "data_status": src.data_status,
                 "quote_found": seg is not None}
        if support is not None:
            attrs["quote_support"] = {"verdict": support.verdict, "reasons": support.reasons}
        v, _ = store.write(st, text_=text_, classification=cls, verification=ver, origin="extraction",
                           evidence=evidence, value=c.get("value"), unit=c.get("unit"), currency=c.get("currency"),
                           period=c.get("period"), stage="research", attributes=attrs,
                           change_reason=f"research source {src.public_id}")
        ids.append(st.id)
        if v.value_num is not None and st.metric and seg is not None and support.keeps_citation:
            conflicts += _conflicts(db, store, st, v)
    src.attributes = {**src.attributes, "claims": ids, "conflicts": conflicts, "pending_claims": []}
    if run is not None:
        _count(run, "claims", len(ids))
        if conflicts:
            _count(run, "conflicts", len(conflicts))
    db.flush()
    return ids


def _reliability(db, store: EvidenceStore, version) -> int:
    from db.models import EvSource
    evs = store.evidence_of([version.id]).get(version.id, [])
    return max((C.RANK[db.get(EvSource, e.source_id).reliability] for e in evs), default=0)


def _conflicts(db, store: EvidenceStore, st: EvStatement, v) -> list[dict]:
    out = []
    others = [s for s in store.statements() if s.id != st.id and s.metric == st.metric and s.period == st.period
              and s.kind in ("figure", "market_size")]
    cur = store.latest_many(s.id for s in others)
    for o in others:
        ov = cur.get(o.id)
        if ov is None or ov.value_num is None or ov.lifecycle != "active" or ov.verification == "rejected":
            continue
        big = max(abs(ov.value_num), abs(v.value_num)) or Decimal(1)
        if abs(ov.value_num - v.value_num) / big <= FIGURE_TOLERANCE:
            store.link(st.id, o.id, "corroborates", origin="rule",
                       note=f"{st.metric} {st.period}: {v.value_num.normalize():f} vs {ov.value_num.normalize():f}")
            continue
        store.link(st.id, o.id, "contradicts", origin="rule",
                   note=f"{st.metric} {st.period}: {v.value_num.normalize():f} vs {ov.value_num.normalize():f}")
        disputed = False
        if _reliability(db, store, v) <= _reliability(db, store, ov) and v.verification in ("source_verified",
                                                                                             "unverified"):
            v = store.copy_version(st, origin="rule", verification="disputed",
                                   change_reason=f"contradicted by {o.stmt_key} (equal or higher source reliability)")
            disputed = True
        out.append({"statement": st.public_id, "other_statement": o.public_id, "metric": st.metric,
                    "period": st.period, "value": f"{v.value_num.normalize():f}",
                    "other_value": f"{ov.value_num.normalize():f}", "other_classification": ov.classification,
                    "other_text": ov.text[:300], "research_claim_disputed": disputed})
    return out


def on_version_ready(db, version: DocVersion) -> int:
    """Called when a stored document version finishes ingestion: record the pending claims of the research source
    that produced it. Commits its own work; a failure is logged and leaves the claims pending (the analyst can record
    them from the source)."""
    import logging
    srcs = [s for s in db.query(ResearchSource).filter_by(document_id=version.document_id, status="stored")
            if s.attributes.get("document_version") == version.public_id and s.attributes.get("pending_claims")]
    n = 0
    for s in srcs:
        try:
            n += len(record_pending_claims(db, s))
            db.commit()
        except Exception:                                  # noqa: BLE001 - never fail the ingestion job
            db.rollback()
            logging.getLogger("apex.research").exception("research source %s: claims left pending", s.public_id)
    return n


def record_pending_claims(db, src: ResearchSource) -> list[int]:
    """Claims of a source whose document was still being ingested when it was collected."""
    pending = list(src.attributes.get("pending_claims") or [])
    return record_claims(db, src, pending) if pending else []


# ---------------------------------------------------------------------------------------------------------- review
def review_state(db, src: ResearchSource) -> Optional[ResearchSourceReview]:
    return (db.query(ResearchSourceReview).filter_by(source_id=src.id)
            .order_by(ResearchSourceReview.id.desc()).first())


def review(db, src: ResearchSource, user, action: str, reason: str) -> ResearchSourceReview:
    if action not in ("accepted", "rejected", "reopened"):
        raise ResearchError(422, "INVALID_REVIEW_ACTION", "Invalid review action", action)
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ResearchError(422, "REASON_REQUIRED", "A reason is required for every review")
    if src.status != "stored":
        raise ResearchError(409, "SOURCE_NOT_STORED", "Only stored sources can be reviewed",
                            "Review the source this one duplicates instead")
    cur = review_state(db, src)
    if action == "reopened" and (cur is None or cur.action == "reopened"):
        raise ResearchError(409, "NOTHING_TO_REOPEN", "The source has not been reviewed")
    r = ResearchSourceReview(workspace_id=src.workspace_id, source_id=src.id, action=action, reason=reason,
                             actor_id=user.id, created_at=utcnow())
    db.add(r)
    doc = db.get(DocDocument, src.document_id) if src.document_id else None
    store = EvidenceStore(db, src.workspace_id, src.decision_id)
    claims = [db.get(EvStatement, i) for i in (src.attributes.get("claims") or [])]
    if action == "rejected":
        if doc is not None:
            X.set_excluded(db, doc, True, f"research source rejected: {reason}", user.id)
        for st in claims:
            if st is not None:
                store.set_verification(st, user.id, "rejected", f"research source rejected: {reason}")
    elif action == "reopened" and cur is not None and cur.action == "rejected":
        if doc is not None:
            X.set_excluded(db, doc, False, f"research source reopened: {reason}", user.id)
        for st in claims:
            if st is not None:
                store.set_verification(st, user.id, "unverified", f"research source reopened: {reason}")
    # "accepted" records that the analyst reviewed the source as usable; it does not verify its claims, which keep
    # their class (management or third-party claim) until verified individually.
    db.flush()
    return r


# ---------------------------------------------------------------------------------------------------------- views
def run_view(run: ResearchRun) -> dict:
    return {"id": run.public_id, "connector": run.connector, "mode": run.mode, "query": run.query,
            "status": run.status, "max_items": run.max_items, "budget_usd": str(run.budget_usd),
            "cost_usd": str(run.cost_usd), "counts": run.counts or {}, "log": run.log or [], "error": run.error,
            "created_at": run.created_at.isoformat() + "Z",
            "finished_at": run.finished_at.isoformat() + "Z" if run.finished_at else None}


def source_view(db, src: ResearchSource, now=None) -> dict:
    now = now or utcnow()
    r = review_state(db, src)
    doc = db.get(DocDocument, src.document_id) if src.document_id else None
    dup = db.get(ResearchSource, src.duplicate_of_id) if src.duplicate_of_id else None
    return {"id": src.public_id, "connector": src.connector, "source_type": src.source_type, "url": src.url,
            "canonical_url": src.canonical_url, "title": src.title, "publisher": src.publisher,
            "author": src.author, "published_at": src.published_at.date().isoformat() if src.published_at else None,
            "retrieved_at": src.retrieved_at.isoformat() + "Z", "content_sha256": src.content_sha256,
            "provenance": src.provenance, "quality": src.quality, "quality_basis": src.quality_basis,
            "stale": Q.is_stale(src.published_at, src.stale_after_days, now),
            "stale_after_days": src.stale_after_days, "data_status": src.data_status, "licence": src.licence,
            "status": src.status, "duplicate_of": dup.public_id if dup else None,
            "document": {"id": doc.public_id, "filename": doc.filename,
                         "excluded": bool(X.excluded_ids(db, doc.workspace_id, [doc.id]))} if doc else None,
            "claims": len(src.attributes.get("claims") or []),
            "claims_pending": len(src.attributes.get("pending_claims") or []),
            "conflicts": src.attributes.get("conflicts") or [], "error": src.attributes.get("error"),
            "review": {"action": r.action, "reason": r.reason, "at": r.created_at.isoformat() + "Z"} if r else None}
