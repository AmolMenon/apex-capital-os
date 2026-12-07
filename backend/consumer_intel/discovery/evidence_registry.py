"""Local, traceable storage for live consumer-evidence collections (outside Git).

A guarded live run (scripts/apify_live_test.py or an equivalent runner) leaves an evidence JSON with the
Actor input, limits, run id, dataset id, charges and every raw record. `register_run_evidence` turns that
into a registered evidence source:

    <store>/collections/<collection_id>/
        source_run_evidence.json   the runner's file, byte for byte
        raw_items.json             every raw Actor record, unchanged (author handles included: local only)
        normalised.json            every record normalised with the current adapter, with URL provenance,
                                   evidence categories and promotional-pattern signals; authors pseudonymised
        manifest.json              collection metadata, counts, checks and a SHA-256 for each file above
    <store>/registry.jsonl         append-only index: one "registered" line per collection, plus a
                                   "manifest_revised" line whenever a manifest is regenerated

Privacy: full source URLs (Reddit slugs often repeat a post title, which can name a person) are kept only
in raw_items.json, normalised.json and the source file. The manifest and the index carry a slug-free
reference per source instead (platform, post id, comment id, community, timestamp and a link that resolves
by id), so they can be shared or logged as general-purpose metadata.

The store defaults to backend/data/consumer_evidence (git-ignored) and can be moved with
APEX_CI_EVIDENCE_DIR. Nothing here writes to the database; the normalised fields mirror ci_review_meta so a
later, separately approved ingestion can load them directly.

Registration is idempotent (same source file -> same collection, no new index line) and refuses a
different file under an existing collection id instead of overwriting evidence.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import pathlib
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from typing import Callable, Optional

from consumer_intel.discovery import adapters as AD
from consumer_intel.discovery import evidence_categories as EC
from consumer_intel.discovery import promo_signals as PS

SCHEMA_VERSION = 1
BACKEND = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_STORE = BACKEND / "data" / "consumer_evidence"
# Reddit Actors whose records the reddit adapter reads (field names differ; the adapter tries each).
REDDIT_ACTORS = ("clearpath/reddit-search-scraper", "trudax/reddit-scraper-lite", "harshmaur/reddit-scraper",
                 "harshmaur/reddit-scraper-pro")
_THREAD_ID = re.compile(r"/comments/([a-z0-9]+)", re.I)
_COMMUNITY = re.compile(r"/r/([^/]+)/", re.I)


class EvidenceError(Exception):
    pass


def store_dir(store: Optional[os.PathLike] = None) -> pathlib.Path:
    return pathlib.Path(store or os.environ.get("APEX_CI_EVIDENCE_DIR") or DEFAULT_STORE)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _pseudonymiser(platform: str) -> Callable[[Optional[str]], Optional[str]]:
    from core.config import settings
    key = hmac.new(settings.CI_AUTHOR_HMAC_KEY.encode(), b"consumer-evidence-store", hashlib.sha256).digest()

    def pseudo(author: Optional[str]) -> Optional[str]:
        if not author or not str(author).strip() or str(author).strip().lower() in ("[deleted]", "deleted"):
            return None
        return "anon:" + hmac.new(key, f"{platform}:{str(author).strip().casefold()}".encode(),
                                  hashlib.sha256).hexdigest()[:16]
    return pseudo


_TZ_SUFFIX = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$", re.I)


def _published(raw_ts, parsed: Optional[datetime]) -> Optional[str]:
    """ISO timestamp; suffixed Z only when the source stated a zone (date_of converts those to UTC)."""
    if parsed is None:
        return None
    known = isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool) or (
        isinstance(raw_ts, str) and bool(_TZ_SUFFIX.search(raw_ts.strip())))
    return parsed.isoformat() + ("Z" if known else "")


_REDDIT_REF = re.compile(r"^https://www\.reddit\.com/r/([^/]+)/comments/([a-z0-9]+)(?:/|$)(?:comment/([a-z0-9]+)/?$)?", re.I)


def reddit_source_ref(url: Optional[str], *, item_type: str, source_review_id: Optional[str] = None,
                      thread_id: Optional[str] = None) -> dict:
    """Slug-free reference to a Reddit post or comment.

    The post slug (and a user-profile community, r/u_<name>) is dropped; the link keeps only the community,
    the post id and, for a comment, the comment id, which Reddit resolves by id.
    """
    canon = AD.reddit_thread_url(url)
    m = _REDDIT_REF.match(canon or "")
    community = m.group(1) if m else None
    post_id = (m.group(2) if m else None) or thread_id
    comment_id = None
    if item_type == "comment":
        comment_id = (source_review_id or "").split("_")[-1] or (m.group(3) if m else None)
    if community and community.lower().startswith("u_"):
        community = None                                   # a user's profile "subreddit" names the user
    link = None
    if post_id:
        base = f"https://www.reddit.com/r/{community}/comments/{post_id}/" if community else \
            f"https://www.reddit.com/comments/{post_id}/"
        link = base + (f"comment/{comment_id}/" if comment_id else "")
    return {"platform": "reddit", "post_id": post_id, "comment_id": comment_id, "community": community,
            "ref_url": link}


def _manifest_sources(records: list[dict]) -> list[dict]:
    return [{"record_key": r["record_key"], "item_type": r["item_type"], "published_at": r["published_at"],
             **reddit_source_ref(r.get("review_url"), item_type=r["item_type"],
                                 source_review_id=r.get("source_review_id"), thread_id=r.get("thread_id"))}
            for r in records]


def manifest_exposed_slugs(manifest: dict, records: list[dict]) -> list[str]:
    """Slug path segments of the records' full URLs that appear anywhere in the manifest (should be [])."""
    text = json.dumps(manifest)
    out = []
    for r in records:
        u = r.get("review_url") or ""
        m = re.match(r"^https://www\.reddit\.com/r/[^/]+/comments/[a-z0-9]+/([^/]+)/", u, re.I)
        if m and m.group(1) != "comment" and m.group(1) in text:
            out.append(m.group(1))
    return out


