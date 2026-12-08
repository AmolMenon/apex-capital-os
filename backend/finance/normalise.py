"""Tables → normalised reported facts and ingestion issues (pure; no database).

For every value cell of a period table this produces one *fact* holding:
  - what the source stated: raw text, cell reference, number format, formula, row label, column label;
  - the mapping: line item and dimension (channel), or ``unmapped`` with the label kept;
  - the normalisation: exact value after scale and sign convention, unit kind, currency, scale
    factor and where it came from, precision, tax treatment, period (type, start, end), entity scope,
    accounting basis, audit status, source tier, restated / forward-looking labels;
  - status: normalised | incomplete (a required attribute is missing or conflicting) | unmapped;
  - the issue codes raised for it.

Nothing is guessed. Missing or conflicting scale, currency, tax treatment, scope or period leaves
the fact ``incomplete`` (value_normalised is None when the scale or period cannot be resolved) and
raises an issue. Facts are not compared with each other here except for two YTD heuristics within
one table row, which raise review issues and change nothing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from finance import ENGINE_VERSION
from finance import hints as H
from finance import numbers as N
from finance import periods as PER
from finance import taxonomy as T
from finance.extract import Table
from finance.policy import NormalisationPolicy

SEVERITY = {
    "SCALE_CONFLICT": "material", "CURRENCY_CONFLICT": "material", "CURRENCY_UNKNOWN": "material",
    "SCALE_NOT_STATED": "minor", "TAX_TREATMENT_UNKNOWN": "minor", "TAX_CONFLICT": "material",
    "SCOPE_CONFLICT": "material", "SCOPE_NOT_STATED": "info", "BASIS_CONFLICT": "material",
    "BASIS_NOT_STATED": "info", "AUDIT_STATUS_NOT_STATED": "info", "AUDIT_STATUS_CONFLICT": "material",
    "AMBIGUOUS_PERIOD": "material", "PERIOD_LABEL_MISMATCH": "material", "FY_RANGE_WITH_DECEMBER_YEAR_END": "material",
    "INVALID_DATE": "material", "DATE_HEADER_AMBIGUOUS": "material", "PERIOD_TYPE_MISMATCH": "material",
    "FORWARD_LOOKING_PERIOD": "info", "DUPLICATE_PERIOD_COLUMN": "minor",
    "UNMAPPED_LABEL": "minor", "NOT_A_NUMBER": "minor", "DASH_VALUE": "info", "FORMULA_NOT_CACHED": "material",
    "NEGATIVE_IMPOSSIBLE": "material", "UNIT_MISMATCH": "material", "DISPLAY_SCALED_FORMAT": "material",
    "POSSIBLE_YTD_COLUMN": "material", "POSSIBLE_YTD_SERIES": "material", "HIDDEN_SHEET": "info",
    "TABLE_NOT_PERIODIC": "info", "PLACEHOLDER_POLICY": "info",
    "FORMULA_ERROR": "material", "MERGED_PERIOD_HEADER": "material", "MERGED_VALUE": "material",
    "NET_REVENUE_INCLUDES_GST": "material",
}
# Excel error values as cached by the workbook (openpyxl returns them as text)
EXCEL_ERRORS = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#N/A", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!",
                          "#GETTING_DATA", "#FIELD!", "#BLOCKED!", "#CONNECT!", "#BUSY!", "#UNKNOWN!"})
TABLE_LEVEL = ("SCALE_NOT_STATED", "CURRENCY_UNKNOWN", "TAX_TREATMENT_UNKNOWN")
SOURCE_TIER = {"record": "record", "third_party": "third_party", "company_narrative": "narrative",
               "presentation": "presentation", "public_consumer": "third_party"}
NEGATIVE_IMPOSSIBLE_ROLES = ("revenue", "asset", "count", "liability")
SIGNED_COST_ROLES = ("cost", "revenue_deduction")


@dataclass
class DocContext:
    document_key: str            # logical document identity (doc_documents.public_id, or filename in pure runs)
    filename: str
    provenance: Optional[str]    # record | third_party | company_narrative | presentation | None


@dataclass
class Issue:
    code: str
    severity: str
    sheet: Optional[str]
    location: Optional[str]          # Sheet!C7 or a table range
    detail: dict = field(default_factory=dict)
    fact_key: Optional[str] = None

    @property
    def key(self) -> str:
        return _sha({"c": self.code, "l": self.location, "d": self.detail, "f": self.fact_key})


@dataclass
class TableOut:
    sheet: str
    index: int
    ref: str
    kind: str
    statement_type: str
    statement_type_basis: dict
    header: list[dict]
    hints: dict
    cells: list[list]
    content_sha256: str


@dataclass
class Fact:
    fact_key: str
    sheet: str
    table_index: int
    cell_ref: str
    row_label: str
    label_norm: str
    section: Optional[str]
    column_label: str
    raw_text: str
    number_format: Optional[str]
    formula: Optional[str]
    source_numeric_type: Optional[str]
    mapping_method: str
    line_item: Optional[str]
    unit_kind: Optional[str]
    nature: Optional[str]
    dimension_kind: Optional[str]
    dimension_value: Optional[str]
    channel_type: Optional[str]
    is_total: bool
    value_stated: Optional[str]          # exact decimal as stated (sign as stated, before scale)
    value_normalised: Optional[str]      # exact decimal after scale and sign convention
    scale_factor: Optional[int]
    scale_source: Optional[str]          # cell | row | table | units_stated | not_stated | n/a
    precision: Optional[str]
    precision_source: Optional[str]      # number_format | text | table_max_places
    currency: Optional[str]
    currency_source: Optional[str]       # cell | row | table | policy | n/a
    tax_treatment: str                   # excl_gst | incl_gst | unknown | n/a
    sign_convention: str                 # as_reported | expense_shown_positive | expense_shown_negative
    negative_style: Optional[str]
    period_type: Optional[str]
    period_start: Optional[str]
    period_end: Optional[str]
    fiscal_year: Optional[int]
    entity_scope: str                    # standalone | consolidated | unspecified
    accounting_basis: str
    audit_status: str
    source_tier: str
    labelled_restated: bool
    forward_looking: bool
    status: str                          # normalised | incomplete | unmapped
    missing: list[str]
    issue_codes: list[str]
    flags: list[str]

    def content(self) -> dict:
        d = asdict(self)
        return d

    @property
    def content_sha256(self) -> str:
        return _sha(self.content())


@dataclass
class Result:
    document_key: str
    filename: str
    policy: dict
    policy_sha256: str
    policy_status: str
    taxonomy_version: str
    engine_version: str
    tables: list[TableOut]
    facts: list[Fact]
    issues: list[Issue]
    ignored: list[dict]

    @property
    def result_sha256(self) -> str:
        return _sha({"t": [t.content_sha256 for t in self.tables], "f": [f.content_sha256 for f in self.facts],
                     "i": sorted(i.key for i in self.issues), "p": self.policy_sha256,
                     "e": self.engine_version, "x": self.taxonomy_version})

    def unresolved(self) -> list[dict]:
        """Unmapped labels that carry values, grouped, with every location (the analyst's work list)."""
        out: dict[str, dict] = {}
        for f in self.facts:
            if f.status != "unmapped":
                continue
            e = out.setdefault(f.label_norm, {"label_norm": f.label_norm, "labels": [], "locations": [],
                                              "value_cells": 0, "sections": []})
            if f.row_label not in e["labels"]:
                e["labels"].append(f.row_label)
            row_loc = f"{f.sheet}!row {_row_of(f.cell_ref)}"
            if row_loc not in e["locations"]:
                e["locations"].append(row_loc)
            if f.section and f.section not in e["sections"]:
                e["sections"].append(f.section)
            e["value_cells"] += 1
        return sorted(out.values(), key=lambda e: (-e["value_cells"], e["label_norm"]))


def _row_of(ref: str) -> int:
    tail = ref.split("!")[-1]
    return int("".join(ch for ch in tail if ch.isdigit()))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _one(values: set, conflict_code: str, issues: list, where: str, sheet: str, detail_key: str):
    if len(values) > 1:
        issues.append(Issue(conflict_code, SEVERITY[conflict_code], sheet, where,
                            {detail_key: sorted(str(v) for v in values)}))
        return None, True
    return (next(iter(values)) if values else None), False


# --------------------------------------------------------------------------- tables
def _cell_value_str(c) -> str:
    if c is None or c.value is None:
        return ""
    if hasattr(c.value, "isoformat"):
        return c.value.isoformat()
    if isinstance(c.value, float):
        return repr(c.value)
    return str(c.value)


def table_out(t: Table, sheet_cells: dict, statement_type: str, basis: dict, header: list[dict],
              hints: dict) -> TableOut:
    cells = []
    for (r, c), cell in sorted(sheet_cells.items()):
        if t.first_row <= r <= t.last_row and t.first_col <= c <= t.last_col:
            cells.append([cell.coord, _cell_value_str(cell), cell.number_format, cell.formula])
    content = {"ref": t.ref, "kind": t.kind, "cells": cells}
    return TableOut(t.sheet, t.index, t.ref, t.kind, statement_type, basis, header, hints, cells, _sha(content))


def _statement_type(roles: list[str], period_types: set[str]) -> tuple[str, dict]:
    counts: dict[str, int] = {}
    for r in roles:
        st = {"revenue": "income_statement", "revenue_deduction": "income_statement", "cost": "income_statement",
              "profit": "income_statement", "asset": "balance_sheet", "liability": "balance_sheet",
              "equity": "balance_sheet", "cash": "balance_sheet", "cash_flow": "cash_flow",
              "count": "operating_kpi", "ratio": "operating_kpi"}[r]
        counts[st] = counts.get(st, 0) + 1
    if not counts:
        return ("balance_sheet" if period_types == {"POINT"} else "unknown"), {"mapped_rows": 0}
    best = max(sorted(counts), key=lambda k: counts[k])
    share = Decimal(counts[best]) / Decimal(sum(counts.values()))
    conf = "high" if share >= Decimal("0.8") else "medium" if share >= Decimal("0.5") else "low"
    if len([k for k in counts if k != "operating_kpi"]) > 1 or (best == "operating_kpi" and len(counts) > 1):
        best = "mixed" if conf != "high" else best
    return best, {"mapped_rows_by_type": counts, "confidence": conf}


# --------------------------------------------------------------------------- main
def normalise(sheets, tables_by_sheet: dict[str, list[Table]], ctx: DocContext, policy: NormalisationPolicy,
              policy_status: str, analyst: Optional[dict[str, T.Mapping]] = None) -> Result:
    analyst = analyst or {}
    cal = policy.calendar
    tables_out, facts, issues, ignored = [], [], [], []
    tier = SOURCE_TIER.get(ctx.provenance or "", "unknown")
    narrative = ctx.provenance in ("presentation", "company_narrative")
    sheet_map = {s.name: s for s in sheets}
    for sheet in sheets:
        if sheet.hidden:
            issues.append(Issue("HIDDEN_SHEET", SEVERITY["HIDDEN_SHEET"], sheet.name, sheet.name, {}))
        label_seen: dict[tuple, int] = {}
        for t in tables_by_sheet.get(sheet.name, []):
            if t.kind != "period_table":
                tables_out.append(table_out(t, sheet.cells, t.kind, {"facts": "deferred to a later step"}, [], {}))
                issues.append(Issue("TABLE_NOT_PERIODIC", SEVERITY["TABLE_NOT_PERIODIC"], t.sheet, t.ref,
                                    {"kind": t.kind}))
                continue
            ctx_text = t.context
            # ---- table-level hints
            hint = {"scale": sorted(H.scales(ctx_text)), "units_stated": H.states_units(ctx_text),
                    "currency": sorted(H.currencies(ctx_text)), "tax": sorted(H.tax(ctx_text)),
                    "scope": sorted(H.scope(ctx_text)), "basis": sorted(H.basis(ctx_text)),
                    "audit": sorted(H.audit(ctx_text)), "restated": H.restated(t.title)}
            t_scale, scale_conflict = _one(set(hint["scale"]), "SCALE_CONFLICT", issues, t.ref, t.sheet, "scales")
            if t_scale is None and not scale_conflict and hint["units_stated"]:
                t_scale_src = "units_stated"
            else:
                t_scale_src = "table" if t_scale else None
            t_ccy, ccy_conflict = _one(set(hint["currency"]), "CURRENCY_CONFLICT", issues, t.ref, t.sheet, "currencies")
            t_tax, tax_conflict = _one(set(hint["tax"]), "TAX_CONFLICT", issues, t.ref, t.sheet, "tax")
            t_scope, scope_conflict = _one(set(hint["scope"]), "SCOPE_CONFLICT", issues, t.ref, t.sheet, "scope")
            t_basis, basis_conflict = _one(set(hint["basis"]), "BASIS_CONFLICT", issues, t.ref, t.sheet, "basis")
            t_audit, audit_conflict = _one(set(hint["audit"]), "AUDIT_STATUS_CONFLICT", issues, t.ref, t.sheet,
                                           "audit")
            if not t_scope and not scope_conflict:
                issues.append(Issue("SCOPE_NOT_STATED", SEVERITY["SCOPE_NOT_STATED"], t.sheet, t.ref, {}))
            if not t_basis and not basis_conflict and not narrative:
                issues.append(Issue("BASIS_NOT_STATED", SEVERITY["BASIS_NOT_STATED"], t.sheet, t.ref, {}))
            if not t_audit and not audit_conflict and not narrative:
                issues.append(Issue("AUDIT_STATUS_NOT_STATED", SEVERITY["AUDIT_STATUS_NOT_STATED"], t.sheet, t.ref, {}))
            # ---- header
            header, col_period = [], {}
            seen_periods: dict[tuple, int] = {}
            for col, hc in sorted(t.period_cols.items()):
                pp = PER.parse(hc.value, cal)
                entry = {"cell": f"{t.sheet}!{hc.coord}", "label": hc.text(), "flags": pp.flags,
                         "period": pp.period.as_dict() if pp.period else None, "issue": pp.issue,
                         "date_cell": pp.date_cell}
                header.append(entry)
                if pp.issue:
                    issues.append(Issue(pp.issue, SEVERITY[pp.issue], t.sheet, f"{t.sheet}!{hc.coord}",
                                        {"label": hc.text(), **({"flags": pp.flags} if pp.flags else {})}))
                if pp.period:
                    k = (pp.period.type, pp.period.start, pp.period.end)
                    seen_periods[k] = seen_periods.get(k, 0) + 1
                    if seen_periods[k] == 2:
                        issues.append(Issue("DUPLICATE_PERIOD_COLUMN", SEVERITY["DUPLICATE_PERIOD_COLUMN"], t.sheet,
                                            f"{t.sheet}!{hc.coord}", {"label": hc.text()}))
                col_period[col] = (pp, seen_periods.get(k, 1) if pp.period else 1)
            # ---- precision of General-format numeric cells: the most decimal places shown in this table
            table_places = 0
            for br in t.rows:
                for c in br.values.values():
                    if c.number_format in (None, "General") and not isinstance(c.value, str):
                        try:
                            pv = N.parse_cell(c.value, c.number_format)
                        except N.NotANumber:
                            continue
                        if pv is not None:
                            table_places = max(table_places, pv.places)
            # ---- body
            section: Optional[str] = None
            roles, table_facts = [], []
            for br in t.rows:
                label = br.label
                if not br.values:
                    s_item = T.section_item(label) if label else None
                    section = s_item if s_item else (None if label else section)
                    continue
                lnorm = T.normalise_label(label)
                if not lnorm:
                    continue
                occ_key = (section, lnorm)
                label_seen[occ_key] = label_seen.get(occ_key, 0) + 1
                occurrence = label_seen[occ_key]
                if lnorm in analyst:
                    mp = analyst[lnorm]
                else:
                    mp = T.map_label(label, section)
                if mp.method == "ignored":
                    ignored.append({"label": label, "row": f"{t.sheet}!row {br.row}", "cells": len(br.values)})
                    continue
                li = T.BY_ID.get(mp.line_item) if mp.line_item else None
                if li:
                    roles.append(li.role)
                row_q = T.label_qualifiers(label)
                r_scales = H.scales(row_q)
                r_ccy = H.currencies(row_q)
                r_tax = H.tax(row_q)
                if li is None:
                    issues.append(Issue("UNMAPPED_LABEL", SEVERITY["UNMAPPED_LABEL"], t.sheet,
                                        f"{t.sheet}!{br.label_cell.coord if br.label_cell else 'A' + str(br.row)}",
                                        {"label": label, "label_norm": lnorm, "section": section}))
                for col, cell in sorted(br.values.items()):
                    pp, col_occ = col_period[col]
                    fact = _fact(t, sheet_map[t.sheet], br, cell, label, lnorm, section, occurrence, col_occ, pp, mp,
                                 li, ctx, cal, policy, policy_status, tier, narrative,
                                 (t_scale, t_scale_src, scale_conflict), (t_ccy, ccy_conflict),
                                 (t_tax, tax_conflict), (t_scope, scope_conflict), t_basis, t_audit,
                                 r_scales, r_ccy, r_tax, issues, hint["restated"], table_places)
                    if fact is not None:
                        facts.append(fact)
                        table_facts.append(fact)
            st, basis = _statement_type(roles, {p.period.type for p, _ in col_period.values() if p.period})
            tables_out.append(table_out(t, sheet.cells, st, basis, header, hint))
            for code in TABLE_LEVEL:
                cells = [f.cell_ref for f in table_facts if code in f.issue_codes]
                if cells:
                    issues.append(Issue(code, SEVERITY[code], t.sheet, t.ref,
                                        {"cells": len(cells), "examples": cells[:5]}))
            _ytd_checks(table_facts, issues)
    return Result(ctx.document_key, ctx.filename, policy.body(), policy.sha256(), policy_status,
                  T.TAXONOMY_VERSION, ENGINE_VERSION, tables_out, facts, issues, ignored)


def _fact(t, sheet, br, cell, label, lnorm, section, occurrence, col_occ, pp, mp, li, ctx, cal, policy,
          policy_status, tier, narrative, t_scale, t_ccy, t_tax, t_scope, t_basis, t_audit, r_scales, r_ccy,
          r_tax, issues, table_restated, table_places=0) -> Optional[Fact]:
    ref = f"{t.sheet}!{cell.coord}"
    column_label = (t.period_cols[cell.col].text() if cell.col in t.period_cols else "")
    key = hashlib.sha256("|".join([ctx.document_key, t.sheet, section or "", lnorm, str(occurrence),
                                   " ".join(column_label.lower().split()), str(col_occ)]).encode()).hexdigest()
    codes, missing, flags = [], [], []

    def issue(code, **detail):
        issues.append(Issue(code, SEVERITY[code], t.sheet, ref, detail, key))
        codes.append(code)

    if cell.formula and cell.value is None:
        issue("FORMULA_NOT_CACHED", formula=cell.formula)
        return None
    if isinstance(cell.value, str) and cell.value.strip().upper() in EXCEL_ERRORS:
        issue("FORMULA_ERROR", error=cell.value.strip().upper(), formula=cell.formula)
        return None
    hc = t.period_cols.get(cell.col)
    if hc is not None and hc.merged_across_columns:
        # a period label merged over several columns: the columns beneath may be sub-periods; not attributable
        issue("MERGED_PERIOD_HEADER", header=hc.text()[:60], merged_range=hc.merge_ref)
        return None
    if cell.merged_across_columns:
        issue("MERGED_VALUE", merged_range=cell.merge_ref)
        return None
    try:
        parsed = N.parse_cell(cell.value, cell.number_format)
    except N.NotANumber as e:
        if e.args[0] == "DASH":
            issue("DASH_VALUE", text=cell.text())
        elif e.args[0] != "DATE":
            issue("NOT_A_NUMBER", text=cell.text()[:100])
        return None
    if parsed is None:
        return None
    if N.format_scales_display(cell.number_format):
        issue("DISPLAY_SCALED_FORMAT", number_format=cell.number_format)
    unit_kind = li.unit_kind if li else None
    # ---- period
    period = pp.period
    if period and pp.date_cell and li is not None:
        d = period.start
        if li.nature == "flow":
            month_end = PER._month_end(d.year, d.month)
            if d.day == 1 or d == month_end:
                period = PER.Period("FM", date(d.year, d.month, 1), month_end, column_label, cal.fy_of(d))
            else:
                issue("DATE_HEADER_AMBIGUOUS", label=column_label)
                period = None
    if period and li is not None:
        if li.id == "opening_cash" and period.type != "POINT":
            # an opening balance is the balance at the end of the previous day, not at period end
            prev = date.fromordinal(period.start.toordinal() - 1)
            period = PER.Period("POINT", prev, prev, period.label, period.fiscal_year)
            flags.append("OPENING_BALANCE_AT_PRIOR_DAY")
        elif li.nature == "stock" and period.type != "POINT":
            period = PER.Period("POINT", period.end, period.end, period.label, period.fiscal_year)
            flags.append("STOCK_AT_PERIOD_END")
        elif li.nature == "flow" and period.type == "POINT" and not pp.date_cell:
            issue("PERIOD_TYPE_MISMATCH", label=column_label)
            period = None
    if pp.issue and pp.issue != "FORWARD_LOOKING_PERIOD":
        codes.append(pp.issue)
        period = None if pp.issue != "PERIOD_LABEL_MISMATCH" else period
    if period is None:
        missing.append("period")
    forward = any(pp.flags.get(w) for w in PER.FORWARD_LOOKING)
    restated = bool(pp.flags.get("restated")) or bool(table_restated)
    # ---- unit kind checks
    if parsed.percent and unit_kind in ("currency", "count"):
        issue("UNIT_MISMATCH", unit_kind=unit_kind, stated="percent")
        missing.append("unit")
    # ---- scale
    scale, scale_src = None, None
    if unit_kind == "ratio" or parsed.percent:
        scale, scale_src = 1, "n/a"
    else:
        row_scale = r_scales if len(r_scales) == 1 else set()
        if len(r_scales) > 1:
            issue("SCALE_CONFLICT", scales=sorted(r_scales))
        elif parsed.inline_scale:
            scale, scale_src = parsed.inline_scale, "cell"
        elif row_scale:
            scale, scale_src = next(iter(row_scale)), "row"
        elif unit_kind == "count" and not policy.count_scale_from_table:
            scale, scale_src = 1, "n/a"
        elif t_scale[2]:
            pass                                    # table conflict already reported
        elif t_scale[0]:
            scale, scale_src = t_scale[0], "table"
        elif t_scale[1] == "units_stated":
            scale, scale_src = 1, "units_stated"
        elif unit_kind == "currency" or li is None:
            scale, scale_src = 1, "not_stated"
            codes.append("SCALE_NOT_STATED")
        else:
            scale, scale_src = 1, "n/a"
        if scale is None:
            missing.append("scale")
            codes.append("SCALE_CONFLICT")
    # ---- currency
    ccy, ccy_src = None, None
    if unit_kind == "currency" or (li is None and not parsed.percent):
        cand = ({parsed.currency} if parsed.currency else set()) or r_ccy
        if len(cand) > 1:
            issue("CURRENCY_CONFLICT", currencies=sorted(cand))
        elif cand:
            ccy, ccy_src = next(iter(cand)), "cell" if parsed.currency else "row"
        elif t_ccy[1]:
            codes.append("CURRENCY_CONFLICT")
        elif t_ccy[0]:
            ccy, ccy_src = t_ccy[0], "table"
        elif policy.default_currency:
            ccy, ccy_src = policy.default_currency, "policy"
            flags.append("CURRENCY_FROM_POLICY")
        if ccy is None and li is not None:
            missing.append("currency")
            if "CURRENCY_CONFLICT" not in codes:
                codes.append("CURRENCY_UNKNOWN")          # reported once per table
    else:
        ccy_src = "n/a"
    # ---- tax treatment (revenue-type lines)
    if li is not None and li.tax_relevant:
        if len(r_tax) > 1:
            issue("TAX_CONFLICT", tax=sorted(r_tax))
            tax = "unknown"
        elif r_tax:
            tax = next(iter(r_tax))
        elif t_tax[1]:
            tax = "unknown"
            codes.append("TAX_CONFLICT")
        elif t_tax[0]:
            tax = t_tax[0]
        elif policy.attested_tax(ctx.document_key):
            tax = policy.attested_tax(ctx.document_key)   # analyst attestation (versioned policy, with a reason)
            flags.append("TAX_ATTESTED")
        else:
            tax = "unknown"
            codes.append("TAX_TREATMENT_UNKNOWN")         # reported once per table
        if tax == "unknown":
            missing.append("tax_treatment")
        elif tax == "incl_gst" and li.id == "net_revenue":
            # Net revenue excludes indirect taxes by definition. A "net revenue" stated including GST cannot be
            # used as net revenue, and the GST cannot be removed without the applicable rates (they differ by
            # product), so the fact is held back rather than converted with a guessed rate.
            missing.append("net_of_gst")
            issue("NET_REVENUE_INCLUDES_GST")
    else:
        tax = "n/a"
    # ---- sign
    value = parsed.value
    sign = "as_reported"
    if li is not None and li.role in SIGNED_COST_ROLES:
        if value < 0:
            value, sign = -value, "expense_shown_negative"
        else:
            sign = "expense_shown_positive"
    elif li is not None and li.role in NEGATIVE_IMPOSSIBLE_ROLES and value < 0:
        issue("NEGATIVE_IMPOSSIBLE", role=li.role)
    # ---- scope, basis, audit status, tier
    scope = t_scope[0] if t_scope[0] else ("unspecified" if not t_scope[1] else "conflict")
    if scope == "conflict":
        codes.append("SCOPE_CONFLICT")
        missing.append("entity_scope")
    basis = t_basis or "unknown"
    if narrative:
        audit = "unverified_claim"
    else:
        col_audit = next((k for k in ("unaudited", "audited", "provisional", "reviewed") if pp.flags.get(k)), None)
        a = col_audit or t_audit
        audit = {"audited": "audited", "unaudited": "management_final", "provisional": "management_provisional",
                 "reviewed": "reviewed"}.get(a or "", "unknown")
    if policy_status == "placeholder":
        flags.append("PLACEHOLDER_POLICY")
    if li is None:
        status = "unmapped"
    elif missing:
        status = "incomplete"
    else:
        status = "normalised"
    value_norm = None
    if scale is not None and (period is not None or li is None):
        value_norm = value * scale
    if parsed.source_type == "text":
        places, prec_src = parsed.places, "text"
    elif cell.number_format in (None, "General"):
        places, prec_src = max(parsed.places, table_places), "table_max_places"
    else:
        places, prec_src = parsed.places, "number_format"
    precision = Decimal(1).scaleb(-places) * scale if scale is not None else None
    return Fact(
        fact_key=key, sheet=t.sheet, table_index=t.index, cell_ref=ref, row_label=label, label_norm=lnorm,
        section=section, column_label=column_label, raw_text=_cell_value_str(cell), number_format=cell.number_format,
        formula=cell.formula, source_numeric_type=parsed.source_type, mapping_method=mp.method,
        line_item=li.id if li else None, unit_kind=unit_kind, nature=li.nature if li else None,
        dimension_kind=mp.dimension_kind, dimension_value=mp.dimension_value, channel_type=mp.channel_type,
        is_total=mp.is_total, value_stated=_dec(parsed.value), value_normalised=_dec(value_norm),
        scale_factor=scale, scale_source=scale_src, precision=_dec(precision), precision_source=prec_src,
        currency=ccy, currency_source=ccy_src,
        tax_treatment=tax, sign_convention=sign, negative_style=parsed.negative_style,
        period_type=period.type if period else None, period_start=period.start.isoformat() if period else None,
        period_end=period.end.isoformat() if period else None, fiscal_year=period.fiscal_year if period else None,
        entity_scope=scope, accounting_basis=basis, audit_status=audit, source_tier=tier,
        labelled_restated=restated, forward_looking=forward, status=status, missing=missing,
        issue_codes=sorted(set(codes)), flags=sorted(set(flags)))


def _dec(v: Optional[Decimal]) -> Optional[str]:
    if v is None:
        return None
    s = format(v, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _ytd_checks(facts: list[Fact], issues: list[Issue]) -> None:
    """Review flags for cumulative figures labelled as discrete months/quarters (no values changed).

    POSSIBLE_YTD_COLUMN: a sub-annual column (3rd or later of a contiguous run) whose value exceeds the
    sum of all earlier periods in the run, for a positive flow line.
    POSSIBLE_YTD_SERIES: a run of >= 3 strictly increasing values whose last is at least 0.75 × n × the first.
    """
    rows: dict[tuple, list[Fact]] = {}
    for f in facts:
        if f.nature == "flow" and f.period_type in ("FM", "FQ") and f.value_normalised is not None \
                and f.unit_kind in ("currency", "count"):
            rows.setdefault((f.sheet, f.table_index, f.label_norm, f.section, f.dimension_value, f.period_type),
                            []).append(f)
    for key, fs in rows.items():
        fs.sort(key=lambda f: f.period_start)
        run = [fs[0]]
        runs = []
        for f in fs[1:]:
            prev_end = date.fromisoformat(run[-1].period_end)
            start = date.fromisoformat(f.period_start)
            if (start - prev_end).days == 1:
                run.append(f)
            else:
                runs.append(run)
                run = [f]
        runs.append(run)
        for run in runs:
            vals = [Decimal(f.value_normalised) for f in run]
            if len(vals) < 3 or any(v <= 0 for v in vals):
                continue
            series = all(b > a for a, b in zip(vals, vals[1:])) and vals[-1] >= Decimal("0.75") * len(vals) * vals[0]
            if series:
                for f in run:
                    f.issue_codes = sorted(set(f.issue_codes) | {"POSSIBLE_YTD_SERIES"})
                issues.append(Issue("POSSIBLE_YTD_SERIES", SEVERITY["POSSIBLE_YTD_SERIES"], run[0].sheet,
                                    run[0].cell_ref, {"cells": [f.cell_ref for f in run], "row": run[0].row_label}))
                continue
            for k in range(2, len(vals)):
                if vals[k] > sum(vals[:k]):
                    run[k].issue_codes = sorted(set(run[k].issue_codes) | {"POSSIBLE_YTD_COLUMN"})
                    issues.append(Issue("POSSIBLE_YTD_COLUMN", SEVERITY["POSSIBLE_YTD_COLUMN"], run[k].sheet,
                                        run[k].cell_ref, {"row": run[k].row_label, "column": run[k].column_label},
                                        run[k].fact_key))
