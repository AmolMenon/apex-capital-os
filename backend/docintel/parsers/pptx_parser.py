"""PPTX (python-pptx): per slide, the title and body text (shape order), each
table, and the speaker notes as separate segments.

Anchor: {"type": "pptx_slide", "slide": <1-based>} plus "shape": <shape name> for
tables and "notes": true for notes. Images and charts carry no extracted text.
"""
import io

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from core.config import settings
from docintel import errors as E
from docintel.parsers import ParseResult, Segment, cell_str, clean, table_text

PARSER = "python-pptx"


def _shapes(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shapes(shape.shapes)
        else:
            yield shape


def parse(data: bytes) -> ParseResult:
    try:
        prs = Presentation(io.BytesIO(data))
    except Exception:
        raise E.DocumentRejected(E.MALFORMED, "unreadable PPTX") from None
    slides = list(prs.slides)
    if len(slides) > settings.DOCINTEL_MAX_UNITS:
        raise E.DocumentRejected(E.TOO_COMPLEX, "too many slides")
    segments, tables, with_notes = [], 0, 0
    for index, slide in enumerate(slides):
        n = index + 1
        title_shape = slide.shapes.title
        title = clean(title_shape.text_frame.text) if title_shape is not None and title_shape.has_text_frame else ""
        body = []
        for shape in _shapes(slide.shapes):
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell_str(c.text) for c in row.cells] for row in shape.table.rows]
                text = table_text(rows)
                if text:
                    tables += 1
                    segments.append(Segment("table", {"type": "pptx_slide", "slide": n, "shape": shape.name[:100]},
                                            f"slide {n}, {shape.name[:60]}", text, {"rows": rows}))
            elif shape.has_text_frame and (title_shape is None or shape.shape_id != title_shape.shape_id):
                text = clean(shape.text_frame.text)
                if text:
                    body.append(text)
        content = "\n".join(x for x in [title, *body] if x)
        if content:
            segments.append(Segment("title" if title and not body else "text", {"type": "pptx_slide", "slide": n},
                                    f"slide {n}", content))
        if slide.has_notes_slide:
            notes = clean(slide.notes_slide.notes_text_frame.text if slide.notes_slide.notes_text_frame else "")
            if notes:
                with_notes += 1
                segments.append(Segment("notes", {"type": "pptx_slide", "slide": n, "notes": True},
                                        f"slide {n} notes", notes))
    return ParseResult("pptx", PARSER, len(slides), segments, {"tables": tables, "slides_with_notes": with_notes})
