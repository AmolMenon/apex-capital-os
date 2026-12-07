"""Document intelligence gaps (unit tier, synthetic files): CSV documents, Excel error values, merged cells,
document-type classification."""
import io

import openpyxl
import pytest

from docintel import errors as E
from docintel.classify import DOC_TYPES, classify
from docintel.detect import detect
from docintel.parsers import parse
from finance import ingest
from finance import normalise as NZ

pytestmark = pytest.mark.unit


# ------------------------------------------------------------------------------------------------------ CSV
def test_csv_is_parsed_with_range_anchors_and_formula_like_cells_counted():
    rows = ["order_id,order_date,sku,qty,net_value"] + [f"O{i},2025-09-{(i % 28) + 1:02d},SKU-{i % 3},1,{100 + i}"
                                                        for i in range(1, 61)] + ["=HYPERLINK(\"x\"),,,,"]
    data = ("﻿" + "\n".join(rows) + "\n").encode()
    assert detect(data, "orders.csv") == "csv"
    r = parse("csv", data)
    assert r.format == "csv" and len(r.segments) == 2 and r.details["rows"] == 62
    assert r.segments[0].anchor == {"type": "csv_range", "range": "A1:E50"}
    assert r.segments[0].table_data["rows"][0] == ["order_id", "order_date", "sku", "qty", "net_value"]
    assert r.details["formula_like_cells"] == 1                 # kept as text, never evaluated
    assert "=HYPERLINK" in r.segments[1].text


@pytest.mark.parametrize("data,name,code", [
    (b"a,b\n1,2\n", "notes.txt", E.UNSUPPORTED),                 # plain text only under a .csv name
    ("a,b\n\xe9,2\n".encode("latin-1"), "x.csv", E.UNSUPPORTED),  # not UTF-8
    (b"a,b\x00\n", "x.csv", E.UNSUPPORTED),                       # binary
    (b"%PDF-1.4 fake", "x.csv", E.EXTENSION_MISMATCH),            # content decides the format
])
def test_csv_detection_is_strict(data, name, code):
    with pytest.raises(E.DocumentRejected) as exc:
        detect(data, name)
    assert exc.value.code == code


# ----------------------------------------------------------------------------- Excel errors and merged cells
def _workbook(merge_header=False, merge_value=False, error=True) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MIS"
    ws["A1"] = "Synthetic Snacks Pvt Ltd - monthly MIS (INR, ex GST, standalone, unaudited)"
    ws.append([])
    ws.append(["Particulars", "Apr-25", "May-25", "Jun-25"])
    ws.append(["Net revenue", 1000, 1100, "#REF!" if error else 1200])
    ws.append(["COGS", 400, 440, 480])
    if merge_header:
        ws.merge_cells("B3:C3")
    if merge_value:
        ws.merge_cells("B5:C5")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _ingest(data):
    return ingest.run(data, "xlsx", NZ.DocContext("syn.xlsx", "syn.xlsx", "record"), policy_status="placeholder")


def test_excel_error_values_are_material_issues_not_facts():
    res = _ingest(_workbook())
    errs = [i for i in res.issues if i.code == "FORMULA_ERROR"]
    assert len(errs) == 1 and errs[0].severity == "material" and errs[0].location == "MIS!D4"
    assert errs[0].detail["error"] == "#REF!"
    assert not any(f.cell_ref == "MIS!D4" for f in res.facts)
    assert any(f.cell_ref == "MIS!C4" for f in res.facts)          # the rest of the row is still read
    doc = parse("xlsx", _workbook())
    assert doc.details["formula_errors"] == {"#REF!": 1}


def test_merged_cells_are_never_attributed_to_one_period():
    res = _ingest(_workbook(merge_value=True, error=False))
    merged = [i for i in res.issues if i.code == "MERGED_VALUE"]
    assert merged and merged[0].detail["merged_range"] == "B5:C5" and merged[0].severity == "material"
    assert not any(f.cell_ref == "MIS!B5" for f in res.facts)
    hdr = _ingest(_workbook(merge_header=True, error=False))
    # "Apr-25" merged across B3:C3: each value under it is flagged, and no fact is attributed to either column
    flagged = sorted((i.location, i.severity) for i in hdr.issues if i.code == "MERGED_PERIOD_HEADER")
    assert flagged == [("MIS!B4", "material"), ("MIS!B5", "material")]
    assert sorted(f.cell_ref for f in hdr.facts) == ["MIS!D4", "MIS!D5"]


# ------------------------------------------------------------------------------------------ classification
@pytest.mark.parametrize("filename,fmt,text,expected", [
    ("Banyan_Brew_Audited_FS_FY25.pdf", "pdf", "Independent Auditor's Report ... true and fair view ... "
                                                "Balance Sheet as at 31 March 2025", "audited_financials"),
    ("Tamarind_Trail_MIS_FY2026.xlsx", "xlsx", "GMV | Net revenue | CM1 | CM2", "management_accounts"),
    ("Orbit_Pet_Cap_Table.xlsx", "xlsx", "Shareholder | Shares | Fully diluted %", "cap_table"),
    ("Series A Term Sheet.docx", "docx", "liquidation preference ... anti-dilution ... governing law",
     "legal_agreement"),
    ("Company Overview.pptx", "pptx", "The problem. Our solution. Market opportunity. Traction. The ask.",
     "pitch_deck"),
    ("orders_sep25.csv", "csv", "order id | order date | sku | qty", "customer_data"),
    ("FY27 projections v3.xlsx", "xlsx", "Assumptions | Base case | FY27E | FY28E", "financial_model"),
])
def test_classifier_types_common_data_room_files(filename, fmt, text, expected):
    c = classify(filename, fmt, [text])
    assert c["doc_type"] == expected and c["confidence"] in ("high", "medium") and c["rules"]
    assert c["label"] == DOC_TYPES[expected] and c["method"] == "rules"


def test_classifier_does_not_guess_without_evidence():
    c = classify("scan_0001.pdf", "pdf", ["lorem ipsum dolor sit amet"])
    assert c["doc_type"] == "other" and c["confidence"] == "low" and c["rules"] == []
