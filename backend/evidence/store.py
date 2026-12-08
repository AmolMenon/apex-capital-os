"""Evidence store service: sources, versioned statements, evidence, links and audit events.

Invariants (enforced here, by triggers and by grants):
* Nothing is updated or deleted. A changed statement is a new version that supersedes the
  previous one (supersedes_id, change_reason); the previous version stays readable.
* Writing identical content again is a no-op (content hash), so re-running a diligence
  workflow does not create noise versions.
* An analyst correction is never silently overwritten: if the latest version was written by an
  analyst, a new extraction is only recorded when the extracted content itself changed (it is
  compared with the extraction the analyst reviewed); the change is flagged for review.
* Every analyst action is an audit event (who, when, what, why).
"""
from __future__ import annotations

import hashlib
import json
import uuid
from decimal import Decimal
from typing import Iterable, Optional

from sqlalchemy import text

from agent_runtime.common import utcnow
from db.models import (DocDocument, DocSegment, DocVersion, EvEvent, EvEvidence, EvLink, EvRunItem, EvSource,
                       EvStatement, EvStatementVersion)
from evidence import classify as C
from evidence.numbers import mentions


def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


class CorrectionMismatch(ValueError):
    """A correction would leave the statement's text and value saying different things."""


def _num(v) -> Optional[str]:
    if v is None:
        return None
    return format(Decimal(str(v)).normalize(), "f")


