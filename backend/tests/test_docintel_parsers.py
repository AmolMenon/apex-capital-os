"""Parsers, detection and file-safety checks (unit tier; synthetic documents)."""
import pytest

from core.config import settings
from docintel import errors as E
from docintel.detect import detect
from docintel.embeddings import LocalHashEmbedder
from docintel.parsers import parse
from docintel.service import safe_filename
from tests.support import doc_fixtures as F

pytestmark = pytest.mark.unit


def _parse(data, name):
    return parse(detect(data, name), data)


# --------------------------------------------------------------------------- formats and anchors
def test_pdf_pages_and_tables_keep_page_anchors():
    r = _parse(F.pdf(table=True), "deck.pdf")
    assert r.format == "pdf" and r.unit_count == 2
    text_segs = [s for s in r.segments if s.kind == "text"]
    assert [s.anchor for s in text_segs] == [{"type": "pdf_page", "page": 1}, {"type": "pdf_page", "page": 2}]
    assert "4.2 million dollars" in text_segs[0].text and text_segs[1].anchor_label == "p. 2"
    table = next(s for s in r.segments if s.kind == "table")
    assert table.anchor["page"] == 1 and table.anchor["table"] == 1 and len(table.anchor["bbox"]) == 4
    assert ["ARR", "2.1", "4.2"] in table.table_data["rows"]


def test_pdf_without_text_layer_is_reported_not_invented():
    r = _parse(F.scanned_pdf(), "scan.pdf")
    assert r.segments == [] and r.details["pages_without_text"] == [1]


def test_docx_sections_tables_and_paragraph_anchors():
    r = _parse(F.docx_file(), "memo.docx")
    texts = [s for s in r.segments if s.kind == "text"]
    assert texts[0].anchor == {"type": "docx_paragraphs", "start": 1, "end": 3, "heading": "Market Overview"}
    assert "1.8 billion dollars" in texts[0].text
    assert texts[1].anchor["heading"] == "Unit Economics" and texts[1].anchor["start"] == 4
    table = next(s for s in r.segments if s.kind == "table")
    assert table.anchor == {"type": "docx_table", "table": 1}
    assert table.table_data["rows"] == [["Metric", "Value"], ["Net revenue retention", "128%"]]
    assert texts[-1].text == "Payback period is 14 months." and texts[-1].anchor["start"] == 6


def test_pptx_slides_tables_and_notes():
    r = _parse(F.pptx_file(), "deck.pptx")
    assert r.unit_count == 2
    s1 = [s for s in r.segments if s.anchor.get("slide") == 1]
    assert {s.kind for s in s1} == {"text", "notes"}
    assert "15 million pre-money" in next(s for s in s1 if s.kind == "text").text
    assert next(s for s in s1 if s.kind == "notes").anchor == {"type": "pptx_slide", "slide": 1, "notes": True}
    table = next(s for s in r.segments if s.kind == "table")
    assert table.anchor == {"type": "pptx_slide", "slide": 2, "shape": "Traction Table"}
    assert table.table_data["rows"][1] == ["Q3 2025", "640k"]


def test_xlsx_ranges_values_formulas_and_hidden_sheets():
    r = _parse(F.xlsx_file(), "model.xlsx")
    pl = next(s for s in r.segments if s.anchor["sheet"] == "P&L")
    assert pl.anchor == {"type": "xlsx_range", "sheet": "P&L", "range": "A1:C3"}
    assert pl.anchor_label == "P&L!A1:C3"
    assert pl.table_data["rows"][1] == ["Revenue", "2100", "4200"]
    assert pl.table_data["formulas"] == {"D2": "=C2-B2"}
    # openpyxl-written files carry no cached formula results: reported, not computed.
    assert r.details["formulas_without_cached_value"] == 1 and r.details["hidden_sheets"] == ["Assumptions"]


def test_xlsx_large_sheets_split_into_bounded_ranges():
    r = _parse(F.xlsx_file(rows=120), "model.xlsx")
    ranges = [s.anchor["range"] for s in r.segments if s.anchor["sheet"] == "P&L"]
    assert ranges[0].startswith("A1:") and ranges[0].endswith("50") and len(ranges) == 3


def test_extracted_text_is_verbatim_source_text():
    r = _parse(F.pdf(pages=["Exactly this sentence and nothing else."]), "x.pdf")
    assert [s.text for s in r.segments] == ["Exactly this sentence and nothing else."]


# --------------------------------------------------------------------------- rejection
@pytest.mark.parametrize("data, name, code", [
    (b"", "empty.pdf", E.EMPTY),
    (b"plain text, not a document", "notes.txt", E.UNSUPPORTED),
    (b"plain text", "fake.pdf", E.UNSUPPORTED),
    (F.OLE_LEGACY, "legacy.doc", E.LEGACY_OR_ENCRYPTED_OFFICE),
    (F.OLE_LEGACY, "encrypted.docx", E.LEGACY_OR_ENCRYPTED_OFFICE),
    (F.pdf(), "disguised.docx", E.EXTENSION_MISMATCH),
    (F.docx_file(), "disguised.pdf", E.EXTENSION_MISMATCH),
    (F.zip_bomb_docx(), "bomb.docx", E.ARCHIVE_UNSAFE),
    (F.traversal_docx(), "trav.docx", E.ARCHIVE_UNSAFE),
    (F.macro_docx(), "macro.docx", E.MACROS),
    (b"PK\x03\x04not really a zip", "broken.docx", E.MALFORMED),
])
def test_unsafe_or_unsupported_files_are_rejected_before_parsing(data, name, code):
    with pytest.raises(E.DocumentRejected) as err:
        detect(data, name)
    assert err.value.code == code


def test_oversized_file_rejected(monkeypatch):
    monkeypatch.setattr(settings, "DOCINTEL_MAX_BYTES", 100)
    with pytest.raises(E.DocumentRejected) as err:
        detect(F.pdf(), "big.pdf")
    assert err.value.code == E.TOO_LARGE


@pytest.mark.parametrize("data, name, code", [
    (F.pdf(encrypt=True), "locked.pdf", E.ENCRYPTED),
    (F.truncated_docx(), "cut.docx", E.MALFORMED),
])
def test_encrypted_and_malformed_files_fail_safely(data, name, code):
    with pytest.raises(E.DocumentRejected) as err:
        _parse(data, name)
    assert err.value.code == code


def test_too_many_pages_rejected(monkeypatch):
    monkeypatch.setattr(settings, "DOCINTEL_MAX_UNITS", 1)
    with pytest.raises(E.DocumentRejected) as err:
        _parse(F.pdf(), "long.pdf")
    assert err.value.code == E.TOO_COMPLEX


@pytest.mark.parametrize("raw, expected", [
    ("../../etc/passwd", "passwd"), ("C:\\x\\deck.pdf", "deck.pdf"), ("a\x00b\nc.pdf", "abc.pdf"),
    ("", "document"), ("x" * 400 + ".pdf", "x" * 255),
])
def test_filenames_are_sanitised(raw, expected):
    assert safe_filename(raw) == expected


# --------------------------------------------------------------------------- embeddings
def test_local_embedding_is_deterministic_normalised_and_lexically_sensitive():
    e = LocalHashEmbedder()
    a, b, c = e.embed("annual revenue growth"), e.embed("annual revenue growth"), e.embed("office lease terms")
    assert a == b and len(a) == 384 and abs(sum(x * x for x in a) - 1.0) < 1e-9
    near = sum(x * y for x, y in zip(a, e.embed("revenue growth was strong")))
    far = sum(x * y for x, y in zip(a, c))
    assert near > far
    assert e.embed("") == [0.0] * 384
