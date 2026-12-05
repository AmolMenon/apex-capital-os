"""Declarative extraction for approved allowlisted pages (shared by the Scrapy crawler
and the Playwright renderer). The extraction config is part of the allowlist review:

{
  "start_urls": ["https://forum.example/t/brand"],
  "item_selector": "article.post",                 # one element per item
  "item_type": "post",
  "fields": {"external_id": "::attr(id)", "title": "h2::text", "text": ".body ::text",
             "author": ".author::text", "published_at": "time::attr(datetime)", "url": "a.permalink::attr(href)"},
  "children": {"selector": ".comment", "item_type": "comment",
               "fields": {"external_id": "::attr(id)", "text": ".c-body ::text", "author": ".c-author::text"}},
  "follow": {"selector": "a.next::attr(href)", "pattern": "^/t/brand\\?page=\\d+$"}
}
Selectors are CSS (parsel). Comments are extracted only where the page renders them in
public HTML and the config names them: comment support is never inferred.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urljoin, urlsplit

from parsel import Selector

from consumer_intel.connectors.base import parse_time
from consumer_intel.connectors.feeds import platform_for
from consumer_intel.pipeline import ITEM_TYPES, RawItem

FIELD_NAMES = ("external_id", "title", "text", "author", "published_at", "url")


class ExtractionInvalid(ValueError):
    pass


def validate_extraction(cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        raise ExtractionInvalid("extraction must be an object")
    urls = cfg.get("start_urls")
    if not urls or not isinstance(urls, list) or not all(isinstance(u, str) and u.startswith(("http://", "https://"))
                                                          for u in urls):
        raise ExtractionInvalid("start_urls must be a non-empty list of http(s) URLs")
    if not isinstance(cfg.get("item_selector"), str) or not cfg["item_selector"].strip():
        raise ExtractionInvalid("item_selector is required")
    if cfg.get("item_type", "post") not in ITEM_TYPES:
        raise ExtractionInvalid("item_type is invalid")
    for block in (cfg.get("fields") or {}, (cfg.get("children") or {}).get("fields") or {}):
        unknown = set(block) - set(FIELD_NAMES)
        if unknown:
            raise ExtractionInvalid(f"unknown fields: {sorted(unknown)}")
    if not (cfg.get("fields") or {}).get("text") and not (cfg.get("fields") or {}).get("title"):
        raise ExtractionInvalid("fields.text or fields.title is required")
    ch = cfg.get("children")
    if ch is not None and (not isinstance(ch, dict) or not ch.get("selector")
                           or ch.get("item_type", "comment") not in ITEM_TYPES):
        raise ExtractionInvalid("children needs a selector and a valid item_type")
    fo = cfg.get("follow")
    if fo is not None:
        if not isinstance(fo, dict) or not fo.get("selector") or not fo.get("pattern"):
            raise ExtractionInvalid("follow needs selector and pattern")
        re.compile(fo["pattern"])
    return cfg


def _get(sel, css: Optional[str]) -> Optional[str]:
    if not css:
        return None
    vals = [v.strip() for v in sel.css(css).getall() if v and v.strip()]
    return " ".join(vals) if vals else None


def extract_items(html: str, page_url: str, cfg: dict) -> list[RawItem]:
    root = Selector(text=html)
    out: list[RawItem] = []
    for node in root.css(cfg["item_selector"]):
        f = {k: _get(node, v) for k, v in (cfg.get("fields") or {}).items()}
        url = urljoin(page_url, f["url"]) if f.get("url") else page_url
        ext = f.get("external_id")
        ext_id = f"{urlsplit(page_url).netloc}:{ext}" if ext else None
        out.append(RawItem(platform_for(url), cfg.get("item_type", "post"), external_id=ext_id, url=url,
                           title=f.get("title"), text=f.get("text"), author=f.get("author"),
                           published_at=parse_time(f.get("published_at")), thread_external_id=ext_id))
        ch = cfg.get("children")
        if ch:
            for c in node.css(ch["selector"]):
                cf = {k: _get(c, v) for k, v in (ch.get("fields") or {}).items()}
                cext = cf.get("external_id")
                out.append(RawItem(platform_for(url), ch.get("item_type", "comment"),
                                   external_id=f"{urlsplit(page_url).netloc}:{cext}" if cext else None,
                                   url=url, text=cf.get("text"), title=cf.get("title"), author=cf.get("author"),
                                   published_at=parse_time(cf.get("published_at")),
                                   parent_external_id=ext_id, thread_external_id=ext_id))
    return out


def follow_links(html: str, page_url: str, cfg: dict) -> list[str]:
    fo = cfg.get("follow")
    if not fo:
        return []
    rx = re.compile(fo["pattern"])
    host = urlsplit(page_url).netloc
    links = []
    for href in Selector(text=html).css(fo["selector"]).getall():
        u = urljoin(page_url, href.strip())
        p = urlsplit(u)
        rel = p.path + (("?" + p.query) if p.query else "")
        if p.netloc == host and rx.search(rel):        # never leaves the approved host
            links.append(u)
    return links
