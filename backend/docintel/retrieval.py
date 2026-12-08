"""Tenant-scoped hybrid retrieval with verifiable citations.

Every query is constrained to one workspace AND one decision, and to the latest
READY version of each document. Keyword (PostgreSQL full-text, ts_rank_cd) and
vector rankings (same embedding model only) are fused with Reciprocal Rank Fusion.

Vector scoring (settings.VECTOR_SEARCH): embeddings are stored as real[]. With the
pgvector extension installed they are scored by pgvector (`<=>` cosine distance);
without it (e.g. a platform that does not allow the extension) by an exact SQL
dot product over the same arrays. Embeddings are unit length, so both orderings
are identical (tests/test_docintel_durable.py).

Each result is an Evidence item carrying the exact stored segment text, its
source anchor, and the hashes needed to verify it. The database recomputes
sha256(text) on every read; a segment whose text no longer matches its recorded
hash is never returned by search and never verifies a quote.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

from sqlalchemy import text

import logging

from docintel.embeddings import get_embedder
from services.ingestion_service import IngestionService

logger = logging.getLogger("apex.docintel")
RRF_K = 60
MODES = ("hybrid", "keyword", "semantic")
MAX_QUERY_CHARS = 1000

# The latest ready version of each document that an analyst has not excluded (doc_exclusions: latest row wins).
# Excluded documents keep their versions and segments (earlier citations still resolve via get_segment), but are not
# searched, scanned or listed for later analysis.
_LATEST_READY = """
    SELECT DISTINCT ON (v.document_id) v.id FROM doc_versions v
    WHERE v.workspace_id = :ws AND v.status = 'ready'
      AND v.document_id NOT IN (
        SELECT x.document_id FROM (
          SELECT DISTINCT ON (e.document_id) e.document_id, e.action FROM doc_exclusions e
          WHERE e.workspace_id = :ws ORDER BY e.document_id, e.id DESC) x
        WHERE x.action = 'exclude')
    ORDER BY v.document_id, v.version_no DESC
