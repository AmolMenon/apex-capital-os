"""Common ingestion pipeline: every source (API, RSS, email, manual import, crawl)
produces RawItems that pass through the same steps:

1. validation (scheme, sizes, required fields);
2. per-company term matching (brands, aliases, products, competitors, keywords,
   misspellings, campaigns, hashtags; 'exclude' terms veto). Comments and replies in a
   thread whose post or parent matched are kept as 'thread_context' (a reply rarely
   repeats the brand name), so conversations are not cut apart;
3. author pseudonymisation (HMAC per workspace; raw handles are never stored);
4. idempotent insert keyed by (company, source, external id);
5. cross-source duplicate *linking* (same canonical URL, or same normalised text when the text is substantive;
   see content_hash): the original source reference of every copy is kept;
6. batch accounting (discovered / collected / duplicates / unmatched / rejected /
   failed) feeding coverage and health;
7. hand-off: new items enter processing_status='pending' for the downstream
   comment/conversation/company intelligence layers.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.exc import IntegrityError

from agent_runtime.common import utcnow
from core.config import settings
from consumer_intel.secrets_guard import redact_text, redact_url
from db.models import CIBatch, CICompany, CIItem, CITerm

logger = logging.getLogger("apex.consumer_intel")
MAX_TEXT = 20000
MAX_RAW_URL = 2000
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$|ref$|ref_src$|si$|feature$)")
ITEM_TYPES = ("post", "comment", "reply", "review", "mention", "alert_hit")


@dataclass
class RawItem:
    platform: str
    item_type: str
    external_id: Optional[str] = None
    url: Optional[str] = None
    title: Optional[str] = None
    text: Optional[str] = None
    author: Optional[str] = None                 # pseudonymised before storage
    published_at: Optional[datetime] = None
    parent_external_id: Optional[str] = None
    thread_external_id: Optional[str] = None
    engagement: Optional[dict] = None


@dataclass
class BatchResult:
    batch: CIBatch
    errors: dict = field(default_factory=dict)


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").casefold()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip()


def canonical_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    p = urlsplit(url.strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                       if not TRACKING_PARAMS.match(k.lower())])
    host = p.netloc.lower().removeprefix("www.").removeprefix("m.")
    return urlunsplit(("https", host, p.path.rstrip("/") or "/", query, ""))


class TermMatcher:
    """Word-boundary matching of a company's active terms on normalised text."""

    def __init__(self, terms: list[CITerm]):
        self.include, self.exclude = [], []
        for t in terms:
            if not t.active:
                continue
            pat = re.escape(t.normalized)
            rx = re.compile(rf"(?<!\w){pat}(?!\w)") if not t.normalized.startswith("#") else re.compile(
                rf"(?<![\w#]){pat}(?!\w)")
            (self.exclude if t.kind == "exclude" else self.include).append((t, rx))

    def match(self, text: str) -> tuple[list[dict], bool]:
        n = normalize(text)
        if any(rx.search(n) for _, rx in self.exclude):
            return [], True
        hits = [{"kind": t.kind, "value": t.value} for t, rx in self.include if rx.search(n)]
        return hits, False


def author_key(workspace_id: int, platform: str, author: Optional[str]) -> Optional[str]:
    if not author:
        return None
    key = hmac.new(settings.CI_AUTHOR_HMAC_KEY.encode(), str(workspace_id).encode(), hashlib.sha256).digest()
    return hmac.new(key, f"{platform}:{author.strip().casefold()}".encode(), hashlib.sha256).hexdigest()


class IngestionRefused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def require_secure_author_key() -> None:
    """Outside development/test, refuse to store anything until a unique pseudonymisation
    key is configured (a published default key would make author pseudonyms reversible)."""
    if settings.APP_ENV in ("staging", "production") and not settings.ci_author_key_secure():
        raise IngestionRefused("author_hmac_key_not_configured")


def start_batch(db, company: CICompany, source_id: str, method: str, *, subscription_id=None, created_by=None,
                source_sha256=None, clock=utcnow) -> CIBatch:
    require_secure_author_key()
    b = CIBatch(public_id=str(uuid.uuid4()), workspace_id=company.workspace_id, company_id=company.id,
                subscription_id=subscription_id, source_id=source_id, method=method, status="running",
                discovered=0, collected=0, duplicates=0, unmatched=0, rejected=0, failed=0,
                source_sha256=source_sha256, created_by=created_by, started_at=clock())
    db.add(b)
    db.commit()
    return b


