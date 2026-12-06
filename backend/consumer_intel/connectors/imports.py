"""Manual import of CSV/JSON exports (from a tool's own export feature or an authorised
data export). Column mapping: an explicit map, or a preset. The Social Searcher
preset is a best guess of common column names and is UNVERIFIED against a real export;
unmapped required fields are reported per row, never guessed."""
from __future__ import annotations

import csv
import io
import json
from typing import Optional

from consumer_intel.connectors.base import parse_time
from consumer_intel.connectors.feeds import platform_for
from consumer_intel.pipeline import ITEM_TYPES, RawItem

MAX_IMPORT_BYTES = 20 * 1024 * 1024
MAX_ROWS = 50000
# An export can carry anything the exporting tool had, including parent ids.
CAPABILITY_CEILING = {"posts": "yes", "comments": "yes", "replies": "yes", "history": "yes"}
FIELDS = ("external_id", "url", "title", "text", "author", "published_at", "platform", "item_type",
          "parent_external_id", "thread_external_id", "likes")
PRESETS = {
    "generic": {f: [f] for f in FIELDS},
    "social_searcher": {        # UNVERIFIED column names
        "external_id": ["postid", "post id", "id"], "url": ["url", "link", "post url"],
        "text": ["text", "content", "message"], "title": ["title"], "author": ["user", "author", "username"],
        "published_at": ["posted", "date", "published", "created"], "platform": ["network", "source", "platform"],
        "item_type": ["type"]},
}


class ImportRejected(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _rows(data: bytes, fmt: str) -> list[dict]:
    if len(data) > MAX_IMPORT_BYTES:
        raise ImportRejected("import_too_large")
    text = data.decode("utf-8-sig", errors="strict") if data else ""
    if fmt == "json":
        rows = json.loads(text)
        if isinstance(rows, dict):
            rows = rows.get("items") or rows.get("data") or []
        if not isinstance(rows, list):
            raise ImportRejected("json_not_a_list")
    elif fmt == "csv":
        rows = list(csv.DictReader(io.StringIO(text)))
    else:
        raise ImportRejected("unsupported_format")
    if len(rows) > MAX_ROWS:
        raise ImportRejected("too_many_rows")
    return [r for r in rows if isinstance(r, dict)]


def resolve_mapping(columns: list[str], preset: str, explicit: Optional[dict]) -> dict:
    lower = {c.strip().lower(): c for c in columns}
    mapping = {}
    for f, names in PRESETS.get(preset, PRESETS["generic"]).items():
        for n in names:
            if n in lower:
                mapping[f] = lower[n]
                break
    for f, col in (explicit or {}).items():
        if f in FIELDS and col in columns:
            mapping[f] = col
    return mapping


def read_import(data: bytes, fmt: str, *, preset: str = "generic", mapping: Optional[dict] = None,
                default_platform: Optional[str] = None) -> tuple[list[RawItem], dict]:
    rows = _rows(data, fmt)
    cols = list(dict.fromkeys(k for r in rows for k in r))   # union: JSON rows need not share keys
    m = resolve_mapping(cols, preset, mapping)
    problems: dict[str, int] = {}
    items = []
    for r in rows:
        g = lambda f: (str(r.get(m[f])).strip() if f in m and r.get(m[f]) not in (None, "") else None)  # noqa: E731
        url, text, title = g("url"), g("text"), g("title")
        if not (url or text or title):
            problems["row_without_content"] = problems.get("row_without_content", 0) + 1
            continue
        kind = (g("item_type") or "post").lower()
        if kind not in ITEM_TYPES:
            problems["unknown_item_type_defaulted"] = problems.get("unknown_item_type_defaulted", 0) + 1
            kind = "post"
        likes = g("likes")
        items.append(RawItem((g("platform") or default_platform or platform_for(url or "")).lower(), kind,
                             external_id=g("external_id"), url=url, title=title, text=text, author=g("author"),
                             published_at=parse_time(g("published_at")),
                             parent_external_id=g("parent_external_id"), thread_external_id=g("thread_external_id"),
                             engagement={"likes": int(likes)} if likes and likes.isdigit() else None))
    return items, {"rows": len(rows), "mapped_columns": sorted(m), "problems": problems}
