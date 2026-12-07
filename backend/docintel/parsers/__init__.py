"""Format parsers. Each returns ParseResult with anchored segments; none generates text."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Segment:
    kind: str                       # text | table | title | notes
    anchor: dict                    # format-specific, stable location (see each parser)
    anchor_label: str               # human-readable location
    text: str
    table_data: Optional[dict] = None


@dataclass
class ParseResult:
    format: str
    parser: str
    unit_count: int
    segments: list[Segment]
    details: dict = field(default_factory=dict)   # counts and flags only, never content


def clean(text: Optional[str]) -> str:
    return (text or "").replace("\x00", "").strip()


def cell_str(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return clean(str(value))


def table_text(rows: list[list[str]]) -> str:
    return "\n".join(" | ".join(c for c in row) for row in rows if any(c for c in row))


def parse(fmt: str, data: bytes) -> ParseResult:
    from docintel.parsers import csv_parser, docx_parser, pdf_parser, pptx_parser, xlsx_parser

    return {"pdf": pdf_parser.parse, "docx": docx_parser.parse, "pptx": pptx_parser.parse,
            "xlsx": xlsx_parser.parse, "csv": csv_parser.parse}[fmt](data)
