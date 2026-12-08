"""Research connectors and their registry.

A connector turns a query into pages of raw source items. It never decides what a source *means*: provenance,
quality, classification and review are applied by research/service.py, identically for every connector.

Status of each connector is stated honestly in CATALOG:
* offline_fixture  implemented; reads synthetic JSON packs shipped in research/fixtures (no network, no cost).
                   Development and test environments only: refused anywhere else.
* web_page         implemented; fetches analyst-listed URLs through the consumer-intel PoliteFetcher. External hosts
                   are refused until live collection is approved (CI_LIVE_COLLECTION + approval timestamp) and the
                   host is on the run's allowlist; in dev/test it can reach loopback hosts only. Never run live here.
* consumer_intel   delegated: reviews, Reddit, YouTube and social are collected by the consumer-intelligence module
                   (its own governed Apify / fetcher pipeline) and reach diligence as its evidence pack.
* news_api, industry_reports, regulatory_registry, founder_registry
                   not implemented: no provider has been chosen or approved. They are listed so the gap is visible.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

FIXTURES = Path(__file__).parent / "fixtures"
_FIXTURE_NAME = re.compile(r"^[a-z0-9_]{1,60}$")


class ConnectorError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


@dataclass
class RawSource:
    source_type: str
    url: Optional[str]
    title: str
    content: str
    publisher: Optional[str] = None
    author: Optional[str] = None
    published_at: Optional[datetime] = None
    licence: Optional[str] = None
    claims: list[dict] = field(default_factory=list)
    data_status: str = "synthetic"


@dataclass
class Page:
    items: list[RawSource]
    cursor: Optional[str]          # next page, or None
    cost_usd: float = 0.0
    note: Optional[str] = None
    not_fetched: int = 0           # listed items the connector could not or would not fetch (reasons in note)


CATALOG = [
    {"key": "offline_fixture", "status": "implemented", "mode": "offline", "cost_per_item_usd": 0.0,
     "source_types": ["company_website", "product_catalogue", "news", "industry_report", "competitor_website",
                      "regulatory", "founder_profile"],
     "description": "Synthetic research packs for development, tests and demos. No network access, no cost."},
    {"key": "web_page", "status": "implemented", "mode": "live", "cost_per_item_usd": 0.0,
     "source_types": ["company_website", "product_catalogue", "news", "competitor_website", "regulatory",
                      "founder_profile"],
     "description": "Fetches analyst-listed public pages (no login, robots respected, per-host rate limit). "
                    "External hosts are refused until live collection is approved."},
    {"key": "consumer_intel", "status": "delegated", "mode": "live", "cost_per_item_usd": None,
     "source_types": ["customer_review", "reddit", "youtube", "social"],
     "description": "Collected by the Consumer Intelligence module (governed, budgeted, approval-gated) and "
                    "published to the data room as its evidence pack."},
    {"key": "news_api", "status": "not_implemented", "mode": "live", "cost_per_item_usd": None,
     "source_types": ["news"], "description": "No news provider chosen or approved."},
    {"key": "industry_reports", "status": "not_implemented", "mode": "live", "cost_per_item_usd": None,
     "source_types": ["industry_report"], "description": "No report provider chosen or licensed. Analysts can "
                                                        "upload licensed reports to the data room as third-party."},
    {"key": "regulatory_registry", "status": "not_implemented", "mode": "live", "cost_per_item_usd": None,
     "source_types": ["regulatory"], "description": "No registry integration (e.g. company filings) approved."},
    {"key": "founder_registry", "status": "not_implemented", "mode": "live", "cost_per_item_usd": None,
     "source_types": ["founder_profile"], "description": "No founder background provider approved."},
]
BY_KEY = {c["key"]: c for c in CATALOG}

_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|mc_eid|ref|ref_src)$", re.I)


def canonical_url(url: Optional[str]) -> Optional[str]:
    """Lower-case scheme and host, no fragment, no tracking parameters, sorted query, no trailing slash."""
    if not url:
        return None
    p = urlsplit(url.strip())
    if not p.scheme or not p.netloc:
        return None
    host = p.netloc.lower().removeprefix("www.")
    q = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k)))
    path = p.path.rstrip("/") or ""
    return urlunsplit((p.scheme.lower(), host, path, q, ""))


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    return datetime.fromisoformat(str(v)).replace(tzinfo=None)


class OfflineFixtureConnector:
    key = "offline_fixture"
    mode = "offline"

    def pages(self, query: dict, page_size: int = 5) -> Iterator[Page]:
        name = str(query.get("fixture") or "")
        if not _FIXTURE_NAME.match(name):
            raise ConnectorError("invalid_query", "query.fixture must name a research fixture pack")
        path = FIXTURES / f"{name}.json"
        if not path.is_file():
            raise ConnectorError("fixture_not_found", name)
        pack = json.loads(path.read_text("utf-8"))
        wanted = set(query.get("source_types") or [])
        items = [i for i in pack["items"] if not wanted or i["source_type"] in wanted]
        for start in range(0, len(items), page_size):
            chunk = items[start:start + page_size]
            nxt = start + page_size
            yield Page(items=[self._raw(i) for i in chunk], cursor=str(nxt) if nxt < len(items) else None)

    @staticmethod
    def _raw(i: dict) -> RawSource:
        return RawSource(source_type=i["source_type"], url=i.get("url"), title=i["title"], content=i["content"],
                         publisher=i.get("publisher"), author=i.get("author"), published_at=_dt(i.get("published_at")),
                         licence=i.get("licence"), claims=list(i.get("claims") or []), data_status="synthetic")


# Refusals that concern one page, not the run's scope or safety: that URL is skipped and logged, the others are
# still fetched. Every other policy refusal (live collection disabled, a host outside the allowlist, an internal
# destination, a bad scheme, credentials in a URL) stops the whole run.
PER_URL_REFUSALS = frozenset({"robots_disallow", "robots_unavailable", "response_too_large", "redirect_not_followed",
                              "circuit_open"})


class WebPageConnector:
    """Analyst-listed URLs, fetched politely. Scope and approval are enforced by PoliteFetcher itself."""
    key = "web_page"
    mode = "live"

    def __init__(self, db_factory, allowlist: tuple[str, ...]):
        from consumer_intel.fetcher import PoliteFetcher, Scope
        self.fetcher = PoliteFetcher(db_factory=db_factory,
                                     scope=Scope(allowlisted_hosts=tuple(allowlist), obey_robots=True))

    def pages(self, query: dict, page_size: int = 5) -> Iterator[Page]:
        from consumer_intel.fetcher import AccessFailed, PolicyBlocked
        urls = [str(u) for u in (query.get("urls") or [])]
        stype = query.get("source_type") or "company_website"
        if not urls:
            raise ConnectorError("invalid_query", "query.urls is required")
        for start in range(0, len(urls), page_size):
            items, notes = [], []
            for url in urls[start:start + page_size]:
                try:
                    r = self.fetcher.get(url)
                except PolicyBlocked as e:
                    if e.code not in PER_URL_REFUSALS:   # scope and safety: the whole run stops
                        raise ConnectorError("policy_blocked", f"{e.code}: {e}") from None
                    notes.append(f"{url}: not fetched ({e.code})")   # this page only; it is never fetched
                    continue
                except AccessFailed as e:
                    notes.append(f"{url}: {e}")
                    continue
                if r.status != 200:
                    notes.append(f"{url}: HTTP {r.status}")
                    continue
                title, txt = _html_text(r.text)
                items.append(RawSource(source_type=stype, url=r.url, title=title or url, content=txt,
                                       publisher=urlsplit(r.url).hostname, data_status="live"))
            nxt = start + page_size
            yield Page(items=items, cursor=str(nxt) if nxt < len(urls) else None, note="; ".join(notes) or None,
                       not_fetched=len(notes))


def _html_text(html: str) -> tuple[str, str]:
    from parsel import Selector
    sel = Selector(text=html)
    title = (sel.css("title::text").get() or "").strip()
    body = " ".join(t.strip() for t in sel.xpath("//body//text()[not(ancestor::script) and not(ancestor::style)]")
                    .getall() if t.strip())
    return title[:300], body[:200000]


def connector(key: str, *, db_factory=None, allowlist: tuple[str, ...] = ()):
    c = BY_KEY.get(key)
    if c is None:
        raise ConnectorError("unknown_connector", key)
    if c["status"] != "implemented":
        raise ConnectorError(f"connector_{c['status']}", c["description"])
    if key == "offline_fixture":
        from consumer_intel.fetcher import dev_environment
        if not dev_environment():
            # synthetic packs never reach a non-development deployment's data room
            raise ConnectorError("development_only", "synthetic research packs run only in development and test")
        return OfflineFixtureConnector()
    return WebPageConnector(db_factory, allowlist)