class EvidenceStore:
    def lock(self) -> None:
        """Serialise writers of one deal's evidence (projection, coverage) for the rest of the
        transaction, so concurrent or retried jobs see each other's committed work and become
        no-ops instead of racing. Released at commit/rollback."""
        if self.db.bind.dialect.name == "postgresql":
            self.db.execute(text("SELECT pg_advisory_xact_lock(hashtext('apex-evidence'), :d)"),
                            {"d": self.decision_id})

    def __init__(self, db, workspace_id: int, decision_id: int, clock=utcnow):
        self.db, self.ws, self.decision_id, self.clock = db, workspace_id, decision_id, clock
        self._sources: dict[str, EvSource] = {}
        self.link_created = False        # whether the last link() call created a new edge

    # ------------------------------------------------------------------ sources
    def source_for_version(self, version_public_id: str, source_class: str | None = None) -> EvSource:
        """The evidence source for one document version of this deal (created once)."""
        if version_public_id in self._sources:
            return self._sources[version_public_id]
        v = (self.db.query(DocVersion).join(DocDocument, DocDocument.id == DocVersion.document_id)
             .filter(DocVersion.public_id == version_public_id, DocDocument.workspace_id == self.ws,
                     DocDocument.decision_id == self.decision_id).first())
        if v is None:
            raise LookupError("document version not found for this deal")
        src = self.db.query(EvSource).filter_by(workspace_id=self.ws, decision_id=self.decision_id,
                                                document_version_id=v.id).first()
        if src is None:
            doc = self.db.get(DocDocument, v.document_id)
            prev = (self.db.query(EvSource).join(DocVersion, DocVersion.id == EvSource.document_version_id)
                    .filter(EvSource.workspace_id == self.ws, EvSource.document_id == doc.id,
                            DocVersion.version_no < v.version_no)
                    .order_by(DocVersion.version_no.desc()).first())
            prov = doc.provenance
            reliability, basis = C.RELIABILITY[C.effective_provenance(prov, source_class or "data_room")]
            src = EvSource(public_id=str(uuid.uuid4()), workspace_id=self.ws, decision_id=self.decision_id,
                           kind="consumer_pack" if prov == "public_consumer" else "document_version",
                           document_id=doc.id, document_version_id=v.id,
                           title=f"{doc.filename} (version {v.version_no})", provenance=prov,
                           supersedes_source_id=prev.id if prev else None,
                           reliability=reliability, reliability_basis=basis, source_date=None,
                           retrieved_at=v.created_at, content_sha256=v.content_sha256, created_at=self.clock())
            self.db.add(src)
            self.db.flush()
        self._sources[version_public_id] = src
        return src

    def add_source(self, *, kind: str, title: str, provenance: str, reliability: str, reliability_basis: str,
                   url: str | None = None, publisher: str | None = None, source_date=None,
                   content_sha256: str | None = None) -> EvSource:
        """A non-document source (analyst note, interview, reference call; later web snapshots
        and imports). Always explicit about reliability and date."""
        src = EvSource(public_id=str(uuid.uuid4()), workspace_id=self.ws, decision_id=self.decision_id, kind=kind,
                       title=title[:300], provenance=provenance, reliability=reliability,
                       reliability_basis=reliability_basis[:300], url=url, publisher=publisher,
                       source_date=source_date, retrieved_at=self.clock(), content_sha256=content_sha256,
                       created_at=self.clock())
        self.db.add(src)
        self.db.flush()
        return src

    def segment_anchor(self, segment_id: int) -> tuple[Optional[dict], Optional[str]]:
        seg = self.db.query(DocSegment).filter_by(id=segment_id, workspace_id=self.ws,
                                                  decision_id=self.decision_id).first()
        return (seg.anchor, seg.anchor_label) if seg else (None, None)

    # ------------------------------------------------------------------ statements
    def statement(self, key: str, *, kind: str, module: str, subject: str = "company", metric: str | None = None,
                  period: str | None = None, created_by_kind: str = "extraction",
                  created_by: int | None = None) -> EvStatement:
        st = self.db.query(EvStatement).filter_by(workspace_id=self.ws, decision_id=self.decision_id,
                                                  stmt_key=key[:300]).first()
        if st is None:
            st = EvStatement(public_id=str(uuid.uuid4()), workspace_id=self.ws, decision_id=self.decision_id,
                             stmt_key=key[:300], kind=kind, module=module, subject=subject[:200], metric=metric,
                             period=period, created_by_kind=created_by_kind, created_by=created_by,
                             created_at=self.clock())
            self.db.add(st)
            self.db.flush()
        return st

    def latest(self, statement_id: int) -> Optional[EvStatementVersion]:
        return (self.db.query(EvStatementVersion).filter_by(workspace_id=self.ws, statement_id=statement_id)
                .order_by(EvStatementVersion.version_no.desc()).first())

    def latest_many(self, statement_ids: Iterable[int] | None = None) -> dict[int, EvStatementVersion]:
        """Current (latest) version of each statement of the deal."""
        ids = None if statement_ids is None else list(statement_ids)
        if ids == []:
            return {}
        sql = """SELECT DISTINCT ON (v.statement_id) v.id FROM ev_statement_versions v
                 JOIN ev_statements s ON s.id = v.statement_id
                 WHERE s.workspace_id = :ws AND s.decision_id = :dec""" + \
              (" AND v.statement_id = ANY(:ids)" if ids is not None else "") + \
              " ORDER BY v.statement_id, v.version_no DESC"
        vids = [r[0] for r in self.db.execute(text(sql), {"ws": self.ws, "dec": self.decision_id,
                                                          **({"ids": ids} if ids is not None else {})})]
        return {v.statement_id: v for v in
                self.db.query(EvStatementVersion).filter(EvStatementVersion.id.in_(vids)).all()} if vids else {}

    def statements(self) -> list[EvStatement]:
        return self.db.query(EvStatement).filter_by(workspace_id=self.ws, decision_id=self.decision_id).all()

    @staticmethod
    def content_hash(text_: str, value, unit, period, classification, verification, lifecycle, evidence: list[dict],
                     attributes: dict) -> str:
        # Evidence identity is WHAT was quoted, from WHICH logical document, WHERE: the document (not
        # one of its versions or rows), the location label and the verbatim quote. Reprocessing or
        # re-saving a document with unchanged text yields the same identity, so unchanged evidence is
        # not re-versioned (it stays traceable to the version it was first quoted from; see
        # evidence/revisions.py). A changed quote or location is a new version citing the new document
        # version; the previous version and its evidence are kept.
        ev = sorted((f"doc:{e['source'].document_id}" if e["source"].document_id else e["source"].public_id,
                     e.get("anchor_label") or "", e.get("quote") or "", e.get("role", "supports")) for e in evidence)
        payload = {"t": text_, "v": _num(value), "u": unit, "p": period, "c": classification, "ver": verification,
                   "l": lifecycle, "e": ev, "a": {k: attributes[k] for k in sorted(attributes)
                                                    if k not in ("based_on_sha256", "analyst_review_required")}}
        return sha(json.dumps(payload, sort_keys=True, default=str))

    def write(self, st: EvStatement, *, text_: str, classification: str, verification: str, origin: str,
              evidence: list[dict] | None = None, value=None, unit: str | None = None, currency: str | None = None,
              period: str | None = None, lifecycle: str = "active", run_id: int | None = None,
              stage: str | None = None, item_id: str | None = None, attributes: dict | None = None,
              change_reason: str | None = None, created_by: int | None = None, confidence: str | None = "auto",
              source_date=None) -> tuple[EvStatementVersion, bool]:
        """Record a version of a statement. Returns (version, created). Identical content to the
        current version is not re-recorded."""
        if classification not in C.CLASSES or verification not in C.VERIFICATION:
            raise ValueError("invalid classification or verification")
        evidence = evidence or []
        attributes = dict(attributes or {})
        h = self.content_hash(text_, value, unit, period, classification, verification, lifecycle, evidence,
                              attributes)
        prev = self.latest(st.id)
        if prev is not None:
            if prev.content_sha256 == h:
                return prev, False
            if origin not in ("analyst",) and prev.attributes.get("based_on_sha256") == h:
                # the current version was derived (by an analyst, or by a rule such as a dispute)
                # from exactly this extraction: re-extracting it changes nothing
                return prev, False
            if prev.origin == "analyst" and origin != "analyst":
                attributes["analyst_review_required"] = True
                change_reason = (change_reason + "; " if change_reason else "") + \
                    "extraction changed after analyst review"
        if confidence == "auto":
            confidence = C.confidence(classification, verification, attributes.get("inputs_verified"))
        v = EvStatementVersion(workspace_id=self.ws, statement_id=st.id, version_no=(prev.version_no + 1) if prev else 1,
                               text=text_, value_num=None if value is None else Decimal(str(value)), unit=unit,
                               currency=currency, period=period, classification=classification,
                               verification=verification, confidence=confidence, lifecycle=lifecycle, origin=origin,
                               run_id=run_id, stage=stage, item_id=item_id, content_sha256=h,
                               supersedes_id=prev.id if prev else None,
                               change_reason=(change_reason or ("first recorded" if prev is None else None)),
                               attributes=attributes, created_by=created_by, source_date=source_date,
                               created_at=self.clock())
        self.db.add(v)
        self.db.flush()
        for e in evidence:
            q = e.get("quote")
            self.db.add(EvEvidence(workspace_id=self.ws, version_id=v.id, source_id=e["source"].id,
                                   segment_id=e.get("segment_id"), anchor=e.get("anchor"),
                                   anchor_label=e.get("anchor_label"), quote=q, quote_sha256=sha(q) if q else None,
                                   quote_verified=bool(e.get("quote_verified")), role=e.get("role", "supports"),
                                   created_at=self.clock()))
        if prev is not None and prev.origin == "analyst" and origin != "analyst":
            self.event("extraction_changed_after_review", "system", statement=st, version=v,
                       detail={"previous_version": prev.version_no})
        self.db.flush()
        return v, True

    def evidence_of(self, version_ids: Iterable[int]) -> dict[int, list[EvEvidence]]:
        out: dict[int, list[EvEvidence]] = {}
        ids = list(version_ids)
        if ids:
            for e in self.db.query(EvEvidence).filter(EvEvidence.workspace_id == self.ws,
                                                      EvEvidence.version_id.in_(ids)).order_by(EvEvidence.id):
                out.setdefault(e.version_id, []).append(e)
        return out

    def citing_segments(self, segment_ids: Iterable[int]) -> dict[int, set[int]]:
        """segment id -> statements whose CURRENT version cites it."""
        segs = list(segment_ids)
        if not segs:
            return {}
        by_version = {v.id: s for s, v in self.latest_many().items()}
        out: dict[int, set[int]] = {}
        for e in self.db.query(EvEvidence).filter(EvEvidence.workspace_id == self.ws,
                                                  EvEvidence.segment_id.in_(segs),
                                                  EvEvidence.version_id.in_(list(by_version) or [0])):
            out.setdefault(e.segment_id, set()).add(by_version[e.version_id])
        return out

    def citing_quote(self, segment_id: int, quote: str) -> set[int]:
        """Statements whose CURRENT version cites this segment with a quote that overlaps the
        given quote (one contains the other, after whitespace/case normalisation). Segment-level
        matching would wrongly tie every number on a slide to a contradiction about one of them."""
        norm = lambda t: " ".join((t or "").lower().split())   # noqa: E731
        q = norm(quote)
        by_version = {v.id: s for s, v in self.latest_many().items()}
        out = set()
        for e in self.db.query(EvEvidence).filter(EvEvidence.workspace_id == self.ws, EvEvidence.segment_id == segment_id,
                                                  EvEvidence.version_id.in_(list(by_version) or [0])):
            eq = norm(e.quote)
            if eq and q and (eq in q or q in eq):
                out.add(by_version[e.version_id])
        return out

    # ------------------------------------------------------------------ links
    def link(self, from_id: int, to_id: int, relation: str, *, origin: str, run_id: int | None = None,
             note: str | None = None, created_by: int | None = None) -> Optional[EvLink]:
        if from_id == to_id:
            return None
        if relation not in C.RELATIONS:
            raise ValueError("invalid relation")
        ln = self.db.query(EvLink).filter_by(from_statement_id=from_id, to_statement_id=to_id, relation=relation).first()
        self.link_created = ln is None
        if ln is None:
            ln = EvLink(public_id=str(uuid.uuid4()), workspace_id=self.ws, decision_id=self.decision_id,
                        from_statement_id=from_id, to_statement_id=to_id, relation=relation, origin=origin,
                        run_id=run_id, note=(note or None) and note[:500], created_by=created_by,
                        created_at=self.clock())
            self.db.add(ln)
            self.db.flush()
        return ln

    def retracted_links(self) -> set[int]:
        state: dict[int, str] = {}
        for e in (self.db.query(EvEvent).filter(EvEvent.workspace_id == self.ws, EvEvent.decision_id == self.decision_id,
                                                EvEvent.action.in_(("link_retracted", "link_restored")))
                  .order_by(EvEvent.id)):
            state[e.link_id] = e.action
        return {k for k, a in state.items() if a == "link_retracted"}

    def links(self, statement_ids: Iterable[int] | None = None, active_only: bool = True) -> list[EvLink]:
        q = self.db.query(EvLink).filter_by(workspace_id=self.ws, decision_id=self.decision_id)
        if statement_ids is not None:
            ids = list(statement_ids)
            q = q.filter((EvLink.from_statement_id.in_(ids)) | (EvLink.to_statement_id.in_(ids)))
        rows = q.order_by(EvLink.id).all()
        if active_only:
            gone = self.retracted_links()
            rows = [ln for ln in rows if ln.id not in gone]
        return rows

    # ------------------------------------------------------------------ audit
    def event(self, action: str, actor: str, *, statement: EvStatement | None = None,
              version: EvStatementVersion | None = None, link: EvLink | None = None,
              requirement_key: str | None = None, user_id: int | None = None, comment: str | None = None,
              detail: dict | None = None) -> EvEvent:
        ev = EvEvent(workspace_id=self.ws, decision_id=self.decision_id, statement_id=statement.id if statement else None,
                     version_id=version.id if version else None, link_id=link.id if link else None,
                     requirement_key=requirement_key, action=action[:40], actor=actor[:80], actor_user_id=user_id,
                     comment=comment, detail=detail, created_at=self.clock())
        self.db.add(ev)
        self.db.flush()
        return ev

    def events(self, statement_id: int | None = None) -> list[EvEvent]:
        q = self.db.query(EvEvent).filter_by(workspace_id=self.ws, decision_id=self.decision_id)
        if statement_id is not None:
            q = q.filter_by(statement_id=statement_id)
        return q.order_by(EvEvent.id).all()

    # ------------------------------------------------------------------ run items
    def map_item(self, run_id: int, item_id: str, st: EvStatement, v: EvStatementVersion) -> None:
        if self.db.query(EvRunItem).filter_by(run_id=run_id, item_id=item_id[:120]).first() is None:
            self.db.add(EvRunItem(workspace_id=self.ws, run_id=run_id, item_id=item_id[:120], statement_id=st.id,
                                  version_id=v.id, created_at=self.clock()))
            self.db.flush()

    def run_items(self, run_id: int) -> dict[str, int]:
        return {r.item_id: r.statement_id for r in
                self.db.query(EvRunItem).filter_by(workspace_id=self.ws, run_id=run_id).all()}

    # ------------------------------------------------------------------ analyst actions
    def copy_version(self, st: EvStatement, *, origin: str, change_reason: str, user_id: int | None = None,
                     **changes) -> EvStatementVersion:
        """A new version that keeps the current content and evidence except for `changes`
        (classification, verification, lifecycle, text_, value, unit, period, attributes)."""
        cur = self.latest(st.id)
        if cur is None:
            raise LookupError("statement has no content")
        ev = [{"source": self.db.get(EvSource, e.source_id), "segment_id": e.segment_id, "anchor": e.anchor,
               "anchor_label": e.anchor_label, "quote": e.quote, "quote_verified": e.quote_verified, "role": e.role}
              for e in self.evidence_of([cur.id]).get(cur.id, [])]
        attrs = dict(cur.attributes or {})
        attrs.pop("analyst_review_required", None)
        if origin in ("analyst", "rule") and changes.get("lifecycle", cur.lifecycle) == cur.lifecycle:
            # remember which extraction this derived version rests on (idempotent re-projection)
            attrs["based_on_sha256"] = attrs.get("based_on_sha256") or cur.content_sha256
        cls = changes.get("classification", cur.classification)
        ver = changes.get("verification", cur.verification)
        attrs.update(changes.get("attributes") or {})
        v, _ = self.write(st, text_=changes.get("text_", cur.text), classification=cls, verification=ver,
                          origin=origin, evidence=ev, value=changes.get("value", cur.value_num),
                          unit=changes.get("unit", cur.unit), currency=cur.currency,
                          period=changes.get("period", cur.period), lifecycle=changes.get("lifecycle", cur.lifecycle),
                          attributes=attrs,
                          change_reason=change_reason, created_by=user_id, run_id=changes.get("run_id", cur.run_id),
                          stage=cur.stage, item_id=cur.item_id,
                          confidence=C.confidence(cls, ver, attrs.get("inputs_verified")), source_date=cur.source_date)
        return v

    def _analyst_version(self, st: EvStatement, user_id: int, *, change_reason: str, **changes) -> EvStatementVersion:
        return self.copy_version(st, origin="analyst", change_reason=change_reason, user_id=user_id, **changes)

    def reclassify(self, st: EvStatement, user_id: int, classification: str, reason: str) -> EvStatementVersion:
        cur = self.latest(st.id)
        if classification == cur.classification:
            return cur
        v = self._analyst_version(st, user_id, classification=classification,
                                  change_reason=f"analyst reclassified {cur.classification} -> {classification}: {reason}")
        self.event("classification_changed", f"user:{user_id}", statement=st, version=v, user_id=user_id,
                   comment=reason, detail={"from": cur.classification, "to": classification,
                                           "from_version": cur.version_no})
        return v

    def correct(self, st: EvStatement, user_id: int, reason: str, **fields) -> EvStatementVersion:
        """Analyst correction of text, value, unit or period. Appends a new analyst version (the extracted
        version and its evidence stay in the history); records which fields changed, from what, and why."""
        cur = self.latest(st.id)
        if cur is None:
            raise LookupError("statement has no content")
        if cur.lifecycle != "active":
            raise ValueError("only an active statement can be corrected")
        before = {"text": cur.text, "value": _num(cur.value_num), "unit": cur.unit, "period": cur.period}
        changes, changed = {}, {}
        for k, v in fields.items():
            if v is None:
                continue
            if k == "value":
                v = Decimal(str(v))
                if _num(v) == before["value"]:
                    continue
            elif v == before[k]:
                continue
            changes["text_" if k == "text" else k] = v
            changed[k] = {"from": before[k], "to": _num(v) if k == "value" else v}
        if not changed:
            return cur
        if "value" in changed:
            old_v, new_v = changed["value"]["from"], changed["value"]["to"]
            text_after = changes.get("text_", cur.text)
            if mentions(text_after, old_v) and not mentions(text_after, new_v):
                raise CorrectionMismatch(
                    f"the text still states the old value {old_v}: correct the text so that it states {new_v} "
                    "(or no longer states a number)")
        prior = list((cur.attributes or {}).get("corrected_fields") or [])
        changes["attributes"] = {"analyst_corrected": True, "corrected_fields": sorted(set(prior) | set(changed))}
        v = self._analyst_version(st, user_id, change_reason=f"analyst corrected {', '.join(sorted(changed))}: {reason}",
                                  **changes)
        self.event("corrected", f"user:{user_id}", statement=st, version=v, user_id=user_id, comment=reason,
                   detail={"changes": changed, "from_version": cur.version_no})
        return v

    def set_verification(self, st: EvStatement, user_id: int, status: str, reason: str) -> EvStatementVersion:
        cur = self.latest(st.id)
        if cur.verification == status:
            return cur                    # no genuine change: no version, no event
        v = self._analyst_version(st, user_id, verification=status,
                                  change_reason=f"analyst set verification {cur.verification} -> {status}: {reason}")
        self.event({"analyst_verified": "verified", "rejected": "rejected", "disputed": "disputed",
                    "unverified": "verification_reset", "source_verified": "verification_reset"}[status],
                   f"user:{user_id}", statement=st, version=v, user_id=user_id, comment=reason,
                   detail={"from": cur.verification, "to": status, "from_version": cur.version_no})
        return v
