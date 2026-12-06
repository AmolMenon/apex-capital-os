"""PDF (PyMuPDF): one text segment per page, one table segment per detected table.

Anchor: {"type": "pdf_page", "page": <1-based>} (+ "table": n, "bbox": [x0,y0,x1,y1]).
Pages without a text layer are listed in details["pages_without_text"] (no OCR in
Phase 3A: nothing is invented for them).
"""
import fitz

from core.config import settings
from docintel import errors as E
from docintel.parsers import ParseResult, Segment, cell_str, clean, table_text

PARSER = f"pymupdf-{fitz.VersionBind}"


def parse(data: bytes) -> ParseResult:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise E.DocumentRejected(E.MALFORMED, "unreadable PDF") from None
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise E.DocumentRejected(E.ENCRYPTED)
        if doc.page_count > settings.DOCINTEL_MAX_UNITS:
            raise E.DocumentRejected(E.TOO_COMPLEX, "too many pages")
        segments, no_text, table_count = [], [], 0
        for index, page in enumerate(doc):
            n = index + 1
            text = clean(page.get_text("text"))
            tables = []
            try:
                tables = page.find_tables().tables
            except Exception:  # table detection is best effort; text is still captured
                tables = []
            if text:
                segments.append(Segment("text", {"type": "pdf_page", "page": n}, f"p. {n}", text))
            for t_index, table in enumerate(tables, start=1):
                rows = [[cell_str(c) for c in row] for row in (table.extract() or [])]
                body = table_text(rows)
                if body:
                    table_count += 1
                    segments.append(Segment("table", {"type": "pdf_page", "page": n, "table": t_index,
                                                      "bbox": [round(x, 1) for x in table.bbox]},
                                            f"p. {n}, table {t_index}", body, {"rows": rows}))
            if not text and not tables:
                no_text.append(n)
        return ParseResult("pdf", PARSER, doc.page_count, segments,
                           {"pages_without_text": no_text, "tables": table_count})
    finally:
        doc.close()
