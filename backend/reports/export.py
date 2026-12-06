"""Markdown (the subset Apex generates) -> editable DOCX (python-docx) and PDF (PyMuPDF Story).

Supported: # / ## / ### headings, paragraphs, '-' bullets (two-space nesting), '>' callouts, pipe tables,
**bold** and _italic_ inline. Both exporters render the same Markdown so the PDF and DOCX match the preview.
No new dependencies: python-docx and PyMuPDF are already pinned.
"""
from __future__ import annotations

import html
import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

_INLINE = re.compile(r"(\*\*[^*]+\*\*|_[^_\s][^_]*_)")


def _blocks(md: str):
    """Yield (kind, payload): heading(level, text) | para(text) | bullet(level, text) | quote(text) | table(rows)."""
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip():
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", ln)
        if m:
            yield "heading", (len(m.group(1)), m.group(2).strip())
            i += 1
            continue
        if ln.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            yield "table", rows
            continue
        m = re.match(r"^(\s*)[-*]\s+(.*)", ln)
        if m:
            yield "bullet", (len(m.group(1)) // 2, m.group(2))
            i += 1
            continue
        if ln.startswith(">"):
            yield "quote", ln.lstrip("> ").strip()
            i += 1
            continue
        para = [ln.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\s*[-*]\s|\||>)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        yield "para", " ".join(para)


def _runs(p, text: str):
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            p.add_run(part[2:-2]).bold = True
        elif part.startswith("_") and part.endswith("_") and len(part) > 2:
            p.add_run(part[1:-1]).italic = True
        else:
            p.add_run(part)


def to_docx(md: str, title: str) -> bytes:
    doc = Document()
    doc.core_properties.title = title[:200]
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10)
    for kind, payload in _blocks(md):
        if kind == "heading":
            lvl, text = payload
            doc.add_heading(text, level=min(lvl, 4) if lvl > 1 else 0 if not doc.paragraphs else 1)
        elif kind == "para":
            _runs(doc.add_paragraph(), payload)
        elif kind == "bullet":
            lvl, text = payload
            p = doc.add_paragraph(style="List Bullet 2" if lvl else "List Bullet")
            _runs(p, text)
        elif kind == "quote":
            p = doc.add_paragraph()
            r = p.add_run(re.sub(r"\*\*", "", payload))
            r.bold, r.font.color.rgb = True, RGBColor(0x9C, 0x27, 0x06)
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        elif kind == "table" and payload:
            ncol = max(len(r) for r in payload)
            t = doc.add_table(rows=0, cols=ncol)
            t.style = "Table Grid"
            for ri, row in enumerate(payload):
                cells = t.add_row().cells
                for ci in range(ncol):
                    p = cells[ci].paragraphs[0]
                    _runs(p, row[ci] if ci < len(row) else "")
                    for r in p.runs:
                        r.font.size = Pt(8)
                        if ri == 0:
                            r.bold = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _inline_html(text: str) -> str:
    out = []
    for part in _INLINE.split(text):
        if part.startswith("**") and part.endswith("**"):
            out.append(f"<b>{html.escape(part[2:-2])}</b>")
        elif part.startswith("_") and part.endswith("_") and len(part) > 2:
            out.append(f"<i>{html.escape(part[1:-1])}</i>")
        else:
            out.append(html.escape(part))
    return "".join(out)


def to_html(md: str, title: str) -> str:
    body = []
    in_list = False
    for kind, payload in _blocks(md):
        if kind != "bullet" and in_list:
            body.append("</ul>")
            in_list = False
        if kind == "heading":
            lvl, text = payload
            body.append(f"<h{lvl}>{_inline_html(text)}</h{lvl}>")
        elif kind == "para":
            body.append(f"<p>{_inline_html(payload)}</p>")
        elif kind == "bullet":
            if not in_list:
                body.append("<ul>")
                in_list = True
            lvl, text = payload
            body.append(f"<li style='margin-left:{lvl * 14}px'>{_inline_html(text)}</li>")
        elif kind == "quote":
            body.append(f"<p style='color:#9c2706;font-weight:bold;border:1px solid #9c2706;padding:4px'>"
                        f"{_inline_html(payload)}</p>")
        elif kind == "table" and payload:
            rows = "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{_inline_html(c)}</{'th' if i == 0 else 'td'}>"
                                            for c in r) + "</tr>" for i, r in enumerate(payload))
            body.append(f"<table border='1' cellpadding='2' style='font-size:7pt;border-collapse:collapse'>{rows}</table>")
    if in_list:
        body.append("</ul>")
    css = ("body{font-family:sans-serif;font-size:9pt} h1{font-size:16pt} h2{font-size:12pt;color:#1f3a5f} "
           "h3{font-size:10pt} li{margin-bottom:2px}")
    return f"<html><head><title>{html.escape(title)}</title><style>{css}</style></head><body>{''.join(body)}</body></html>"


def to_pdf(md: str, title: str) -> bytes:
    import pymupdf

    story = pymupdf.Story(html=to_html(md, title), user_css=None)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    page = pymupdf.paper_rect("a4")
    where = page + (40, 40, -40, -40)
    more = 1
    while more:
        dev = writer.begin_page(page)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return buf.getvalue()
