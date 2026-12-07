"""XLSX (openpyxl, read-only): each sheet in blocks of up to 50 rows.

Anchor: {"type": "xlsx_range", "sheet": <name>, "range": "A1:F50"}. table_data
holds the displayed (cached) values row by row and the formulas by cell
reference. Formulas without a cached value are reported, never computed here.
"""
import io

import openpyxl
from openpyxl.utils import get_column_letter

from core.config import settings
from docintel import errors as E
from docintel.parsers import ParseResult, Segment, cell_str

PARSER = f"openpyxl-{openpyxl.__version__}"
EXCEL_ERRORS = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#N/A", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!",
                          "#GETTING_DATA", "#FIELD!", "#BLOCKED!", "#CONNECT!", "#BUSY!", "#UNKNOWN!"})
BLOCK_ROWS = 50


def parse(data: bytes) -> ParseResult:
    try:
        values_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        formula_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    except Exception:
        raise E.DocumentRejected(E.MALFORMED, "unreadable XLSX") from None
    try:
        sheets = values_wb.sheetnames
        if len(sheets) > settings.DOCINTEL_MAX_UNITS:
            raise E.DocumentRejected(E.TOO_COMPLEX, "too many sheets")
        segments, cells, hidden, uncached, errors = [], 0, [], 0, {}
        for name in sheets:
            ws_v, ws_f = values_wb[name], formula_wb[name]
            if getattr(ws_v, "sheet_state", "visible") != "visible":
                hidden.append(name[:100])
            block, formulas, first_row, last_row, max_col = [], {}, None, None, 0
            for (row_v, row_f) in zip(ws_v.iter_rows(), ws_f.iter_rows()):
                values = []
                for c_v, c_f in zip(row_v, row_f):
                    cells += 1
                    if cells > settings.DOCINTEL_MAX_XLSX_CELLS:
                        raise E.DocumentRejected(E.TOO_COMPLEX, "too many cells")
                    raw = getattr(c_f, "value", None)
                    if isinstance(raw, str) and raw.startswith("="):
                        formulas[c_f.coordinate] = raw[:500]
                        if getattr(c_v, "value", None) is None:
                            uncached += 1
                    val = getattr(c_v, "value", None)
                    if isinstance(val, str) and val.strip().upper() in EXCEL_ERRORS:
                        errors[val.strip().upper()] = errors.get(val.strip().upper(), 0) + 1
                    values.append(cell_str(val))
                row_no = getattr(row_v[0], "row", None) if row_v else None
                if row_no is None or not any(values):
                    continue
                while values and not values[-1]:
                    values.pop()
                max_col = max(max_col, len(values))
                first_row = first_row or row_no
                last_row = row_no
                block.append((row_no, values))
                if len(block) >= BLOCK_ROWS:
                    segments.append(_segment(name, block, formulas, max_col))
                    block, formulas, max_col = [], {}, 0
            if block:
                segments.append(_segment(name, block, formulas, max_col))
        return ParseResult("xlsx", PARSER, len(sheets), segments,
                           {"cells": cells, "hidden_sheets": hidden, "formulas_without_cached_value": uncached,
                            "formula_errors": errors})
    finally:
        values_wb.close()
        formula_wb.close()


def _segment(sheet: str, block, formulas, max_col) -> Segment:
    r1, r2 = block[0][0], block[-1][0]
    ref = f"A{r1}:{get_column_letter(max(max_col, 1))}{r2}"
    rows = [[*v, *[""] * (max_col - len(v))] for _, v in block]
    text = f"{sheet}\n" + "\n".join(f"{r}: " + " | ".join(v) for r, v in block)
    in_range = {k: f for k, f in formulas.items()}
    return Segment("table", {"type": "xlsx_range", "sheet": sheet, "range": ref}, f"{sheet}!{ref}", text,
                   {"rows": rows, "first_row": r1, "row_numbers": [r for r, _ in block], "formulas": in_range})
