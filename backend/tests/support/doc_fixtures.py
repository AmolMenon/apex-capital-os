"""Synthetic test documents built in memory (no real portfolio data)."""
from __future__ import annotations

import io
from datetime import datetime
import zipfile

import docx
import fitz
import openpyxl
from pptx import Presentation
from pptx.util import Inches


def pdf(pages=None, table=False, encrypt=False) -> bytes:
    pages = pages if pages is not None else [
        "Synthetic Co annual revenue reached 4.2 million dollars in fiscal 2025.",
        "Gross margin improved to 71 percent while burn fell to 300 thousand per month.",
    ]
    doc = fitz.open()
    for i, body in enumerate(pages):
        page = doc.new_page()
        if body:
            page.insert_text((72, 72), body, fontsize=11)
        if table and i == 0:
            x0, y0, w, h = 72, 200, 150, 24
            cells = [["Metric", "FY2024", "FY2025"], ["ARR", "2.1", "4.2"], ["Customers", "40", "95"]]
            for r, row in enumerate(cells):
                for c, value in enumerate(row):
                    rect = fitz.Rect(x0 + c * w, y0 + r * h, x0 + (c + 1) * w, y0 + (r + 1) * h)
                    page.draw_rect(rect, color=(0, 0, 0), width=0.8)
                    page.insert_text((rect.x0 + 4, rect.y0 + 16), value, fontsize=10)
    out = io.BytesIO()
    if encrypt:
        doc.save(out, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner-synthetic", user_pw="user-synthetic")
    else:
        doc.save(out)
    return out.getvalue()


def scanned_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.draw_rect(fitz.Rect(50, 50, 300, 300), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
    return doc.tobytes()


def docx_file() -> bytes:
    d = docx.Document()
    d.add_heading("Market Overview", level=1)
    d.add_paragraph("Synthetic Co sells compliance software to mid-market banks.")
    d.add_paragraph("The serviceable market is estimated at 1.8 billion dollars.")
    d.add_heading("Unit Economics", level=1)
    d.add_paragraph("Customer acquisition cost is 12 thousand dollars per account.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Metric", "Value"
    t.cell(1, 0).text, t.cell(1, 1).text = "Net revenue retention", "128%"
    d.add_paragraph("Payback period is 14 months.")
    # python-docx stamps the save time into docProps/core.xml: pin it, so "the same file" is the same bytes
    # (otherwise two uploads a second apart are different versions and the idempotency tests flake)
    cp = d.core_properties
    cp.created = cp.modified = cp.last_printed = datetime(2026, 1, 1)
    out = io.BytesIO()
    d.save(out)
    return _pin_zip_times(out.getvalue())


def _pin_zip_times(data: bytes) -> bytes:
    """Zip members carry their write time (2-second resolution): rewrite them with a fixed time so identical
    content gives identical bytes whenever it is generated."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=(2026, 1, 1, 0, 0, 0))
            fixed.compress_type, fixed.external_attr = info.compress_type, info.external_attr
            dst.writestr(fixed, src.read(info.filename))
    return out.getvalue()


def pptx_file() -> bytes:
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Synthetic Co Seed Round"
    s1.placeholders[1].text = "Raising 3 million dollars at a 15 million pre-money valuation."
    s1.notes_slide.notes_text_frame.text = "Presenter note: emphasise the pilot customers."
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Traction"
    shape = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1))
    shape.name = "Traction Table"
    cells = shape.table
    cells.cell(0, 0).text, cells.cell(0, 1).text = "Quarter", "Bookings"
    cells.cell(1, 0).text, cells.cell(1, 1).text = "Q3 2025", "640k"
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def xlsx_file(rows=3) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "P&L"
    ws.append(["Line", "FY2024", "FY2025"])
    ws.append(["Revenue", 2100, 4200])
    ws.append(["COGS", 700, 1220])
    ws["D2"] = "=C2-B2"
    for i in range(rows - 3):
        ws.append([f"Row {i}", i, i * 2])
    hidden = wb.create_sheet("Assumptions")
    hidden.sheet_state = "hidden"
    hidden.append(["Growth", 0.5])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return out.getvalue()


def zip_bomb_docx() -> bytes:
    return _zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"\x00" * (20 * 1024 * 1024)})


def macro_docx() -> bytes:
    base = docx_file()
    with zipfile.ZipFile(io.BytesIO(base)) as z:
        members = {n: z.read(n) for n in z.namelist()}
    members["word/vbaProject.bin"] = b"synthetic macro placeholder"
    return _zip(members)


def traversal_docx() -> bytes:
    return _zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<x/>", "../evil.txt": b"x"})


def truncated_docx() -> bytes:
    return docx_file()[:2000]


OLE_LEGACY = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 1024
