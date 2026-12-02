"""DOCX (python-docx): body in document order; consecutive paragraphs grouped into
sections that start at headings; each table is its own segment.

Anchors: {"type": "docx_paragraphs", "start": i, "end": j} with i/j the 1-based
body-paragraph indexes (and "heading" when the section starts with one), and
{"type": "docx_table", "table": n} (1-based body-table index). Headers, footers,
comments and tracked changes are not extracted in Phase 3A.
"""
import io

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph

from core.config import settings
from docintel import errors as E
from docintel.parsers import ParseResult, Segment, cell_str, clean, table_text

PARSER = "python-docx"
SECTION_MAX_CHARS = 4000


def parse(data: bytes) -> ParseResult:
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception:
        raise E.DocumentRejected(E.MALFORMED, "unreadable DOCX") from None
    segments: list[Segment] = []
    para_no = table_no = blocks = 0
    section: list[tuple[int, str]] = []
    heading = None

    def flush():
        nonlocal section, heading
        if section:
            start, end = section[0][0], section[-1][0]
            anchor = {"type": "docx_paragraphs", "start": start, "end": end}
            if heading:
                anchor["heading"] = heading[:200]
            label = f"¶ {start}" if start == end else f"¶ {start}–{end}"
            segments.append(Segment("text", anchor, label, "\n".join(t for _, t in section)))
        section, heading = [], None

    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para_no += 1
            blocks += 1
            p = Paragraph(child, document)
            text = clean(p.text)
            is_heading = (p.style is not None and p.style.name or "").lower().startswith(("heading", "title"))
            if is_heading:
                flush()
                heading = text or None
            if text:
                if section and sum(len(t) for _, t in section) + len(text) > SECTION_MAX_CHARS:
                    flush()
                section.append((para_no, text))
        elif tag == "tbl":
            flush()
            table_no += 1
            blocks += 1
            rows = [[cell_str(cell.text) for cell in row.cells] for row in Table(child, document).rows]
            body = table_text(rows)
            if body:
                segments.append(Segment("table", {"type": "docx_table", "table": table_no},
                                        f"table {table_no}", body, {"rows": rows}))
        if blocks > settings.DOCINTEL_MAX_UNITS * 50:
            raise E.DocumentRejected(E.TOO_COMPLEX, "too many body blocks")
    flush()
    return ParseResult("docx", PARSER, blocks, segments, {"paragraphs": para_no, "tables": table_no})
