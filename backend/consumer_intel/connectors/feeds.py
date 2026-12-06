"""RSS / Atom feeds: Google Alerts and Talkwalker Alerts (free RSS delivery), and any
generic feed on an approved allowlisted host. Feeds are discovery sources: they yield
links, titles and snippets ('alert_hit' items), never full conversations.

XML is untrusted: DOCTYPE/ENTITY declarations are refused and size is capped by the fetcher.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Iterator
from urllib.parse import parse_qs, urlsplit

from consumer_intel.connectors.base import CollectContext, Connector, html_to_text, parse_time
from consumer_intel.pipeline import RawItem

ATOM = "{http://www.w3.org/2005/Atom}"
PLATFORM_HOSTS = {"reddit.com": "reddit", "news.ycombinator.com": "hackernews", "lobste.rs": "lobsters",
                  "youtube.com": "youtube", "youtu.be": "youtube", "x.com": "x", "twitter.com": "x",
                  "instagram.com": "instagram", "facebook.com": "facebook", "linkedin.com": "linkedin",
                  "quora.com": "quora", "amazon.in": "amazon", "flipkart.com": "flipkart"}


class UnsafeXML(ValueError):
    pass


def platform_for(url: str) -> str:
    host = urlsplit(url or "").netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("old.")
    for h, p in PLATFORM_HOSTS.items():
        if host == h or host.endswith("." + h):
            return p
    return "web"


def unwrap_redirect(url: str) -> str:
    """Google Alerts links are google.com/url?...&url=<target>; return the target."""
    p = urlsplit(url or "")
    if p.netloc.endswith("google.com") and p.path == "/url":
        q = parse_qs(p.query)
        for k in ("url", "q"):
            if q.get(k) and q[k][0].startswith(("http://", "https://")):
                return q[k][0]
    return url


def parse_feed(data: bytes) -> list[dict]:
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data.lower():
        raise UnsafeXML("DOCTYPE/ENTITY declarations are not accepted")
    root = ET.fromstring(data)
    out = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link = e.find(f"{ATOM}link")
            out.append({"id": (e.findtext(f"{ATOM}id") or "").strip(),
                        "url": link.get("href") if link is not None else None,
                        "title": html_to_text(e.findtext(f"{ATOM}title")),
                        "text": html_to_text(e.findtext(f"{ATOM}content") or e.findtext(f"{ATOM}summary")),
                        "published": e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")})
    else:
        for it in root.iter("item"):
            out.append({"id": (it.findtext("guid") or "").strip(), "url": (it.findtext("link") or "").strip(),
                        "title": html_to_text(it.findtext("title")), "text": html_to_text(it.findtext("description")),
                        "published": it.findtext("pubDate")})
    return out


class FeedConnector(Connector):
    """config: {"feed_url": "...", "max_entries": 500}"""
    source_id = "rss_feed"
    ceiling = {"posts": "partial", "comments": "no", "replies": "no", "history": "partial"}   # link + summary entries only

    def collect(self, ctx: CollectContext) -> Iterator[RawItem]:
        entries = parse_feed(ctx.fetcher.get(ctx.config["feed_url"]).content)
        for e in entries[: int(ctx.config.get("max_entries", 500))]:
            url = unwrap_redirect(e["url"]) if e["url"] else None
            yield RawItem(platform_for(url) if url else "web", "alert_hit",
                          external_id=f"{self.source_id}:{e['id']}" if e["id"] else None, url=url, title=e["title"],
                          text=e["text"], published_at=parse_time(e["published"]))
        ctx.gap("discovery_only_no_conversation")


class GoogleAlertsFeedConnector(FeedConnector):
    source_id = "google_alerts"


class TalkwalkerAlertsFeedConnector(FeedConnector):
    source_id = "talkwalker_alerts"