"""


class SegmentNotFound(Exception):
    pass


class VectorBackendUnavailable(RuntimeError):
    pass


def vector_backend(db) -> str:
    """'pgvector' or 'array' for this database and settings.VECTOR_SEARCH."""
    from core.config import settings

    mode = settings.VECTOR_SEARCH
    if mode == "array":
        return "array"
    installed = bool(db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar())
    if installed:
        return "pgvector"
    if mode == "pgvector":
        raise VectorBackendUnavailable("VECTOR_SEARCH=pgvector but the vector extension is not installed")
    return "array"


@dataclass
class Evidence:
    segment_id: int
    document_id: str
    version_id: str
    version_no: int
    filename: str
    content_sha256: str       # hash of the original file bytes of this version
    text_sha256: str          # hash of `text`, to verify it was not altered
    anchor: dict
    anchor_label: str
    kind: str
    text: str
    score: float
    keyword_rank: Optional[int]
    semantic_rank: Optional[int]
    embedding_model: Optional[str]
    integrity_verified: bool = True
    latest_version: bool = True     # False: the document has a newer ready version (superseded text)
    provenance: Optional[str] = None   # tagged at upload; public_consumer = Apex consumer evidence pack

    def to_dict(self) -> dict:
        return asdict(self)


def search(db, *, workspace_id: int, decision_id: int, query: str, k: int = 8, mode: str = "hybrid",
           embedder=None) -> list[Evidence]:
    query = (query or "").strip()
    if not query or len(query) > MAX_QUERY_CHARS:
        raise ValueError("query must be 1-1000 characters")
    if mode not in MODES or not 1 <= k <= 50:
        raise ValueError("invalid mode or k")
    pool = k * 4
    scope = {"ws": workspace_id, "dec": decision_id, "n": pool}
    keyword, semantic = [], []
    if mode in ("hybrid", "keyword"):
        keyword = [r[0] for r in db.execute(text(f"""
            SELECT s.id FROM doc_segments s, websearch_to_tsquery('english', :q) q
            WHERE s.workspace_id = :ws AND s.decision_id = :dec AND s.version_id IN ({_LATEST_READY})
              AND s.tsv @@ q
            ORDER BY ts_rank_cd(s.tsv, q) DESC, s.id LIMIT :n"""), {**scope, "q": query})]
    if mode in ("hybrid", "semantic"):
        embedder = embedder or get_embedder()
        qvec = embedder.embed(query)
        if vector_backend(db) == "pgvector":
            order, params = "CAST(s.embedding AS vector) <=> CAST(:qv AS vector)", \
                {"qv": "[" + ",".join(f"{x:.6f}" for x in qvec) + "]"}
        else:  # exact fallback: dot product of unit vectors (= 1 - cosine distance)
            order, params = ("(SELECT -sum(a * b) FROM unnest(s.embedding, CAST(:qv AS real[])) AS t(a, b))",
                             {"qv": [float(x) for x in qvec]})
        semantic = [r[0] for r in db.execute(text(f"""
            SELECT s.id FROM doc_segments s JOIN doc_versions v ON v.id = s.version_id
            WHERE s.workspace_id = :ws AND s.decision_id = :dec AND s.version_id IN ({_LATEST_READY})
              AND v.embedding_model = :model AND s.embedding IS NOT NULL
            ORDER BY {order}, s.id LIMIT :n"""), {**scope, **params, "model": embedder.name})]
    scores: dict[int, float] = {}
    for ranking in (keyword, semantic):
        for rank, seg_id in enumerate(ranking, start=1):
            scores[seg_id] = scores.get(seg_id, 0.0) + 1.0 / (RRF_K + rank)
    ranked = sorted(scores, key=lambda i: (-scores[i], i))[:k]
    if not ranked:
        return []
    rows = {}
    for r in _rows(db, workspace_id, decision_id, ranked):
        if r.intact:
            rows[r.id] = r
        else:  # never cite evidence whose text no longer matches its recorded hash
            logger.warning("segment %s failed its integrity check and was excluded", r.id)
    k_rank = {s: i for i, s in enumerate(keyword, start=1)}
    s_rank = {s: i for i, s in enumerate(semantic, start=1)}
    return [_evidence(rows[i], round(scores[i], 6), k_rank.get(i), s_rank.get(i)) for i in ranked if i in rows]


def scan_terms(db, *, workspace_id: int, decision_id: int, terms: list[str], exclude_provenance=("public_consumer",),
               limit: int = 20) -> dict:
    """Exhaustive (not ranked) case-insensitive scan of every segment of the latest ready
    version of each document. Used before declaring information missing, so that "not
    found" means "not present in N documents" rather than "not in the top-k results".
    Returns {"documents_searched", "matches": [{segment_id, filename, anchor_label, term}]}."""
    terms = [t.strip() for t in terms if t and t.strip()][:30]
    excl = list(exclude_provenance or ())
    scope = {"ws": workspace_id, "dec": decision_id, "excl": excl}
    prov = "AND (d.provenance IS NULL OR NOT (d.provenance = ANY(:excl)))"
    docs = db.execute(text(f"""
        SELECT count(DISTINCT s.document_id) FROM doc_segments s JOIN doc_documents d ON d.id = s.document_id
        WHERE s.workspace_id = :ws AND s.decision_id = :dec AND s.version_id IN ({_LATEST_READY}) {prov}"""),
        scope).scalar() or 0
    matches = []
    for term in terms:
        rows = db.execute(text(f"""
            SELECT s.id, d.filename, s.anchor_label FROM doc_segments s JOIN doc_documents d ON d.id = s.document_id
            WHERE s.workspace_id = :ws AND s.decision_id = :dec AND s.version_id IN ({_LATEST_READY}) {prov}
              AND s.text ILIKE :pat
            ORDER BY s.id LIMIT :n"""), {**scope, "pat": "%" + _like_escape(term) + "%", "n": limit}).all()
        matches += [{"segment_id": r.id, "filename": r.filename, "anchor_label": r.anchor_label, "term": term}
                    for r in rows]
    return {"documents_searched": int(docs), "matches": matches[:limit]}


def document_segment_ids(db, *, workspace_id: int, decision_id: int, document_id: str, limit: int) -> list[int]:
    """Segment ids of the latest ready version of one document (by public id), in order;
    empty if the document has more than `limit` segments."""
    ids = [r[0] for r in db.execute(text(f"""
        SELECT s.id FROM doc_segments s JOIN doc_documents d ON d.id = s.document_id
        WHERE s.workspace_id = :ws AND s.decision_id = :dec AND d.public_id = :doc
          AND s.version_id IN ({_LATEST_READY}) ORDER BY s.id LIMIT :n"""),
        {"ws": workspace_id, "dec": decision_id, "doc": document_id, "n": limit + 1})]
    return [] if len(ids) > limit else ids


def _like_escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_segment(db, *, workspace_id: int, decision_id: int, segment_id: int) -> Evidence:
    rows = _rows(db, workspace_id, decision_id, [segment_id])
    if not rows:
        raise SegmentNotFound("segment not found")  # same answer for "absent" and "other tenant"
    return _evidence(rows[0], 0.0, None, None)


def verify_quote(db, *, workspace_id: int, decision_id: int, segment_id: int, quote: str) -> bool:
    """True iff `quote` occurs (after canonical normalisation) in the stored segment text."""
    seg = get_segment(db, workspace_id=workspace_id, decision_id=decision_id, segment_id=segment_id)
    if not seg.integrity_verified:
        return False
    q = IngestionService.normalize_text(quote or "")
    return bool(q) and q in IngestionService.normalize_text(seg.text)


def _rows(db, workspace_id, decision_id, ids):
    return db.execute(text("""
        SELECT s.id, s.kind, s.anchor, s.anchor_label, s.text, s.text_sha256, v.public_id AS version_id,
               v.version_no, v.content_sha256, v.embedding_model, d.public_id AS document_id, d.filename,
               d.provenance,
               encode(sha256(convert_to(s.text, 'UTF8')), 'hex') = s.text_sha256 AS intact,
               NOT EXISTS (SELECT 1 FROM doc_versions n WHERE n.document_id = v.document_id AND n.status = 'ready'
                           AND n.version_no > v.version_no) AS latest
        FROM doc_segments s JOIN doc_versions v ON v.id = s.version_id JOIN doc_documents d ON d.id = s.document_id
        WHERE s.id = ANY(:ids) AND s.workspace_id = :ws AND s.decision_id = :dec AND v.status = 'ready'"""),
        {"ids": list(ids), "ws": workspace_id, "dec": decision_id}).all()


def _evidence(r, score, k_rank, s_rank) -> Evidence:
    return Evidence(segment_id=r.id, document_id=r.document_id, version_id=r.version_id, version_no=r.version_no,
                    filename=r.filename, content_sha256=r.content_sha256, text_sha256=r.text_sha256,
                    anchor=r.anchor, anchor_label=r.anchor_label, kind=r.kind, text=r.text, score=score,
                    keyword_rank=k_rank, semantic_rank=s_rank, embedding_model=r.embedding_model,
                    integrity_verified=bool(r.intact), latest_version=bool(r.latest), provenance=r.provenance)
