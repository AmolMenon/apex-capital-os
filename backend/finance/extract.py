"""Read spreadsheet cells (xlsx, csv) and find the tables in each sheet.

A *period table* has a header row with at least one period label (FY2025, Q2 FY26, Sep-25, As at
31 Mar 2025, a date cell, or an ambiguous period such as "2025") to the right of a label column.
Its body runs until two blank rows, the next header row or the end of the sheet. The text above
the header (title rows), the header's label cell, the sheet name and note rows just below the body
form the table's *context*, which is scanned for scale, currency, tax, scope, basis and audit hints.

Sheets without a period header are classified (order export, cohort matrix, cap table, other) and
kept with their cells; their facts are produced in later steps (order exports and cohorts in 2.4,
cap tables in 2.6).

Every cell keeps its coordinate (``Sheet!C7``), its cached value, its number format and its formula.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Optional

import openpyxl
from openpyxl.utils import get_column_letter

from core.config import settings
from finance import numbers as N
from finance import periods as PER

MAX_CSV_ROWS = 200_000
MAX_CSV_COLS = 200


class ExtractError(ValueError):
    """The file cannot be read as a spreadsheet (code in args[0])."""


@dataclass
class Cell:
    row: int
    col: int
    value: object
    number_format: Optional[str] = None
    formula: Optional[str] = None
    merge: Optional[tuple[int, int, int, int]] = None   # (min_row, min_col, max_row, max_col) if top-left of a merge

    @property
    def merge_ref(self) -> Optional[str]:
        if not self.merge:
            return None
        r1, c1, r2, c2 = self.merge
        return f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{r2}"

    @property
    def merged_across_columns(self) -> bool:
        return bool(self.merge and self.merge[3] > self.merge[1])

    @property
    def coord(self) -> str:
        return f"{get_column_letter(self.col)}{self.row}"

    @property
    def empty(self) -> bool:
        if self.formula:
            return False
        return self.value is None or (isinstance(self.value, str) and not self.value.strip())

    def text(self) -> str:
        if self.value is None:
            return ""
        if hasattr(self.value, "isoformat"):
            return self.value.isoformat()
        return " ".join(str(self.value).split())


@dataclass
class Sheet:
    name: str
    hidden: bool
    cells: dict[tuple[int, int], Cell]
    merged: list[str] = field(default_factory=list)      # merged ranges, e.g. "B2:E2" (values sit in the top-left)

    def row(self, r: int) -> list[Cell]:
        return sorted((c for (rr, _), c in self.cells.items() if rr == r and not c.empty), key=lambda c: c.col)

    @property
    def rows(self) -> list[int]:
        return sorted({r for (r, _), c in self.cells.items() if not c.empty})


@dataclass
class BodyRow:
    row: int
    label: str
    label_cell: Optional[Cell]
    values: dict[int, Cell]                  # period column -> cell


@dataclass
class Table:
    sheet: str
    index: int                               # position within the sheet
    kind: str                                # period_table | order_export | cohort | cap_table | other
    header_row: Optional[int]
    first_row: int
    last_row: int
    first_col: int
    last_col: int
    period_cols: dict[int, Cell] = field(default_factory=dict)
    rows: list[BodyRow] = field(default_factory=list)
    title: str = ""                          # title rows + header label cell
    notes: str = ""                          # note rows just below the body
    sheet_hidden: bool = False

    @property
    def ref(self) -> str:
        return f"{self.sheet}!{get_column_letter(self.first_col)}{self.first_row}:" \
               f"{get_column_letter(self.last_col)}{self.last_row}"

    @property
    def context(self) -> str:
        return " | ".join(x for x in (self.sheet, self.title, self.notes) if x)


# --------------------------------------------------------------------------- readers
def read_xlsx(data: bytes) -> list[Sheet]:
    try:
        wb_v = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        wb_f = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    except Exception:
        raise ExtractError("MALFORMED") from None
    sheets, total = [], 0
    for name in wb_v.sheetnames:
        ws_v, ws_f = wb_v[name], wb_f[name]
        total += (ws_v.max_row or 0) * (ws_v.max_column or 0)
        if total > settings.DOCINTEL_MAX_XLSX_CELLS:
            raise ExtractError("TOO_COMPLEX")
        cells = {}
        merges = {}
        for mr in getattr(ws_v.merged_cells, "ranges", ()):
            merges[(mr.min_row, mr.min_col)] = (mr.min_row, mr.min_col, mr.max_row, mr.max_col)
        for row_v, row_f in zip(ws_v.iter_rows(), ws_f.iter_rows()):
            for c_v, c_f in zip(row_v, row_f):
                raw = c_f.value
                formula = raw[:500] if isinstance(raw, str) and raw.startswith("=") else None
                if c_v.value is None and formula is None:
                    continue
                cells[(c_v.row, c_v.column)] = Cell(c_v.row, c_v.column, c_v.value, c_v.number_format, formula,
                                                    merges.get((c_v.row, c_v.column)))
        sheets.append(Sheet(name, getattr(ws_v, "sheet_state", "visible") != "visible", cells,
                            sorted(Cell(r1, c1, None, merge=m).merge_ref for (r1, c1), m in merges.items())))
    return sheets


def read_csv(data: bytes, name: str = "csv") -> list[Sheet]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ExtractError("NOT_UTF8") from None
    cells = {}
    for r, row in enumerate(csv.reader(io.StringIO(text)), start=1):
        if r > MAX_CSV_ROWS or len(row) > MAX_CSV_COLS:
            raise ExtractError("TOO_COMPLEX")
        for c, v in enumerate(row, start=1):
            if v.strip():
                cells[(r, c)] = Cell(r, c, v)
    return [Sheet(name, False, cells)]


# --------------------------------------------------------------------------- table finding
def _is_numberish(cell: Cell) -> bool:
    try:
        return N.parse_cell(cell.value, cell.number_format) is not None
    except N.NotANumber:
        return False


HEADER_WORDS = re.compile(r"^(particulars|metric|metrics|item|items|line item|description|year|years|period|"
                          r"channel|kpi|kpis|category|account|head|\(.*\))$", re.I)
_YEARLIKE = re.compile(r"^(19|20)\d{2}$")


def _period_cells(cells: list[Cell]) -> list[Cell]:
    """Period-label cells. A bare year ("2025") is numeric, so it counts only in a row whose label
    cell is a header word ("Particulars", "Metric", ...)."""
    out = [c for c in cells if not _is_numberish(c) and PER.looks_like_period(c.value)]
    if cells and HEADER_WORDS.match(cells[0].text()):
        out += [c for c in cells[1:] if c not in out and _YEARLIKE.match(c.text().split(".")[0])
                and (isinstance(c.value, str) or isinstance(c.value, int))]
    return out


def _header_row(sheet: Sheet, r: int) -> Optional[tuple[int, dict[int, Cell]]]:
    cells = sheet.row(r)
    pcs = _period_cells(cells)
    if not pcs:
        return None
    first = min(c.col for c in pcs)
    if first < 2:
        return None
    others = [c for c in cells if c.col > first and c not in pcs]
    if any(_is_numberish(c) for c in others):
        return None       # a data row with a date-like cell, not a header
    return first, {c.col: c for c in pcs}


_ORDER_WORDS = re.compile(r"\border\s*(id|no|number)\b|\border_id\b|\binvoice\s*(no|id)\b", re.I)
_CUSTOMER_WORDS = re.compile(r"customer|buyer|phone|email", re.I)
_COHORT_WORDS = re.compile(r"\bcohort\b|^m0$|^month\s*0$", re.I)
_CAP_WORDS = re.compile(r"\bshareholders?\b|\bshares?\b|\bcap\s*table\b|\bfully\s+diluted\b|\bccps\b|\besop\b", re.I)


def find_tables(sheet: Sheet) -> list[Table]:
    rows = sheet.rows
    tables: list[Table] = []
    i, consumed_to = 0, 0
    header_rows = {}
    for r in rows:
        h = _header_row(sheet, r)
        if h:
            header_rows[r] = h
    if not header_rows:
        t = _non_period_table(sheet, rows)
        return [t] if t else []
    hdrs = sorted(header_rows)
    for idx, hr in enumerate(hdrs):
        first_pcol, pcols = header_rows[hr]
        next_hdr = hdrs[idx + 1] if idx + 1 < len(hdrs) else None
        title_rows = [r for r in rows if consumed_to < r < hr]
        body, blank_run, last = [], 0, hr
        r = hr + 1
        max_row = max(rows) if rows else hr
        while r <= max_row and (next_hdr is None or r < next_hdr):
            cells = sheet.row(r)
            if not cells:
                blank_run += 1
                if blank_run >= 2:
                    break
                r += 1
                continue
            blank_run = 0
            label_cells = [c for c in cells if c.col < first_pcol and not _is_numberish(c)]
            vals = {c.col: sheet.cells[(r, c.col)] for c in cells if c.col in pcols}
            label_cell = label_cells[-1] if label_cells else None
            if not vals and label_cell is not None and len(cells) == len(label_cells) and _is_note(label_cell.text()):
                break
            body.append(BodyRow(r, label_cell.text() if label_cell else "", label_cell, vals))
            last = r
            r += 1
        notes_rows = []
        rr = last + 1
        while rr <= max_row and (next_hdr is None or rr < next_hdr) and len(notes_rows) < 3:
            cells = sheet.row(rr)
            if cells and all(not _is_numberish(c) for c in cells) and _is_note(" ".join(c.text() for c in cells)):
                notes_rows.append(rr)
            elif cells:
                break
            rr += 1
        header_label = " ".join(c.text() for c in sheet.row(hr) if c.col < first_pcol)
        title = " | ".join(" ".join(c.text() for c in sheet.row(t)) for t in title_rows)
        title = " | ".join(x for x in (title, header_label) if x)
        notes = " | ".join(" ".join(c.text() for c in sheet.row(n)) for n in notes_rows)
        all_cols = [c.col for b in body for c in b.values.values()] + list(pcols) + \
                   [b.label_cell.col for b in body if b.label_cell]
        first_col = min(all_cols + [first_pcol])
        end_row = max([last] + notes_rows)
        start_row = min(title_rows) if title_rows else hr
        tables.append(Table(sheet.name, len(tables), "period_table", hr, start_row, end_row, first_col,
                            max(all_cols + [first_pcol]), pcols, body, title, notes, sheet.hidden))
        consumed_to = end_row
    return tables


def _is_note(text: str) -> bool:
    t = text.strip().lower()
    return t.startswith(("note", "*", "notes", "figures", "amounts", "all amounts", "source", "#", "^")) or \
        "in lakh" in t or "in crore" in t or "₹ in" in t or "rs. in" in t


def _non_period_table(sheet: Sheet, rows: list[int]) -> Optional[Table]:
    if not rows:
        return None
    header = sheet.row(rows[0])
    texts = " | ".join(c.text() for c in header)
    has_numbers = any(_is_numberish(c) for (r, _), c in sheet.cells.items() if r != rows[0])
    if _ORDER_WORDS.search(texts) and _CUSTOMER_WORDS.search(texts):
        kind = "order_export"
    elif _COHORT_WORDS.search(texts) or any(_COHORT_WORDS.search(c.text()) for c in header) or \
            _COHORT_WORDS.search(sheet.name):
        kind = "cohort"
    elif _CAP_WORDS.search(texts) or _CAP_WORDS.search(sheet.name):
        kind = "cap_table"
    elif has_numbers:
        kind = "other"
    else:
        return None
    cols = [c for (_, c) in sheet.cells]
    return Table(sheet.name, 0, kind, None, rows[0], rows[-1], min(cols), max(cols), {}, [],
                 texts[:500], "", sheet.hidden)
