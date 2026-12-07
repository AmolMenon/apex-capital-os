"""Actor input builders and source-specific output adapters.

Inputs: one builder per input_builder name in actors.json. Builders never add proxy, cookie, login or
fingerprinting settings (the governance checks in consumer_intel.apify.policy are applied to every input).

Outputs: Actor schemas differ and are not assumed to be stable, so each adapter reads several candidate
field names (first non-empty wins), converts what it can, and leaves anything it cannot find as None.
Nothing is invented: no default rating, date, author or URL. A record without any text is rejected with a
reason. The raw record is kept (author handles pseudonymised) so a field mapping can be revisited.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

AUTHOR_KEYS = {"username", "ownerusername", "author", "authorname", "username_", "user", "username", "userid",
               "profilename", "reviewername", "name", "ownerid", "authorurl", "profileurl", "authorchannelid",
               "authorthumbnail", "profilepicurl", "ownerprofilepicurl", "email", "phone", "reviewerurl",
               "userprofilelink", "reviewerid", "authorid", "channelid"}


# --------------------------------------------------------------------------- helpers
def pick(d: Any, *paths: str):
    """First non-empty value among dotted paths ("a.b"), or None."""
    for p in paths:
        cur = d
        for part in p.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if cur not in (None, "", [], {}):
            return cur
    return None


def text_of(v) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        v = " ".join(str(x) for x in v if x)
    s = " ".join(str(v).split())
    return s or None


_NUM = re.compile(r"(\d+(?:[.,]\d+)?)")


def rating_of(v) -> tuple[Optional[Decimal], Optional[Decimal]]:
    """(rating, scale). '4.0 out of 5 stars' -> (4.0, 5); 4 -> (4, None) (scale unknown, not assumed)."""
    if v is None or isinstance(v, bool):
        return None, None
    if isinstance(v, (int, float)):
        return Decimal(repr(v)) if isinstance(v, float) else Decimal(v), None
    s = str(v)
    nums = _NUM.findall(s)
    if not nums:
        return None, None
    try:
        r = Decimal(nums[0].replace(",", "."))
        scale = Decimal(nums[1].replace(",", ".")) if len(nums) > 1 and "out of" in s.lower() else None
    except InvalidOperation:
        return None, None
    return r, scale


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                       "dec"], start=1)}


def date_of(v) -> Optional[datetime]:
    """ISO timestamps, epoch seconds/ms and '3 May 2024' / 'May 3, 2024' (e.g. 'Reviewed in India on 3 May 2024').
    Relative text ('2 years ago') is NOT converted: returns None rather than an invented date."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        ts = float(v) / (1000 if v > 1e11 else 1)
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    s = str(v).strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
    except ValueError:
        pass
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", s) or None
    if m and m.group(2)[:3].lower() in _MONTHS:
        try:
            return datetime(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
        except ValueError:
            return None
    m = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})", s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        try:
            return datetime(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
        except ValueError:
            return None
    return None


def redact_raw(obj, pseudo: Callable[[str], str]):
    """Copy of the raw Actor record with author identifiers replaced by a pseudonym."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if re.sub(r"[^a-z]", "", str(k).lower()) in AUTHOR_KEYS and isinstance(v, (str, int)):
                out[k] = pseudo(str(v))
            else:
                out[k] = redact_raw(v, pseudo)
        return out
    if isinstance(obj, list):
        return [redact_raw(v, pseudo) for v in obj]
    return obj


def host(url: Optional[str]) -> str:
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


# --------------------------------------------------------------------------- input builders
def _google_search(p: dict) -> dict:
    return {"queries": "\n".join(p["queries"]), "maxPagesPerQuery": 1, "resultsPerPage": 10,
            "countryCode": (p.get("country") or "").lower() or None, "mobileResults": False, "saveHtml": False,
            "saveHtmlToKeyValueStore": False, "includeUnfilteredResults": False}


def _website_crawler(p: dict) -> dict:
    return {"startUrls": [{"url": p["url"]}], "maxCrawlPages": int(p["max_items"]), "maxCrawlDepth": 2,
            "crawlerType": "cheerio", "saveMarkdown": False, "saveHtml": False}


def _reddit_clearpath(p: dict) -> dict:
    """clearpath/reddit-search-scraper: posts AND comments for one exact query.

    maxResults applies to each content type, so half the record limit each keeps the total within it (Apify's
    maxItems caps the run as well). The query is sent as planned: exact phrases arrive already quoted.
    """
    n = int(p["max_items"])
    return {"query": p["query"], "contentType": "both", "maxResults": max(1, n // 2), "sort": "relevance",
            "timeFilter": "", "requireQueryTerms": True, "exactQuotedWords": True, "autoDiscoverSubreddits": True,
            "maxSubreddits": 5}


def _amazon_reviews(p: dict) -> dict:
    return {"productUrls": [{"url": p["url"]}], "maxReviews": int(p["max_items"])}


def _instagram_posts(p: dict) -> dict:
    return {"directUrls": [p["url"]], "resultsType": "posts", "resultsLimit": int(p["max_items"]), "addParentData": False}


def _instagram_comments(p: dict) -> dict:
    return {"directUrls": list(p["urls"]), "resultsLimit": int(p["max_items"])}


def _youtube_comments(p: dict) -> dict:
    return {"startUrls": [{"url": u} for u in p["urls"]], "maxComments": int(p["max_items"])}


def _google_maps_reviews(p: dict) -> dict:
    return {"startUrls": [{"url": p["url"]}], "maxReviews": int(p["max_items"]), "reviewsSort": "newest"}


INPUT_BUILDERS: dict[str, Callable[[dict], dict]] = {
    "google_search": _google_search, "website_crawler": _website_crawler, "reddit_clearpath": _reddit_clearpath,
    "amazon_reviews": _amazon_reviews, "instagram_posts": _instagram_posts, "instagram_comments": _instagram_comments,
    "youtube_comments": _youtube_comments, "google_maps_reviews": _google_maps_reviews}


# --------------------------------------------------------------------------- output records
@dataclass
class Review:
    platform: str
    item_type: str                       # review | comment | post | reply
    text: Optional[str]
    title: Optional[str] = None
    source_review_id: Optional[str] = None
    review_url: Optional[str] = None
    source_url: Optional[str] = None
    rating: Optional[Decimal] = None
    rating_scale: Optional[Decimal] = None
    review_date: Optional[datetime] = None
    author: Optional[str] = None         # pseudonymised before storage
    thread_id: Optional[str] = None
    parent_id: Optional[str] = None
    raw: dict = field(default_factory=dict)


@dataclass
class Hit:
    """A discovery result (search result, page, post) — not consumer evidence."""
    kind: str                            # search_result | page | post
    url: Optional[str]
    title: Optional[str] = None
    snippet: Optional[str] = None
    query: Optional[str] = None
    position: Optional[int] = None
    extra: dict = field(default_factory=dict)


class Rejected(ValueError):
    pass


def _review(platform: str, item_type: str, d: dict, *, text_paths, title_paths=(), id_paths=(), url_paths=(),
            rating_paths=(), date_paths=(), author_paths=(), source_url=None, thread_paths=(), parent_paths=()):
    text = text_of(pick(d, *text_paths))
    title = text_of(pick(d, *title_paths)) if title_paths else None
    if not text and not title:
        raise Rejected("no_text")
    rating, scale = rating_of(pick(d, *rating_paths)) if rating_paths else (None, None)
    rid = pick(d, *id_paths) if id_paths else None
    url = pick(d, *url_paths) if url_paths else None
    return Review(platform, item_type, text, title, str(rid) if rid is not None else None,
                  url if isinstance(url, str) and url.startswith("http") else None, source_url, rating, scale,
                  date_of(pick(d, *date_paths)) if date_paths else None,
                  text_of(pick(d, *author_paths)) if author_paths else None,
                  text_of(pick(d, *thread_paths)) if thread_paths else None,
                  text_of(pick(d, *parent_paths)) if parent_paths else None, d)


_REDDIT_THREAD_PATH = re.compile(r"^/r/[^/]+/comments/[a-z0-9]+(?:/|$)", re.I)
# Fields that may hold a Reddit link, in order of preference. A post's `url` is often the linked content
# (v.redd.it video, i.redd.it image, an external site), so permalink-style fields are read first.
REDDIT_URL_FIELDS = ("permalink", "threadUrl", "postPermalink", "url", "postUrl", "link")


def reddit_thread_url(v) -> Optional[str]:
    """Canonical https://www.reddit.com/r/<sub>/comments/<id>/... form of a Reddit thread or comment link.

    Accepts absolute links on any reddit.com host and site-relative permalinks ("/r/..."). Anything else
    (v.redd.it, i.redd.it, redd.it short links, external sites, non-thread Reddit pages) returns None.
    """
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    if s.startswith("/r/"):
        s = "https://www.reddit.com" + s
    try:
        parts = urlsplit(s)
    except ValueError:
        return None
    h = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not (h == "reddit.com" or h.endswith(".reddit.com")):
        return None
    if not _REDDIT_THREAD_PATH.match(parts.path):
        return None
    return "https://www.reddit.com" + parts.path


def reddit_canonical_url(d: dict) -> tuple[Optional[str], Optional[str]]:
    """(canonical thread/comment URL, the field it came from); (None, None) if the record has none."""
    for f in REDDIT_URL_FIELDS:
        u = reddit_thread_url(d.get(f)) if isinstance(d, dict) else None
        if u:
            return u, f
    return None, None


def reddit(d: dict, ctx: dict) -> list[Review]:
    kind = str(pick(d, "dataType", "_type", "type", "kind") or "").lower()
    is_comment = "comment" in kind or (pick(d, "parentId", "parent_id") is not None and not pick(d, "title"))
    r = _review("reddit", "comment" if is_comment else "post", d,
                text_paths=("body", "text", "selftext", "comment", "content"),
                title_paths=() if is_comment else ("title",), id_paths=("id", "parsedId", "name"),
                date_paths=("createdAt", "created_utc", "created", "date"),
                author_paths=("username", "author", "authorName"), source_url=ctx.get("source_url"),
                thread_paths=("postId", "parsedPostId", "_post_id", "link_id"), parent_paths=("parentId", "parent_id"))
    # The evidence link is always the Reddit thread or comment, never the media or external page a post
    # links to; with no Reddit link in the record it stays None (the raw record keeps whatever was there).
    r.review_url, _ = reddit_canonical_url(d)
    return [r]


def amazon_reviews(d: dict, ctx: dict) -> list[Review]:
    return [_review("amazon", "review", d,
                    text_paths=("reviewDescription", "reviewText", "text", "body", "content", "review"),
                    title_paths=("reviewTitle", "title"), id_paths=("reviewId", "id"),
                    url_paths=("reviewUrl", "url"), rating_paths=("ratingScore", "rating", "stars", "reviewRating"),
                    date_paths=("date", "reviewDate", "reviewedIn", "publishedAt"),
                    author_paths=("userName", "reviewerName", "author", "username"),
                    source_url=pick(d, "productUrl", "inputUrl") or ctx.get("source_url"))]


def instagram_comments(d: dict, ctx: dict) -> list[Review]:
    return [_review("instagram", "comment", d, text_paths=("text", "comment", "content"), id_paths=("id", "commentId", "pk"),
                    date_paths=("timestamp", "createdAt", "created_at"),
                    author_paths=("ownerUsername", "username", "owner.username"),
                    url_paths=("commentUrl",), source_url=pick(d, "postUrl", "inputUrl", "url") or ctx.get("source_url"),
                    thread_paths=("postId", "postUrl"))]


def youtube_comments(d: dict, ctx: dict) -> list[Review]:
    return [_review("youtube", "comment", d, text_paths=("comment", "text", "content", "textOriginal"),
                    id_paths=("cid", "commentId", "id"), date_paths=("publishedAt", "date", "publishedTimeText"),
                    author_paths=("author", "authorName", "authorText"),
                    source_url=pick(d, "pageUrl", "videoUrl", "inputUrl", "url") or ctx.get("source_url"),
                    thread_paths=("videoId",), parent_paths=("replyToCid", "parentId"))]


def google_maps_reviews(d: dict, ctx: dict) -> list[Review]:
    return [_review("google_maps", "review", d, text_paths=("text", "textTranslated", "reviewText"),
                    id_paths=("reviewId", "id"), url_paths=("reviewUrl", "url"), rating_paths=("stars", "rating"),
                    date_paths=("publishedAtDate", "publishAt", "date"), author_paths=("name", "reviewerName"),
                    source_url=pick(d, "placeUrl", "url") or ctx.get("source_url"))]


REVIEW_ADAPTERS: dict[str, Callable[[dict, dict], list[Review]]] = {
    "reddit": reddit, "amazon_reviews": amazon_reviews, "instagram_comments": instagram_comments,
    "youtube_comments": youtube_comments, "google_maps_reviews": google_maps_reviews}


def google_search(d: dict, ctx: dict) -> list[Hit]:
    q = text_of(pick(d, "searchQuery.term", "query", "searchQuery"))
    results = d.get("organicResults")
    if not isinstance(results, list):
        if pick(d, "url") and pick(d, "title"):
            results = [d]                 # flat one-result-per-item schema
        else:
            raise Rejected("no_results_field")
    hits = []
    for i, r in enumerate(results, 1):
        if isinstance(r, dict) and isinstance(r.get("url"), str):
            hits.append(Hit("search_result", r["url"], text_of(r.get("title")), text_of(r.get("description")), q,
                            r.get("position") if isinstance(r.get("position"), int) else i))
    return hits


def website_pages(d: dict, ctx: dict) -> list[Hit]:
    url = pick(d, "url", "loadedUrl", "crawl.loadedUrl")
    if not isinstance(url, str):
        raise Rejected("no_url")
    text = text_of(pick(d, "text", "markdown"))
    return [Hit("page", url, text_of(pick(d, "metadata.title", "title")),
                text[:500] if text else None, extra={"description": text_of(pick(d, "metadata.description"))})]


def instagram_posts(d: dict, ctx: dict) -> list[Hit]:
    url = pick(d, "url", "postUrl")
    sc = pick(d, "shortCode", "shortcode", "code")
    if not isinstance(url, str) and sc:
        url = f"https://www.instagram.com/p/{sc}/"
    if not isinstance(url, str):
        raise Rejected("no_url")
    return [Hit("post", url, None, text_of(pick(d, "caption", "text")),
                extra={"comments": pick(d, "commentsCount"), "timestamp": pick(d, "timestamp")})]


HIT_ADAPTERS: dict[str, Callable[[dict, dict], list[Hit]]] = {
    "google_search": google_search, "website_pages": website_pages, "instagram_posts": instagram_posts}
