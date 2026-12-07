"""Duplicate documents across filenames in one deal.

Exact: the latest ready versions of two documents have the same bytes (content SHA-256).
Near: their extracted segments overlap (Jaccard similarity of segment text hashes), e.g. the same workbook re-saved,
a PDF export of a deck, or a revised file with a few changed blocks. Computed from stored hashes; nothing is read or
changed. Reported for review: the system never merges or hides a document.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from db.models import DocDocument, DocSegment, DocVersion

NEAR = 0.8
OVERLAP = 0.5


def latest_ready(db, decision_id: int) -> list[tuple[DocDocument, DocVersion]]:
    out = []
    for d in db.query(DocDocument).filter_by(decision_id=decision_id).order_by(DocDocument.filename):
        v = (db.query(DocVersion).filter_by(document_id=d.id, status="ready")
             .order_by(DocVersion.version_no.desc()).first())
        if v is not None:
            out.append((d, v))
    return out


def find(db, decision_id: int) -> dict:
    docs = latest_ready(db, decision_id)
    by_sha = defaultdict(list)
    for d, v in docs:
        by_sha[v.content_sha256].append((d, v))
    exact = [{"content_sha256": sha, "documents": [_ref(d, v) for d, v in group]}
             for sha, group in by_sha.items() if len(group) > 1]
    exact_pairs = {frozenset(d.id for d, _ in g) for g in by_sha.values() if len(g) > 1}
    hashes = {}
    for d, v in docs:
        hashes[d.id] = {h for (h,) in db.query(DocSegment.text_sha256).filter_by(version_id=v.id)}
    near = []
    for (d1, v1), (d2, v2) in combinations(docs, 2):
        if v1.content_sha256 == v2.content_sha256 or any({d1.id, d2.id} <= p for p in exact_pairs):
            continue
        a, b = hashes[d1.id], hashes[d2.id]
        if not a or not b:
            continue
        shared = len(a & b)
        jac = shared / len(a | b)
        if jac >= OVERLAP:
            near.append({"kind": "near_duplicate" if jac >= NEAR else "overlapping", "similarity": round(jac, 4),
                         "shared_segments": shared, "documents": [_ref(d1, v1), _ref(d2, v2)]})
    near.sort(key=lambda x: -x["similarity"])
    return {"exact": exact, "near": near, "method": {"exact": "identical content SHA-256 of the latest ready versions",
                                                    "near": f"Jaccard similarity of segment text hashes; >= {NEAR} "
                                                            f"near duplicate, >= {OVERLAP} overlapping"}}


def _ref(d: DocDocument, v: DocVersion) -> dict:
    return {"document_id": d.public_id, "filename": d.filename, "version_id": v.public_id, "version_no": v.version_no,
            "format": v.format}