def _int(v) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def normalise_reddit(raw_items: list[dict], *, actor_id: str, run_id: Optional[str], dataset_id: Optional[str],
                     collection_method: str = "apify_live") -> dict:
    """Normalised records, rejections, URL/timestamp checks, categories and promotional-pattern signals."""
    pseudo = _pseudonymiser("reddit")
    records, rejected, sig_records = [], [], []
    for i, it in enumerate(raw_items):
        try:
            (r,) = AD.reddit(it, {"source_url": None})
        except AD.Rejected as e:
            rejected.append({"raw_index": i, "reason": str(e)})
            continue
        url, url_field = AD.reddit_canonical_url(it)
        raw_url = it.get("url") if isinstance(it.get("url"), str) else None
        m = _THREAD_ID.search(url or "")
        thread = m.group(1) if m else None
        community = AD.text_of(AD.pick(it, "subreddit", "communityName", "parsedCommunityName"))
        if not community and url:
            mc = _COMMUNITY.search(url)
            community = mc.group(1) if mc else None
        author_key = pseudo(r.author)
        key = f"reddit:{r.source_review_id}" if r.source_review_id else f"reddit:raw{i}"
        records.append({
            "record_key": key, "raw_index": i, "platform": "reddit", "item_type": r.item_type,
            "source_review_id": r.source_review_id, "review_url": url, "url_source_field": url_field,
            "content_url": raw_url if raw_url and raw_url != url and not AD.reddit_thread_url(raw_url) else None,
            "thread_id": thread, "parent_id": r.parent_id, "community": community,
            "published_at": _published(AD.pick(it, "createdAt", "created_utc", "created", "date"), r.review_date),
            "published_at_raw": AD.pick(it, "createdAt", "created_utc", "created", "date"),
            "author_key": author_key, "title": r.title, "text": r.text,
            "engagement": {"score": _int(it.get("score")), "comment_count": _int(AD.pick(it, "commentCount", "commentsCount")),
                           "upvote_ratio": it.get("upvoteRatio") if isinstance(it.get("upvoteRatio"), (int, float)) else None,
                           "author_karma": _int(it.get("authorKarma"))},
            "matches_query_terms": it.get("matchesQueryTerms"),
            "actor_id": actor_id, "actor_run_id": run_id, "dataset_id": dataset_id,
            "collection_method": collection_method,
            "verification_status": "unverified" if collection_method == "apify_live" else "synthetic",
        })
        sig_records.append(PS.SignalRecord(key=key, item_type=r.item_type, text=r.text or "", title=r.title,
                                           author_key=author_key, published_at=r.review_date, thread_key=thread,
                                           community=community, author_karma=_int(it.get("authorKarma"))))
    cats = {rec["record_key"]: EC.categorise(rec["text"], rec["title"]) for rec in records}
    promo = PS.assess(sig_records, promotional_content={k for k, c in cats.items() if EC.promotional_content(c)})
    for rec in records:
        p = promo["records"][rec["record_key"]]
        rec["promotion_patterns"] = p
        c = EC.with_promotion(cats[rec["record_key"]], p["attention"])
        rec["categories"] = sorted(c)
        rec["category_cues"] = c
    return {
        "records": records, "rejected": rejected,
        "url_check": {"missing": sum(1 for r in records if not r["review_url"]),
                      "by_source_field": dict(Counter(r["url_source_field"] for r in records if r["url_source_field"])),
                      "content_links_kept_separately": sum(1 for r in records if r["content_url"])},
        "timestamp_check": {"missing": sum(1 for r in records if not r["published_at"])},
        "category_counts": dict(Counter(c for r in records for c in r["categories"])),
        "promotion": {"attention_counts": dict(Counter(r["promotion_patterns"]["attention"] for r in records)),
                      "signals": promo["signals"], "thresholds": promo["thresholds"], "disclaimer": promo["disclaimer"]},
    }


