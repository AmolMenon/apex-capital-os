"""Generate the Step 2.1 example outputs from the synthetic (fictional) workbooks.

Runs the pure ingestion pipeline (no database, no network) over tests/support/finance_packs.py and
writes docs/phase2/step2_1/: facts.csv, issues.csv, tables.md, UNRESOLVED_MAPPINGS.md, summary.json.

    cd backend && python -m scripts.finance_ingest_examples
"""
from __future__ import annotations

import csv
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from finance import ingest  # noqa: E402
from finance import normalise as NZ  # noqa: E402
from tests.support import finance_packs as FP  # noqa: E402

OUT = pathlib.Path(__file__).resolve().parents[2] / "docs" / "phase2" / "step2_1"
FACT_COLS = ("document", "cell_ref", "row_label", "column_label", "raw_text", "status", "line_item", "dimension_value",
             "channel_type", "unit_kind", "value_stated", "value_normalised", "scale_factor", "scale_source",
             "precision", "precision_source", "currency", "currency_source", "tax_treatment", "sign_convention",
             "period_type", "period_start", "period_end", "fiscal_year", "entity_scope", "accounting_basis",
             "audit_status", "source_tier", "labelled_restated", "forward_looking", "missing", "issue_codes", "flags")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for name, (builder, prov) in FP.PACKS.items():
        fmt = "csv" if name.endswith(".csv") else "xlsx"
        results.append((name, ingest.run(builder(), fmt, NZ.DocContext(name, name, prov))))
    with open(OUT / "facts.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FACT_COLS)
        for name, r in results:
            for f in r.facts:
                d = f.content()
                w.writerow([name if c == "document" else (";".join(d[c]) if isinstance(d[c], list) else d[c])
                            for c in FACT_COLS])
    with open(OUT / "issues.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(("document", "code", "severity", "location", "detail"))
        for name, r in results:
            for i in r.issues:
                w.writerow((name, i.code, i.severity, i.location, json.dumps(i.detail, sort_keys=True, default=str)))
    lines = ["# Step 2.1 tables found (synthetic packs)", "",
             "| Document | Table | Kind | Statement type | Confidence | Scale hints | Currency | Tax | Scope | Basis | Audit |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, r in results:
        for t in r.tables:
            h = t.hints or {}
            lines.append(f"| {name} | `{t.ref}` | {t.kind} | {t.statement_type} | "
                         f"{t.statement_type_basis.get('confidence', '')} | {h.get('scale', '')} | "
                         f"{h.get('currency', '')} | {h.get('tax', '')} | {h.get('scope', '')} | {h.get('basis', '')} | "
                         f"{h.get('audit', '')} |")
    (OUT / "tables.md").write_text("\n".join(lines) + "\n")
    un = ["# Unresolved label mappings (Step 2.1, synthetic packs)", "",
          "Row labels that carry values but match no taxonomy alias (taxonomy "
          f"`{results[0][1].taxonomy_version}`). Nothing was mapped by similarity: each needs an analyst decision "
          "(map to a line item and optional channel, ignore, or leave unmapped) through "
          "`POST /api/v2/decisions/{id}/finance/label-mappings`, which records the reason and applies at the next "
          "ingestion.", "",
          "| Document | Label as written | Normalised label | Value cells | Rows | Why it is unresolved |",
          "|---|---|---|---|---|---|"]
    why = {
        "orders": "ambiguous: placed, dispatched, delivered or kept orders",
        "influencer barter non cash": "non-cash item; not a defined cost line",
        "commission": "generic 'commission' (marketplace commission? sales commission?)",
        "tcs withheld": "statutory withholding (TCS) in a settlement report; mapped in the reconciliation step",
        "tds u s 194 o": "statutory withholding (TDS) in a settlement report; mapped in the reconciliation step",
        "amount settled": "settlement cash line (not a P&L line)",
        "freight to platform warehouses marketplace m2": "inbound freight to a sell-in platform: no taxonomy alias",
        "revenue before scheme reclassification": "qualified revenue (before trade-scheme reclassification): "
                                                  "the qualifier is kept, so it is not mapped to net revenue",
        "intercompany sales": "intercompany elimination item",
        "secondary sales": "distributor secondary sales (sell-through), not company revenue",
        "sales per sq ft": "productivity ratio with no taxonomy item",
    }
    total = 0
    for name, r in results:
        for u in r.unresolved():
            total += 1
            un.append(f"| {name} | {' / '.join(u['labels'])} | `{u['label_norm']}` | {u['value_cells']} | "
                      f"{', '.join(u['locations'])} | {why.get(u['label_norm'], '')} |")
    un += ["", f"Total unresolved labels: {total}."]
    (OUT / "UNRESOLVED_MAPPINGS.md").write_text("\n".join(un) + "\n")
    summary = {}
    for name, r in results:
        by_status, by_code = {}, {}
        for f in r.facts:
            by_status[f.status] = by_status.get(f.status, 0) + 1
        for i in r.issues:
            by_code[i.code] = by_code.get(i.code, 0) + 1
        summary[name] = {"tables": len(r.tables), "facts": len(r.facts), "facts_by_status": by_status,
                         "issues": len(r.issues), "issues_by_code": dict(sorted(by_code.items())),
                         "unresolved_labels": len(r.unresolved()), "result_sha256": r.result_sha256,
                         "policy_status": r.policy_status, "engine_version": r.engine_version,
                         "taxonomy_version": r.taxonomy_version}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: {"facts": v["facts"], "issues": v["issues"], "unresolved": v["unresolved_labels"]}
                      for k, v in summary.items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
