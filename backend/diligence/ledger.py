"""The finance ledger as the diligence workflow sees it (M2: one calculation path).

When a deal's workbooks have been ingested, the diligence run must not re-derive revenue, costs or customers
from model-extracted figures while the Financials tab uses the normalised facts. This module freezes, when a
diligence run starts, the deal's current **normalised** facts in the vocabulary of the diligence playbook:

- the same period resolution as the financial-analysis engine (`build_periods`): scope preference, conflicts
  kept as conflicts, forward-looking rows and dimension rows (channels) excluded;
- only facts the engine itself would use (status `normalised`), so an unattested GST treatment, an unmapped
  label or a missing currency keep the figure out of diligence exactly as they keep it out of the engine;
- each figure keeps its workbook cell and a verbatim quote: the spreadsheet row as stored in the document's
  hash-checked segment, so the diligence validator checks it like any other citation.

Analyst corrections (label mappings, policy changes, GST attestations) reach diligence through re-ingestion:
the next run's snapshot carries the corrected facts. The snapshot is stored with the run, so a run is
reproducible whatever is ingested afterwards.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Optional

from db.models import DocDocument, DocSegment, DocVersion

# finance line item -> (diligence figure metric, unit). Only items whose meaning is the same on both sides.
LEDGER_METRICS: dict[str, tuple[str, str]] = {
    "net_revenue": ("revenue", "currency"),
    "cogs": ("cogs", "currency"),
    "gross_profit": ("gross_profit", "currency"),
    "marketing": ("marketing_spend", "currency"),
    "fulfilment": ("fulfillment_cost", "currency"),
    "net_income": ("net_income", "currency"),
    "cash": ("cash_balance", "currency"),
    "new_customers": ("new_customers", "count"),
    "active_customers": ("active_customers", "count"),
    "repeat_customers": ("repeat_customers", "count"),
    "orders_placed": ("orders", "count"),
    "headcount": ("headcount", "count"),
    "skus": ("skus", "count"),
}
SNAPSHOT_VERSION = 1


def _period(p) -> Optional[str]:
    """Diligence period label (see `diligence.financials.normalize_period`) or None when not representable."""
    if p.type == "FY" and p.label.startswith("FY"):
        return p.label
    if p.type == "FM" and p.start:
        return p.start.strftime("%Y-%m")
    if p.type == "POINT" and p.end:      # balances: the month they are stated at
        return p.end.strftime("%Y-%m")
    return None


def _row_line(text: str, row: int) -> Optional[str]:
    for line in text.split("\n"):
        if line.startswith(f"{row}: "):
            return line
    return None


def _quote(db, fact) -> tuple[Optional[int], Optional[str]]:
    """(segment id, verbatim row line) of the fact's cell in its document version's segments."""
    m = re.search(r"(\d+)$", fact.cell_ref.split("!")[-1])
    if not m:
        return None, None
    row = int(m.group(1))
    for seg in (db.query(DocSegment).filter_by(version_id=fact.document_version_id)
                .order_by(DocSegment.seq)):
        if (seg.anchor or {}).get("sheet") not in (None, fact.sheet):
            continue
        line = _row_line(seg.text, row)
        if line and fact.raw_text and fact.raw_text in line:
            return seg.id, line
    return None, None


def snapshot(db, workspace_id: int, decision_id: int) -> Optional[dict]:
    """The ledger snapshot for a new diligence run, or None when no workbook has been ingested."""
    from finance.engine.analysis import build_periods
    from finance.ingest_store import FinanceIngestStore

    store = FinanceIngestStore(db, workspace_id, decision_id)
    facts = store.current_facts()
    if not facts:
        return None
    by_id = {f.public_id: f for f in facts}
    docs = {f.document_id for f in facts}
    names = {d.id: d.filename for d in db.query(DocDocument).filter(DocDocument.id.in_(docs))}
    versions = {v.id: v.public_id for v in db.query(DocVersion).filter(
        DocVersion.id.in_({f.document_version_id for f in facts}))}
    periods, _ = build_periods(facts, names)

    out, excluded = [], {"not_normalised": 0, "unmapped_line_item": 0, "period_not_supported": 0, "no_quote": 0}
    excluded["not_normalised"] = sum(1 for f in facts if f.status != "normalised")
    # Facts the ledger holds but cannot use (e.g. revenue whose GST treatment is not stated): diligence must not
    # use the same cell through a model-extracted figure either, or the two paths would disagree again.
    withheld = []
    for f in facts:
        if f.status == "normalised" or f.line_item not in LEDGER_METRICS or f.forward_looking or f.dimension_value:
            continue
        label = _period(SimpleNamespace(type=f.period_type, label=f"FY{f.fiscal_year}" if f.fiscal_year else "",
                                        start=f.period_start, end=f.period_end))
        if label is None:
            continue
        withheld.append({"fact_id": f.public_id, "metric": LEDGER_METRICS[f.line_item][0], "period": label,
                         "document": names.get(f.document_id), "document_version": versions.get(f.document_version_id),
                         "cell": f.cell_ref, "status": f.status, "missing": list((f.detail or {}).get("missing", [])),
                         "issue_codes": list((f.detail or {}).get("issue_codes", []))})

    def add(line_item, period, value, source_id, conflict=False):
        fact = by_id[source_id]
        seg_id, quote = _quote(db, fact)
        if seg_id is None:
            excluded["no_quote"] += 1
            return
        metric, unit = LEDGER_METRICS[line_item]
        out.append({"fact_id": fact.public_id, "line_item": line_item, "metric": metric, "period": period,
                    "value": str(value), "unit": unit, "currency": fact.currency, "document": names.get(fact.document_id),
                    "document_version": versions.get(fact.document_version_id), "cell": fact.cell_ref,
                    "segment_id": seg_id, "quote": quote, "flags": list((fact.detail or {}).get("flags", [])),
                    "conflict": conflict})

    for p in sorted(periods.values(), key=lambda p: p.label):
        label = _period(p)
        for li, (value, src) in sorted(p.lines.items()):
            if li not in LEDGER_METRICS:
                excluded["unmapped_line_item"] += 1
                continue
            if label is None:
                excluded["period_not_supported"] += 1
                continue
            add(li, label, value, src["id"])
        for li, values in sorted(p.conflicts.items()):
            if li in LEDGER_METRICS and label is not None:
                for v in values:      # both sides: diligence reports the input as conflicting, like the engine
                    add(li, label, v["value"], v["source"]["id"], conflict=True)
    _, policy = store.policy(create=False)
    return {"version": SNAPSHOT_VERSION, "facts": out, "withheld": withheld, "excluded": excluded,
            "policy_sha256": policy.sha256()}


# ---------------------------------------------------------------------- analyst market models (M3, acceptance F9)
INDEPENDENT_BASES = ("third_party", "public_record")


def _drivers(inputs: dict) -> list[dict]:
    """Every sourced driver of a market-sizing model's inputs (claims excluded: they are what is challenged)."""
    out = []

    def visit(node, path):
        if isinstance(node, dict):
            if "value" in node and ("basis" in node or "source" in node):
                out.append({"driver": path, "value": None if node.get("value") is None else str(node["value"]),
                            "basis": node.get("basis") or "analyst_assumption", "source": node.get("source")})
                return
            for k, v in node.items():
                if k != "claims":
                    visit(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                visit(v, f"{path}[{i}]")
    visit(inputs or {}, "")
    return out


def market_snapshot(db, decision_id: int) -> list[dict]:
    """The latest version of each analyst market-sizing model, with its computed TAM/SAM/SOM and the basis of every
    driver. A model counts as an **independent** estimate only if it computed a TAM, no driver rests on a management
    claim, and at least one driver is third-party or a public record. Driver sources are as the analyst stated them:
    the platform has not verified them against documents, and the snapshot says so."""
    from db.models import FinCalculation, FinCalcRun, FinModel

    names = [n for (n,) in db.query(FinModel.name).filter_by(decision_id=decision_id, kind="market_sizing").distinct()]
    out = []
    for name in sorted(names):
        model = (db.query(FinModel).filter_by(decision_id=decision_id, kind="market_sizing", name=name)
                 .order_by(FinModel.version_no.desc()).first())
        run = db.query(FinCalcRun).filter_by(model_id=model.id).order_by(FinCalcRun.id.desc()).first()
        calcs = {c.metric: c.result for c in db.query(FinCalculation).filter_by(run_id=run.id)} if run else {}

        def val(metric):
            c = calcs.get(metric) or {}
            v = c.get("value")
            return str(v) if v is not None and not isinstance(v, (dict, list)) else None
        drivers = _drivers(model.inputs)
        bases = sorted({d["basis"] for d in drivers})
        independent = (val("tam_bottom_up") is not None and "management_claim" not in bases
                       and any(b in INDEPENDENT_BASES for b in bases))
        out.append({"model_id": model.public_id, "name": model.name, "version_no": model.version_no,
                    "currency": (model.inputs or {}).get("currency"), "year": (model.inputs or {}).get("year"),
                    "tam": val("tam_bottom_up"), "sam": val("sam"), "som": val("som"),
                    "drivers": drivers, "bases": bases, "independent": independent,
                    "sources_verified": False})
    return out


# ---------------------------------------------------------------------- analyst rejections (M3)
def rejected_figures(db, workspace_id: int, decision_id: int) -> list[dict]:
    """Reported figures an analyst has rejected in the evidence store (latest version verification "rejected").
    A new diligence run does not use them, so an analyst's correction is not undone by re-extraction. Figure
    statements are keyed figure:<metric>:<period>:<document public id> (evidence/project.py)."""
    from db.models import EvStatement
    from evidence.store import EvidenceStore

    store = EvidenceStore(db, workspace_id, decision_id)
    figs = {s.id: s for s in db.query(EvStatement).filter_by(workspace_id=workspace_id, decision_id=decision_id,
                                                              kind="figure")}
    out = []
    for sid, v in store.latest_many(figs).items():
        if v.verification != "rejected":
            continue
        parts = figs[sid].stmt_key.split(":")
        if len(parts) >= 4:
            out.append({"metric": parts[1], "period": parts[2], "document": ":".join(parts[3:]),
                        "statement": figs[sid].public_id})
    return sorted(out, key=lambda r: (r["metric"], r["period"], r["document"]))