def ingest(db, company: CICompany, batch: CIBatch, items: Iterable[RawItem], *, discovered_via: str,
           require_match: bool, clock=utcnow) -> BatchResult:
    """Run items through the common pipeline. `require_match=False` for subscriptions that
    are already company-specific (alerts for the company's own query, owned channels)."""
    terms = db.query(CITerm).filter_by(company_id=company.id).all()
    matcher = TermMatcher(terms)
    errors: dict[str, int] = {}

    def err(code):
        errors[code] = errors.get(code, 0) + 1

    relevant_threads: set[str] = set()   # threads whose root/parent matched: replies inherit relevance

    def in_relevant_thread(raw) -> bool:
        refs = {r for r in (raw.thread_external_id, raw.parent_external_id) if r}
        if not refs:
            return False
        if refs & relevant_threads:
            return True
        return db.query(CIItem.id).filter(CIItem.company_id == company.id, CIItem.source_id == batch.source_id,
                                          CIItem.external_id.in_(refs)).first() is not None

    for raw in items:
        batch.discovered += 1
        if raw.item_type not in ITEM_TYPES:
            batch.rejected += 1; err("invalid_item_type"); continue
        url = redact_url((raw.url or "").strip()) or None    # no credentials in stored provenance
        if url and (len(url) > MAX_RAW_URL or urlsplit(url).scheme not in ("http", "https")):
            batch.rejected += 1; err("invalid_url"); continue
        text = (raw.text or "")[:MAX_TEXT] or None
        title = (raw.title or "")[:500] or None
        if not (text or title or url):
            batch.rejected += 1; err("empty_item"); continue
        hits, excluded = matcher.match(f"{title or ''} {text or ''}")
        if excluded:
            batch.unmatched += 1; err("excluded_term"); continue
        relevance = "matched" if hits else "subscription"
        if not hits and require_match:
            if not in_relevant_thread(raw):
                batch.unmatched += 1; continue
            relevance = "thread_context"
        canon = canonical_url(url)
        external_id = (redact_text(raw.external_id) or "").strip()[:300] or (
            "url:" + hashlib.sha256((canon or url or "").encode()).hexdigest() if (canon or url) else
            "text:" + hashlib.sha256(normalize(f"{title} {text}").encode()).hexdigest())
        content_sha = content_hash(title, text, canon)
        duplicate_of = _find_duplicate(db, company.id, canon, content_sha)
        item = CIItem(workspace_id=company.workspace_id, company_id=company.id, batch_id=batch.id,
                      source_id=batch.source_id, platform=raw.platform[:40], discovered_via=discovered_via[:60],
                      item_type=raw.item_type, external_id=external_id, url=url, title=title, text=text,
                      author_key=author_key(company.workspace_id, raw.platform, raw.author),
                      published_at=raw.published_at, collected_at=clock(),
                      parent_external_id=(raw.parent_external_id or None) and raw.parent_external_id[:300],
                      thread_external_id=(raw.thread_external_id or None) and raw.thread_external_id[:300],
                      content_sha256=content_sha, matched_terms=hits, relevance=relevance,
                      engagement=raw.engagement or None, duplicate_of_id=duplicate_of, processing_status="pending")
        try:
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:
            batch.duplicates += 1   # same (company, source, external id): already ingested
            continue
        batch.collected += 1
        relevant_threads.add(external_id)
        if raw.thread_external_id and relevance != "thread_context":
            relevant_threads.add(raw.thread_external_id[:300])
        if duplicate_of:
            batch.duplicates += 1
    return BatchResult(batch, errors)


SUBSTANTIVE_WORDS, SUBSTANTIVE_CHARS = 8, 40


def content_hash(title: Optional[str], text: Optional[str], canon: Optional[str]) -> str:
    """Hash used to link duplicate copies. Substantive text (8+ words, 40+ characters) is hashed without its link,
    so the same review copied to another platform or listing is linked and counted once. Short text keeps the link
    in the hash: two people writing "love it" on different listings are different records."""
    body = normalize(f"{title or ''}\n{text or ''}")
    if len(body) >= SUBSTANTIVE_CHARS and len(body.split()) >= SUBSTANTIVE_WORDS:
        return hashlib.sha256(body.encode()).hexdigest()
    return hashlib.sha256(normalize(f"{title or ''}\n{text or ''}\n{canon or ''}").encode()).hexdigest()


def _find_duplicate(db, company_id: int, canon: Optional[str], content_sha: str) -> Optional[int]:
    """First non-duplicate item of the company with the same normalised content or the same
    canonical URL. (URL comparison scans the company's most recent 5,000 URL items.)"""
    q = db.query(CIItem.id).filter(CIItem.company_id == company_id, CIItem.duplicate_of_id.is_(None))
    if canon:
        row = q.filter(CIItem.content_sha256 == content_sha).first()
        if row:
            return row[0]
        for (iid, u) in db.query(CIItem.id, CIItem.url).filter(CIItem.company_id == company_id,
                                                                CIItem.duplicate_of_id.is_(None),
                                                                CIItem.url.isnot(None)).limit(5000):
            if canonical_url(u) == canon:
                return iid
        return None
    row = q.filter(CIItem.content_sha256 == content_sha).first()
    return row[0] if row else None


def finish_batch(db, result: BatchResult, *, status: Optional[str] = None, error_code: Optional[str] = None,
                 clock=utcnow) -> CIBatch:
    b = result.batch
    if error_code:
        result.errors[error_code] = result.errors.get(error_code, 0) + 1
    b.error_codes = result.errors or None
    b.status = status or ("partial" if result.errors and b.collected else ("failed" if b.failed else "succeeded"))
    b.finished_at = clock()
    db.commit()
    logger.info("ci batch %s %s discovered=%d collected=%d duplicates=%d unmatched=%d rejected=%d",
                b.public_id, b.status, b.discovered, b.collected, b.duplicates, b.unmatched, b.rejected)
    return b
