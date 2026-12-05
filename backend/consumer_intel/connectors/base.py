"""Connector contract. A connector turns one subscription into RawItems; it never
touches the database and never reaches the network except through the fetcher."""
from __future__ import annotations

import abc
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Iterator, Optional

from consumer_intel.fetcher import PoliteFetcher
from consumer_intel.pipeline import RawItem


@dataclass
class CollectContext:
    fetcher: PoliteFetcher
    config: dict
    secret: Optional[str] = None
    max_items: int = 5000
    gaps: dict = field(default_factory=dict)        # limitation code -> count (reported in coverage)
    units: int = 0                                   # provider quota units consumed

    def gap(self, code: str, n: int = 1) -> None:
        self.gaps[code] = self.gaps.get(code, 0) + n


class Connector(abc.ABC):
    source_id: str
    default_base: str = ""
    # The most this code can actually collect, per capability (no < partial < yes). The
    # catalog may never declare more than this (tests/test_ci_units.py enforces it).
    ceiling: dict = {"posts": "no", "comments": "no", "replies": "no", "history": "no"}

    def base(self, ctx: CollectContext) -> str:
        return (ctx.config.get("api_base") or self.default_base).rstrip("/")

    @abc.abstractmethod
    def collect(self, ctx: CollectContext) -> Iterator[RawItem]:
        ...


class PageGuard:
    """Stops cursor/token pagination on a repeated token (a provider loop) or at a page
    limit, recording either as a coverage gap instead of spinning forever."""

    def __init__(self, ctx: CollectContext, limit: int = 50):
        self.ctx, self.limit, self.pages, self.seen = ctx, max(1, int(limit)), 0, set()

    def more(self, token) -> bool:
        self.pages += 1
        if not token:
            return False
        if token in self.seen:
            self.ctx.gap("pagination_loop_detected")
            return False
        if self.pages >= self.limit:
            self.ctx.gap("page_limit_reached")
            return False
        self.seen.add(token)
        return True


def parse_time(value) -> Optional[datetime]:
    """ISO-8601, RFC-822 or epoch seconds -> naive UTC."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
            return datetime.fromtimestamp(int(value), tz=timezone.utc).replace(tzinfo=None)
        v = str(value).strip()
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            dt = parsedate_to_datetime(v)
        return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt
    except (ValueError, TypeError, OverflowError):
        return None


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "li"):
            self.parts.append(" ")


def html_to_text(value: Optional[str]) -> str:
    if not value:
        return ""
    p = _Text()
    p.feed(value)
    return re.sub(r"\s+", " ", html.unescape("".join(p.parts))).strip()
