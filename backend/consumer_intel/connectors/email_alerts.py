"""Email ingestion for free alert services (Google Alerts, Talkwalker Alerts, F5Bot,
Social Searcher). Delivery paths: .eml upload through the API (manual), a local
Maildir drop folder, or an IMAP mailbox (inactive until live collection is approved).

Emails are untrusted input: size-capped, attachments ignored, no remote content is
ever fetched, only outbound links with their anchor text and nearby snippet are kept.
Real email layouts have NOT been verified: the parsers are generic (link extraction
with sender-specific link unwrapping and filtering) and tested on synthetic fixtures;
each must be validated against a genuine alert email before activation.
"""
from __future__ import annotations

import email
import hashlib
import re
from email import policy
from html.parser import HTMLParser
from typing import Iterator, Optional
from urllib.parse import urlsplit

from consumer_intel.connectors.base import parse_time
from consumer_intel.connectors.feeds import platform_for, unwrap_redirect
from consumer_intel.pipeline import RawItem

MAX_EMAIL_BYTES = 2 * 1024 * 1024
# What alert emails can yield: a link and snippet per hit (Reddit comment links classed as
# comments); never threads, replies or history.
CAPABILITY_CEILING = {"posts": "partial", "comments": "partial", "replies": "no", "history": "no"}
SENDERS = {"google.com": "google_alerts", "talkwalker.com": "talkwalker_alerts", "f5bot.com": "f5bot",
           "social-searcher.com": "social_searcher"}
SKIP_LINK = re.compile(r"unsubscribe|manage|settings|preferences|feedback|privacy|terms|help|login|signin|"
                       r"account|support\.google|policies\.google|/alerts(\?|/|$)", re.I)
URL_RX = re.compile(r"https?://[^\s<>\"')\]]+")
REDDIT_COMMENT = re.compile(r"/comments/[a-z0-9]+/[^/]*/[a-z0-9]+/?", re.I)


class EmailRejected(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: Optional[str] = None
        self._text: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)
        self.text.append(data)


def sender_source(msg) -> Optional[str]:
    addr = str(msg.get("From", "")).lower()
    m = re.search(r"@([a-z0-9.-]+)", addr)
    domain = m.group(1) if m else ""
    for d, src in SENDERS.items():
        if domain == d or domain.endswith("." + d):
            return src
    return None


def parse_alert_email(data: bytes, expected_source: Optional[str] = None) -> tuple[str, list[RawItem]]:
    if len(data) > MAX_EMAIL_BYTES:
        raise EmailRejected("email_too_large")
    msg = email.message_from_bytes(data, policy=policy.default)
    src = sender_source(msg)
    if src is None:
        raise EmailRejected("unknown_sender")
    if expected_source and src != expected_source:
        raise EmailRejected("sender_mismatch")
    sent = parse_time(msg.get("Date"))
    msg_id = (msg.get("Message-ID") or "").strip() or hashlib.sha256(data).hexdigest()
    html_part = msg.get_body(preferencelist=("html",))
    text_part = msg.get_body(preferencelist=("plain",))
    candidates: list[tuple[str, str, str]] = []        # (url, title, snippet)
    if html_part is not None:
        p = _Links()
        p.feed(html_part.get_content())
        for href, anchor in p.links:
            candidates.append((href, anchor, ""))
    elif text_part is not None:
        lines = text_part.get_content().splitlines()
        for i, line in enumerate(lines):
            for u in URL_RX.findall(line):
                title = line.replace(u, "").strip(" -:|") or (lines[i - 1].strip() if i else "")
                snippet = " ".join(x.strip() for x in lines[i + 1:i + 3] if x.strip() and not URL_RX.search(x))
                candidates.append((u, title, snippet))
    sender_domain = next(d for d, s in SENDERS.items() if s == src)
    items, seen = [], set()
    for href, title, snippet in candidates:
        url = unwrap_redirect(href.strip())
        host = urlsplit(url).netloc.lower()
        if not url.startswith(("http://", "https://")) or SKIP_LINK.search(url):
            continue
        if host == sender_domain or host.endswith("." + sender_domain):
            continue                                    # the service's own pages (manage, unsubscribe...)
        if url in seen:
            continue
        seen.add(url)
        platform = platform_for(url)
        kind = "comment" if platform == "reddit" and REDDIT_COMMENT.search(urlsplit(url).path) else "alert_hit"
        items.append(RawItem(platform, kind, external_id=f"email:{hashlib.sha256((msg_id + url).encode()).hexdigest()}",
                             url=url, title=title or None, text=snippet or None, published_at=sent))
    return src, items


def maildir_messages(path: str) -> Iterator[bytes]:
    """Messages in a local Maildir drop folder (read-only)."""
    import mailbox

    md = mailbox.Maildir(path, factory=None, create=False)
    for key in md.iterkeys():
        yield md.get_bytes(key)


class ImapMailbox:
    """Read-only IMAP polling of a dedicated alerts mailbox. Inactive: refuses to connect
    unless live collection is approved, and only to a host registered on the subscription.
    `client_factory` is injectable for tests (no network)."""

    def __init__(self, host: str, user: str, password: str, folder: str = "INBOX", client_factory=None):
        self.host, self.user, self.password, self.folder = host, user, password, folder
        self.client_factory = client_factory

    def fetch_unseen(self, limit: int = 200) -> Iterator[bytes]:
        from core.config import settings
        from consumer_intel.fetcher import PolicyBlocked, is_loopback, vet_destination

        live = settings.CI_LIVE_COLLECTION == "enabled" and settings.CI_LIVE_COLLECTION_APPROVED_AT
        if not live and not is_loopback(self.host):     # applies to injected test clients too
            raise PolicyBlocked("live_collection_disabled")
        vet_destination(self.host)                      # no internal hosts outside dev/test
        import imaplib

        client = (self.client_factory or imaplib.IMAP4_SSL)(self.host)
        try:
            client.login(self.user, self.password)
            client.select(self.folder, readonly=True)
            typ, data = client.search(None, "UNSEEN")
            for num in (data[0].split() if data and data[0] else [])[:limit]:
                typ, parts = client.fetch(num, "(BODY.PEEK[])")
                for part in parts or []:
                    if isinstance(part, tuple) and len(part) == 2:
                        yield part[1]
        finally:
            try:
                client.logout()
            except Exception:  # noqa: BLE001
                pass
