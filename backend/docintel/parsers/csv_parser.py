"""CSV (UTF-8, comma-separated): the rows in blocks of up to 50, like an XLSX sheet.

Anchor: {"type": "csv_range", "range": "A1:F50"}. table_data holds the cell text row by row. Cells that would be
formulas in a spreadsheet (leading =, +, -, @ followed by a non-digit) are kept as text, never evaluated, and
counted in details so a reviewer knows an export carried them.
"""
import csv
import io
import re

from openpyxl.utils import get_column_letter

from core.config import settings
from docintel import errors as E
from docintel.parsers import ParseResult, Segment, clean

PARSER = "python-csv"
BLOCK_ROWS = 50
MAX_COLS = 200
FORMULA_LIKE = re.compile(r"^[=+\-@][^\d\s.,]")


def decode(data: bytes) -> str:
    if b"\x00" in data:
        raise E.DocumentRejected(E.UNSUPPORTED, "binary content")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise E.DocumentRejected(E.UNSUPPORTED, "CSV must be UTF-8 encoded") from None


def parse(data: bytes) -> ParseResult:
    text = decode(data)
    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        segments, block, cells, rows_seen, formula_like, max_col = [], [], 0, 0, 0, 0
        for row_no, row in enumerate(reader, start=1):
            if len(row) > MAX_COLS:
                raise E.DocumentRejected(E.TOO_COMPLEX, "too many columns")
            cells += len(row)
            if cells > settings.DOCINTEL_MAX_XLSX_CELLS:
                raise E.DocumentRejected(E.TOO_COMPLEX, "too many cells")
            values = [clean(v) for v in row]
            formula_like += sum(1 for v in values if FORMULA_LIKE.match(v))
            while values and not values[-1]:
                values.pop()
            if not values:
                continue
            rows_seen += 1
            max_col = max(max_col, len(values))
            block.append((row_no, values))
            if len(block) >= BLOCK_ROWS:
                segments.append(_segment(block, max_col))
                block, max_col = [], 0
        if block:
            segments.append(_segment(block, max_col))
    except csv.Error:
        raise E.DocumentRejected(E.MALFORMED, "unreadable CSV") from None
    return ParseResult("csv", PARSER, 1, segments,
                       {"cells": cells, "rows": rows_seen, "formula_like_cells": formula_like})


def _segment(block, max_col) -> Segment:
    r1, r2 = block[0][0], block[-1][0]
    ref = f"A{r1}:{get_column_letter(max(max_col, 1))}{r2}"
    rows = [[*v, *[""] * (max_col - len(v))] for _, v in block]
    text = "\n".join(f"{r}: " + " | ".join(v) for r, v in block)
    return Segment("table", {"type": "csv_range", "range": ref}, f"CSV {ref}", text,
                   {"rows": rows, "first_row": r1, "row_numbers": [r for r, _ in block], "formulas": {}})