def _code_version() -> dict:
    """Commit of the code that normalised the records, and whether that code had uncommitted changes."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=BACKEND, capture_output=True, text=True, timeout=5).stdout.strip()
    try:
        return {"commit": git("rev-parse", "HEAD") or None,
                "uncommitted_changes": bool(git("status", "--porcelain", "--", "consumer_intel", "scripts"))}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "uncommitted_changes": None}


def _write(path: pathlib.Path, obj) -> str:
    b = (json.dumps(obj, indent=1, ensure_ascii=False, default=str) + "\n").encode()
    path.write_bytes(b)
    return _sha(b)


def register_run_evidence(evidence_path: os.PathLike, *, brand: str, query: Optional[str] = None,
                          store: Optional[os.PathLike] = None, clock=lambda: datetime.now(timezone.utc)) -> dict:
    src = pathlib.Path(evidence_path)
    src_bytes = src.read_bytes()
    ev = json.loads(src_bytes)
    actor_id, run_id, dataset_id = ev.get("actor_id"), ev.get("run_id"), ev.get("dataset_id")
    if actor_id not in REDDIT_ACTORS:
        raise EvidenceError(f"unsupported actor {actor_id!r}; registered Reddit actors: {', '.join(REDDIT_ACTORS)}")
    if not run_id or not dataset_id:
        raise EvidenceError("evidence has no run_id or dataset_id; it cannot be traced to an Apify run")
    if ev.get("status") != "SUCCEEDED" or not isinstance(ev.get("raw_items"), list):
        raise EvidenceError("only a SUCCEEDED run that kept its raw records can be registered")
    raw_items = ev["raw_items"]
    if ev.get("records_retrieved") is not None and ev["records_retrieved"] != len(raw_items):
        raise EvidenceError(f"evidence says {ev['records_retrieved']} records were retrieved but holds {len(raw_items)}")

    root = store_dir(store)
    cid = f"{actor_id.replace('/', '~')}-{run_id}"
    cdir = root / "collections" / cid
    src_sha = _sha(src_bytes)
    if (cdir / "manifest.json").exists():
        existing = json.loads((cdir / "manifest.json").read_text())
        if existing["files"]["source_run_evidence.json"]["sha256"] != src_sha:
            raise EvidenceError(f"collection {cid} is already registered from a different file; refusing to overwrite")
        return existing

    norm = normalise_reddit(raw_items, actor_id=actor_id, run_id=run_id, dataset_id=dataset_id)
    final = ev.get("final_run_reread") or {}
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "source_run_evidence.json").write_bytes(src_bytes)
    files = {"source_run_evidence.json": {"sha256": src_sha, "bytes": len(src_bytes)}}
    for name, obj in (("raw_items.json", raw_items), ("normalised.json", norm)):
        files[name] = {"sha256": _write(cdir / name, obj), "bytes": (cdir / name).stat().st_size}
    manifest = {
        "schema_version": SCHEMA_VERSION, "collection_id": cid, "platform": "reddit", "brand": brand,
        "query": query if query is not None else (ev.get("input") or {}).get("query"),
        "actor_id": actor_id, "actor_run_id": run_id, "dataset_id": dataset_id,
        "collection_method": "apify_live", "verification_status": "unverified",
        "run": {"status": ev.get("status"), "status_message": final.get("status_message") or ev.get("status_message"),
                "started_at": final.get("started_at") or ev.get("started_at"), "finished_at": final.get("finished_at"),
                "run_time_secs": ev.get("run_time_secs"), "input": ev.get("input"), "limits": ev.get("limits"),
                "run_options_on_platform": ev.get("run_options_on_platform"),
                "platform_usage_billing_model": final.get("platform_usage_billing_model") or ev.get("platform_usage_billing_model")},
        "charges": {"usage_total_usd": final.get("usage_total_usd", ev.get("usage_total_usd")),
                    "charged_event_counts": final.get("charged_event_counts") or ev.get("charged_event_counts"),
                    "source": "final_run_reread" if final else "in_run"},
        "counts": {"raw": len(raw_items), "normalised": len(norm["records"]), "rejected": len(norm["rejected"]),
                   "by_item_type": dict(Counter(r["item_type"] for r in norm["records"]))},
        "url_check": norm["url_check"], "timestamp_check": norm["timestamp_check"],
        "category_counts": norm["category_counts"], "promotion_attention": norm["promotion"]["attention_counts"],
        "promotion_disclaimer": norm["promotion"]["disclaimer"],
        "sources": _manifest_sources(norm["records"]),
        "privacy": {"source_references": "slug-free; full URLs only in normalised.json and raw_items.json"},
        "files": files, "code_version": _code_version(), "registered_at": clock().isoformat(),
        "source_file_name": src.name,
    }
    m_sha = _write(cdir / "manifest.json", manifest)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "registry.jsonl").open("a") as f:
        f.write(json.dumps({"event": "registered", "collection_id": cid, "registered_at": manifest["registered_at"],
                            "platform": "reddit",
                            "brand": brand, "query": manifest["query"], "actor_id": actor_id, "actor_run_id": run_id,
                            "dataset_id": dataset_id, "records": len(norm["records"]),
                            "path": f"collections/{cid}", "manifest_sha256": m_sha}) + "\n")
    return manifest


def registry_lines(store: Optional[os.PathLike] = None) -> list[dict]:
    p = store_dir(store) / "registry.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def registry_entries(store: Optional[os.PathLike] = None) -> list[dict]:
    """One entry per registered collection (lines without an event are registrations from schema v1)."""
    return [e for e in registry_lines(store) if e.get("event", "registered") == "registered"]


def verify_collection(collection_id: str, store: Optional[os.PathLike] = None) -> dict:
    """Recompute every stored file's SHA-256 and compare with the manifest and the latest index line."""
    root = store_dir(store)
    cdir = root / "collections" / collection_id
    mbytes = (cdir / "manifest.json").read_bytes()
    m = json.loads(mbytes)
    files = {n: _sha((cdir / n).read_bytes()) == f["sha256"] for n, f in m["files"].items()}
    lines = [e for e in registry_lines(root) if e["collection_id"] == collection_id]
    return {"files": files, "manifest_matches_index": bool(lines) and lines[-1]["manifest_sha256"] == _sha(mbytes),
            "registrations": sum(1 for e in lines if e.get("event", "registered") == "registered"),
            "ok": all(files.values()) and bool(lines) and lines[-1]["manifest_sha256"] == _sha(mbytes)}


