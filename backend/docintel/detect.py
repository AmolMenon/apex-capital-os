"""Content-based format detection and pre-parse safety checks.

The format comes from the bytes, not the filename; the extension must agree
(polyglot/disguise defence). OOXML archives are inspected before any parser
touches them: member count, total uncompressed size, per-member compression
ratio (zip bombs), path traversal names, macros and encryption.
"""
from __future__ import annotations

import io
import os
import zipfile

from core.config import settings
from docintel import errors as E

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # legacy .doc/.xls/.ppt and encrypted OOXML
ZIP_MAGIC = b"PK\x03\x04"
OOXML_MAIN = {"docx": "word/document.xml", "pptx": "ppt/presentation.xml", "xlsx": "xl/workbook.xml"}
EXTENSIONS = {"pdf": {".pdf"}, "docx": {".docx"}, "pptx": {".pptx"}, "xlsx": {".xlsx"}, "csv": {".csv"}}


def detect(data: bytes, filename: str) -> str:
    if not data:
        raise E.DocumentRejected(E.EMPTY)
    if len(data) > settings.DOCINTEL_MAX_BYTES:
        raise E.DocumentRejected(E.TOO_LARGE)
    ext = os.path.splitext(filename or "")[1].lower()
    if data.startswith(OLE_MAGIC):
        raise E.DocumentRejected(E.LEGACY_OR_ENCRYPTED_OFFICE,
                                 "legacy binary Office or password-protected Office file")
    if data[:1024].lstrip().startswith(b"%PDF-"):
        fmt = "pdf"
    elif data.startswith(ZIP_MAGIC):
        fmt = _ooxml_format(data)
    elif ext == ".csv":
        # plain text is only accepted under a .csv name, and only as UTF-8 without NUL bytes
        from docintel.parsers.csv_parser import decode
        decode(data)
        fmt = "csv"
    else:
        raise E.DocumentRejected(E.UNSUPPORTED)
    if ext not in EXTENSIONS[fmt]:
        raise E.DocumentRejected(E.EXTENSION_MISMATCH, f"content is {fmt}, extension is {ext or 'missing'}")
    return fmt


def _ooxml_format(data: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        raise E.DocumentRejected(E.MALFORMED, "corrupt archive") from None
    if len(infos) > settings.DOCINTEL_ZIP_MAX_MEMBERS:
        raise E.DocumentRejected(E.ARCHIVE_UNSAFE, "too many archive members")
    total = 0
    for i in infos:
        name = i.filename
        if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
            raise E.DocumentRejected(E.ARCHIVE_UNSAFE, "unsafe member path")
        if i.flag_bits & 0x1:
            raise E.DocumentRejected(E.ENCRYPTED, "encrypted archive member")
        total += i.file_size
        if i.compress_size and i.file_size / i.compress_size > settings.DOCINTEL_ZIP_MAX_RATIO:
            raise E.DocumentRejected(E.ARCHIVE_UNSAFE, "compression ratio too high")
    if total > settings.DOCINTEL_ZIP_MAX_UNCOMPRESSED:
        raise E.DocumentRejected(E.ARCHIVE_UNSAFE, "uncompressed size too large")
    names = {i.filename for i in infos}
    if "[Content_Types].xml" not in names:
        raise E.DocumentRejected(E.UNSUPPORTED, "not an OOXML package")
    if any(n.lower().endswith("vbaproject.bin") for n in names):
        raise E.DocumentRejected(E.MACROS)
    for fmt, main in OOXML_MAIN.items():
        if main in names:
            return fmt
    raise E.DocumentRejected(E.UNSUPPORTED, "unrecognised OOXML package")
