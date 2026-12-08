"""Persistence boundary for Step 2.1: write ingestion results append-only and idempotently.

  FinanceIngestStore(db, workspace_id, decision_id).ingest(version, data, actor) ->
      runs the pure pipeline (finance.ingest) under the deal's current normalisation policy and
      analyst label mappings, then writes:
        fin_tables          one row per table content per document version (identical → no row)
        fin_facts           a new fact version only when the fact's normalised content changed
                            (keyed by logical document, sheet, section, label, occurrence, column)
        fin_ingest_issues   one row per distinct issue per document version
        fin_ingest_runs     one row per distinct result per document version
      A re-run with identical inputs writes nothing.

Writers of one deal are serialised with a transaction-scoped advisory lock (as the Phase 1 evidence
store does), so concurrent or retried ingestions see each other's work and become no-ops.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, text

from agent_runtime.common import utcnow
from db.models import (DocDocument, DocVersion, FinEntity, FinFact, FinIngestIssue, FinIngestRun, FinLabelMapping,
                       FinPolicy, FinTable)
from finance import ENGINE_VERSION
from finance import ingest as ING
from finance import normalise as NZ
from finance import taxonomy as T
from finance.policy import DEFAULT, DEFAULT_STATUS, NormalisationPolicy

ENTITY_NAMES = {"standalone": "Company (standalone)", "consolidated": "Company (consolidated)",
                "unspecified": "Company (scope not stated)"}


class MappingError(ValueError):
    pass


def _uid() -> str:
    return str(uuid.uuid4())


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


class FinanceIngestStore:
    def __init__(self, db, workspace_id: int, decision_id: int, clock=utcnow):
        self.db, self.ws, self.decision_id, self.clock = db, workspace_id, decision_id, clock

    def lock(self) -> None:
        if self.db.bind.dialect.name == "postgresql":
            self.db.execute(text("SELECT pg_advisory_xact_lock(hashtext('apex-finance'), :d)"), {"d": self.decision_id})

    # ------------------------------------------------------------------ policy
    def policy(self, create: bool = True) -> tuple[Optional[FinPolicy], NormalisationPolicy]:
        row = (self.db.query(FinPolicy).filter_by(decision_id=self.decision_id, kind="normalisation")
               .order_by(FinPolicy.version_no.desc()).first())
        if row is None:
            if not create:
                return None, DEFAULT
            row = FinPolicy(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id, kind="normalisation",
                            version_no=1, status=DEFAULT_STATUS, body=DEFAULT.body(), sha256=DEFAULT.sha256(),
                            actor="system", reason="built-in placeholder default (not an approved setting)",
                            created_at=self.clock())
            self.db.add(row)
            self.db.flush()
        return row, NormalisationPolicy.from_body(row.body)

    def set_policy(self, changes: dict, user_id: int, reason: str) -> FinPolicy:
        self.lock()
        current, pol = self.policy()
        new = NormalisationPolicy.from_body({**pol.body(), **changes})
        # A tax attestation alone does not confirm the deal settings (fiscal year end etc.): the status stays as it was.
        status = "deal_setting" if set(changes) - {"tax_attestations"} else current.status
        if new.sha256() == current.sha256 and current.status == status:
            return current
        row = FinPolicy(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id, kind="normalisation",
                        version_no=current.version_no + 1, status=status, body=new.body(), sha256=new.sha256(),
                        actor=f"user:{user_id}", actor_user_id=user_id, reason=reason, created_at=self.clock())
        self.db.add(row)
        self.db.flush()
        return row

    # ------------------------------------------------------------------ analyst label mappings
    def _latest_mappings(self) -> dict[str, FinLabelMapping]:
        sub = (self.db.query(FinLabelMapping.label_norm, func.max(FinLabelMapping.version_no).label("v"))
               .filter(FinLabelMapping.decision_id == self.decision_id).group_by(FinLabelMapping.label_norm).subquery())
        rows = (self.db.query(FinLabelMapping)
                .join(sub, (FinLabelMapping.label_norm == sub.c.label_norm) & (FinLabelMapping.version_no == sub.c.v))
                .filter(FinLabelMapping.decision_id == self.decision_id).all())
        return {r.label_norm: r for r in rows if r.action != "clear"}

    def analyst_mappings(self) -> tuple[dict[str, T.Mapping], dict[str, FinLabelMapping], str]:
        rows = self._latest_mappings()
        maps = {}
        for k, r in rows.items():
            if r.action == "ignore":
                maps[k] = T.Mapping(None, method="ignored")
            else:
                maps[k] = T.Mapping(r.line_item, r.dimension_kind, r.dimension_value, r.channel_type, "analyst")
        digest = _sha(sorted((k, r.id) for k, r in rows.items()))
        return maps, rows, digest

    def add_mapping(self, label: str, action: str, user_id: int, reason: str, line_item: Optional[str] = None,
                    channel: Optional[str] = None, channel_type: Optional[str] = None) -> FinLabelMapping:
        if action not in ("map", "ignore", "clear"):
            raise MappingError("action must be map, ignore or clear")
        if not (reason or "").strip():
            raise MappingError("a reason is required")
        norm = T.normalise_label(label)
        if not norm:
            raise MappingError("label is empty after normalisation")
        if action == "map":
            if line_item not in T.BY_ID:
                raise MappingError(f"unknown line item {line_item!r}")
            if channel_type is not None and channel_type not in set(T.CHANNELS.values()):
                raise MappingError(f"unknown channel type {channel_type!r}")
            if channel and not channel_type:
                raise MappingError("channel_type is required with a channel")
        elif line_item or channel or channel_type:
            raise MappingError("line_item/channel are only allowed with action=map")
        self.lock()
        last = (self.db.query(func.max(FinLabelMapping.version_no))
                .filter_by(decision_id=self.decision_id, label_norm=norm).scalar()) or 0
        row = FinLabelMapping(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id, label_norm=norm,
                              version_no=last + 1, action=action, line_item=line_item if action == "map" else None,
                              dimension_kind="channel" if channel else None, dimension_value=channel,
                              channel_type=channel_type, actor_user_id=user_id, reason=reason.strip(),
                              created_at=self.clock())
        self.db.add(row)
        self.db.flush()
        return row

    # ------------------------------------------------------------------ ingestion
    def _entity(self, scope: str) -> Optional[FinEntity]:
        if scope not in ENTITY_NAMES:
            return None
        row = self.db.query(FinEntity).filter_by(decision_id=self.decision_id, consolidation=scope).first()
        if row is None:
            row = FinEntity(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id,
                            name=ENTITY_NAMES[scope], consolidation=scope, created_at=self.clock())
            self.db.add(row)
            self.db.flush()
        return row

    def run_pipeline(self, version: DocVersion, doc: DocDocument, data: bytes) -> tuple[NZ.Result, FinPolicy, dict, str]:
        pol_row, pol = self.policy()
        maps, map_rows, map_sha = self.analyst_mappings()
        fmt = version.format or ("csv" if doc.filename.lower().endswith(".csv") else None)
        result = ING.run(data, fmt, NZ.DocContext(doc.public_id, doc.filename, doc.provenance), pol, pol_row.status,
                         maps)
        return result, pol_row, map_rows, map_sha

    def ingest(self, version: DocVersion, data: bytes, actor: str) -> tuple[FinIngestRun, bool]:
        """Returns (run, created). created is False when an identical result was already stored."""
        self.lock()
        doc = self.db.get(DocDocument, version.document_id)
        result, pol_row, map_rows, map_sha = self.run_pipeline(version, doc, data)
        run_sha = _sha({"r": result.result_sha256, "m": map_sha, "p": pol_row.id})
        existing = self.db.query(FinIngestRun).filter_by(document_version_id=version.id, result_sha256=run_sha).first()
        if existing is not None:
            return existing, False
        now = self.clock()
        # tables
        table_ids = {}
        for t in result.tables:
            row = self.db.query(FinTable).filter_by(document_version_id=version.id, sheet=t.sheet,
                                                    table_index=t.index, content_sha256=t.content_sha256).first()
            if row is None:
                row = FinTable(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id,
                               document_version_id=version.id, sheet=t.sheet, table_index=t.index, ref=t.ref,
                               kind=t.kind, statement_type=t.statement_type, statement_type_basis=t.statement_type_basis,
                               header=t.header, hints=t.hints, cells=t.cells, content_sha256=t.content_sha256,
                               created_at=now)
                self.db.add(row)
                self.db.flush()
            table_ids[(t.sheet, t.index)] = row.id
        # facts
        fact_ids, new_facts, new_versions = [], 0, 0
        for f in result.facts:
            content = f.content_sha256
            latest = (self.db.query(FinFact).filter_by(decision_id=self.decision_id, fact_key=f.fact_key)
                      .order_by(FinFact.version_no.desc()).first())
            mapping = map_rows.get(f.label_norm) if f.mapping_method == "analyst" else None
            if latest is not None and latest.content_sha256 == content and latest.policy_id == pol_row.id:
                fact_ids.append(latest.id)
                continue
            entity = self._entity(f.entity_scope)
            row = FinFact(
                public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id, document_id=doc.id,
                document_version_id=version.id, table_id=table_ids[(f.sheet, f.table_index)],
                entity_id=entity.id if entity else None, policy_id=pol_row.id,
                mapping_id=mapping.id if mapping else None, fact_key=f.fact_key,
                version_no=(latest.version_no + 1) if latest else 1, prior_fact_id=latest.id if latest else None,
                content_sha256=content, basis="reported", status=f.status, line_item=f.line_item,
                dimension_kind=f.dimension_kind, dimension_value=f.dimension_value, channel_type=f.channel_type,
                unit_kind=f.unit_kind, nature=f.nature, value_stated=_d(f.value_stated),
                value_normalised=_d(f.value_normalised), scale_factor=f.scale_factor, scale_source=f.scale_source,
                precision=_d(f.precision), precision_source=f.precision_source, currency=f.currency,
                currency_source=f.currency_source, tax_treatment=f.tax_treatment, sign_convention=f.sign_convention,
                period_type=f.period_type, period_start=_date(f.period_start), period_end=_date(f.period_end),
                fiscal_year=f.fiscal_year, entity_scope=f.entity_scope, accounting_basis=f.accounting_basis,
                audit_status=f.audit_status, source_tier=f.source_tier, labelled_restated=f.labelled_restated,
                forward_looking=f.forward_looking, sheet=f.sheet, cell_ref=f.cell_ref, row_label=f.row_label[:500],
                label_norm=f.label_norm[:300], column_label=f.column_label[:200], raw_text=f.raw_text[:200],
                number_format=f.number_format, formula=f.formula,
                detail={"section": f.section, "mapping_method": f.mapping_method, "is_total": f.is_total,
                        "missing": f.missing, "issue_codes": f.issue_codes, "flags": f.flags,
                        "negative_style": f.negative_style, "source_numeric_type": f.source_numeric_type,
                        "table_index": f.table_index},
                created_at=now)
            self.db.add(row)
            self.db.flush()
            fact_ids.append(row.id)
            if latest is None:
                new_facts += 1
            else:
                new_versions += 1
        summary = _summary(result)
        summary.update({"new_facts": new_facts, "new_fact_versions": new_versions,
                        "issue_keys": sorted({i.key for i in result.issues}),
                        "pipeline_result_sha256": result.result_sha256, "policy_status": pol_row.status})
        run = FinIngestRun(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id, document_id=doc.id,
                           document_version_id=version.id, policy_id=pol_row.id, mapping_set_sha256=map_sha,
                           engine_version=ENGINE_VERSION, taxonomy_version=result.taxonomy_version,
                           result_sha256=run_sha, summary=summary, fact_ids=fact_ids, actor=actor, created_at=now)
        self.db.add(run)
        self.db.flush()
        for i in result.issues:
            if self.db.query(FinIngestIssue.id).filter_by(document_version_id=version.id, issue_key=i.key).first():
                continue
            self.db.add(FinIngestIssue(public_id=_uid(), workspace_id=self.ws, decision_id=self.decision_id,
                                       document_version_id=version.id, run_id=run.id, issue_key=i.key, code=i.code,
                                       severity=i.severity, sheet=i.sheet, location=i.location, fact_key=i.fact_key,
                                       detail=i.detail, created_at=now))
        self.db.flush()
        return run, True

    # ------------------------------------------------------------------ reads
    def latest_runs(self) -> list[FinIngestRun]:
        """The latest run of the latest ingested version of each document."""
        runs = (self.db.query(FinIngestRun).filter_by(decision_id=self.decision_id)
                .order_by(FinIngestRun.document_id, FinIngestRun.document_version_id.desc(), FinIngestRun.id.desc()).all())
        from docintel.exclusions import excluded_ids

        gone = excluded_ids(self.db, self.ws, {r.document_id for r in runs})   # analyst-excluded documents
        out, seen = [], set()
        for r in runs:
            if r.document_id not in seen and r.document_id not in gone:
                seen.add(r.document_id)
                out.append(r)
        return out

    def current_facts(self, run: Optional[FinIngestRun] = None) -> list[FinFact]:
        runs = [run] if run else self.latest_runs()
        ids = [i for r in runs for i in r.fact_ids]
        if not ids:
            return []
        return self.db.query(FinFact).filter(FinFact.id.in_(ids)).order_by(FinFact.id).all()

    def current_issues(self) -> list[FinIngestIssue]:
        out = []
        for r in self.latest_runs():
            keys = set(r.summary.get("issue_keys", []))
            out += [i for i in self.db.query(FinIngestIssue).filter_by(document_version_id=r.document_version_id)
                    .order_by(FinIngestIssue.id) if i.issue_key in keys]
        return out

    def unresolved(self) -> list[dict]:
        """Unmapped labels carrying values in the current facts, grouped, with locations and documents."""
        out: dict[str, dict] = {}
        docs = {}
        for f in self.current_facts():
            if f.status != "unmapped":
                continue
            if f.document_id not in docs:
                docs[f.document_id] = self.db.get(DocDocument, f.document_id)
            e = out.setdefault(f.label_norm, {"label_norm": f.label_norm, "labels": [], "locations": [],
                                              "documents": [], "value_cells": 0})
            if f.row_label not in e["labels"]:
                e["labels"].append(f.row_label)
            row = int("".join(ch for ch in f.cell_ref.split("!")[-1] if ch.isdigit()))
            loc = f"{docs[f.document_id].filename} › {f.sheet} › row {row}"
            if loc not in e["locations"]:
                e["locations"].append(loc)
            if docs[f.document_id].filename not in e["documents"]:
                e["documents"].append(docs[f.document_id].filename)
            e["value_cells"] += 1
        return sorted(out.values(), key=lambda e: (-e["value_cells"], e["label_norm"]))


def _d(s: Optional[str]) -> Optional[Decimal]:
    return Decimal(s) if s is not None else None


def _date(s: Optional[str]) -> Optional[date]:
    return date.fromisoformat(s) if s else None


def _summary(result: NZ.Result) -> dict:
    by_status: dict[str, int] = {}
    for f in result.facts:
        by_status[f.status] = by_status.get(f.status, 0) + 1
    by_code: dict[str, int] = {}
    for i in result.issues:
        by_code[i.code] = by_code.get(i.code, 0) + 1
    return {"tables": len(result.tables), "facts": len(result.facts), "facts_by_status": by_status,
            "issues": len(result.issues), "issues_by_code": by_code, "ignored_rows": len(result.ignored),
            "unresolved_labels": len(result.unresolved())}