def revise_manifest_privacy(collection_id: str, store: Optional[os.PathLike] = None,
                            clock=lambda: datetime.now(timezone.utc)) -> dict:
    """Replace full source URLs in an existing manifest with slug-free references.

    Reads normalised.json, never rewrites it, the raw records or the source file, and refuses if any of
    their hashes no longer matches the manifest. Appends a "manifest_revised" index line (not a second
    registration). A manifest that already exposes no slug is left as it is.
    """
    root = store_dir(store)
    cdir = root / "collections" / collection_id
    m = json.loads((cdir / "manifest.json").read_text())
    for n, f in m["files"].items():
        if _sha((cdir / n).read_bytes()) != f["sha256"]:
            raise EvidenceError(f"{collection_id}/{n} no longer matches its recorded hash; refusing to revise")
    records = json.loads((cdir / "normalised.json").read_text())["records"]
    if not manifest_exposed_slugs(m, records) and all("ref_url" in s for s in m.get("sources", [])):
        return m
    prev_sha = _sha((cdir / "manifest.json").read_bytes())
    m["sources"] = _manifest_sources(records)
    m["privacy"] = {"source_references": "slug-free; full URLs only in normalised.json and raw_items.json",
                    "revised_at": clock().isoformat(), "revised_by_code": _code_version(),
                    "previous_manifest_sha256": prev_sha}
    if manifest_exposed_slugs(m, records):
        raise EvidenceError("revised manifest still exposes a URL slug")
    new_sha = _write(cdir / "manifest.json", m)
    with (root / "registry.jsonl").open("a") as f:
        f.write(json.dumps({"event": "manifest_revised", "collection_id": collection_id,
                            "revised_at": m["privacy"]["revised_at"], "reason": "slug-free source references",
                            "previous_manifest_sha256": prev_sha, "manifest_sha256": new_sha}) + "\n")
    return m
