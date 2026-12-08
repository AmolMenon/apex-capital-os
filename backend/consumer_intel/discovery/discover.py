"""Stage 1 (discovery) and stage 2 (source selection / collection planning). Pure functions.

Discovery turns analyst inputs plus discovery hits (Google search results, official-website pages,
public Instagram posts) into: aliases, official site, product pages, products, public social profiles,
marketplace listings, Reddit threads, YouTube videos, review sites and competitor candidates. Everything
found is labelled with how it was found; analyst-given products and competitors are 'confirmed',
anything inferred from search results is 'suggested'.

Planning picks only the sources relevant to the category, within the run's limits, and records each
source that cannot be collected with the reason and a distinct outcome (blocked_policy, not_found, inaccessible
or unsupported; see coverage.py), so coverage gaps are visible rather than silent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from consumer_intel import collection_policy as CP
from consumer_intel.discovery.adapters import Hit, host
from consumer_intel.discovery.config import ActorSpec, Limits

MARKETPLACES = {"amazon": ("amazon.in", "amazon.com", "amazon.co.uk", "amazon.ae"), "flipkart": ("flipkart.com",),
                "nykaa": ("nykaa.com",), "myntra": ("myntra.com",), "bigbasket": ("bigbasket.com",),
                "blinkit": ("blinkit.com",), "zepto": ("zeptonow.com", "zepto.com"), "firstcry": ("firstcry.com",),
                "tata1mg": ("1mg.com",), "jiomart": ("jiomart.com",), "purplle": ("purplle.com",),
                "swiggy_instamart": ("swiggy.com",)}
SOCIAL = {"instagram": ("instagram.com",), "facebook": ("facebook.com", "fb.com"), "youtube": ("youtube.com",),
          "x": ("x.com", "twitter.com"), "linkedin": ("linkedin.com",), "pinterest": ("pinterest.com", "pinterest.in")}
REVIEW_SITES = {"trustpilot": ("trustpilot.com",), "mouthshut": ("mouthshut.com",), "google_maps": ("maps.google.com",)}
MARKETPLACE_TLD = {"IN": "amazon.in", "US": "amazon.com", "GB": "amazon.co.uk", "UK": "amazon.co.uk", "AE": "amazon.ae"}
OFFLINE_CATEGORIES = {"restaurant", "cafe", "qsr", "retail", "salon", "clinic", "offline_retail"}
ASIN = re.compile(r"/(?:dp|gp/product|product-reviews)/([A-Z0-9]{10})(?:[/?]|$)")
PRODUCT_PATH = re.compile(r"/(products?|shop|collections/[^/]+/products|p)/[^/]+", re.I)
SOCIAL_SKIP = ("/p/", "/reel/", "/reels/", "/explore/", "/stories/", "/tv/", "/watch", "/shorts/", "/hashtag/",
               "/status/", "/posts/", "/videos/", "/search")


def _on(h: str, domains) -> bool:
    return any(h == d or h.endswith("." + d) for d in domains)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def aliases(brand: str) -> list[str]:
    """Spelling variants (generated, not discovered): as written, spaced/unspaced, hyphenated, '&'/'and'."""
    b = " ".join(brand.split())
    out = {b, b.lower(), b.replace(" ", ""), b.replace(" ", "-"), b.replace("&", "and"), b.replace(" and ", " & ")}
    return sorted({a for a in out if a})


_CORP_WORDS = {"co", "company", "inc", "ltd", "limited", "pvt", "private", "llp", "llc", "the", "official", "india"}
# what may follow the brand's core name in its own domain (brightleafoats, brightleafindia, brightleafstore, ...)
_SITE_SUFFIXES = ("", "s", "co", "india", "in", "official", "store", "shop", "foods", "food", "hq", "online")


def site_match(brand: str, hostname: str, extra_words: tuple = ()) -> Optional[int]:
    """How well a host's domain label matches the brand: 0 = exact, 1 = core name plus a usual suffix, None = no
    match. 'brightleafoatco-discounts.example' does not match 'Brightleaf Oat Co': a reseller or look-alike domain
    that merely contains the brand name is never proposed as the official site. `extra_words` (single words from
    the deal's products and category, e.g. 'coffee') are accepted as suffixes too: 'sleepyowlcoffee.com'."""
    parts = hostname.lower().removeprefix("www.").split(".")
    if len(parts) < 2:
        return None
    label = slug(parts[0])
    full = slug(brand)
    core = slug(" ".join(w for w in re.split(r"[\s&-]+", brand.lower()) if w and w not in _CORP_WORDS)) or full
    if label in (full, core):
        return 0
    allowed = set(_SITE_SUFFIXES) | {w for x in extra_words for w in (slug(x), slug(x) + "s") if w}
    for base in {full, core}:
        if len(base) >= 3 and label.startswith(base) and label[len(base):] in allowed:
            return 1
    return None


def canonical(url: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme or "https", (p.hostname or "").lower(), p.path.rstrip("/"), "", ""))


@dataclass
class Discovered:
    brand: str
    aliases: list[str]
    official_site: Optional[str]
    official_site_basis: str
    product_pages: list[dict] = field(default_factory=list)
    products: list[dict] = field(default_factory=list)
    social_profiles: list[dict] = field(default_factory=list)
    marketplace_listings: list[dict] = field(default_factory=list)
    reddit_threads: list[dict] = field(default_factory=list)
    youtube_videos: list[dict] = field(default_factory=list)
    review_sites: list[dict] = field(default_factory=list)
    instagram_posts: list[dict] = field(default_factory=list)
    competitors: list[dict] = field(default_factory=list)
    search_terms: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def search_queries(brand: str, products: list[str], competitors: list[str], geography: Optional[str]) -> list[str]:
    mkt = MARKETPLACE_TLD.get((geography or "").upper(), "amazon.in")
    qs = [f"\"{brand}\" reviews", f"{brand} reddit", f"{brand} {mkt}", f"{brand} instagram",
          f"{brand} review youtube", f"{brand} vs", f"{brand} alternatives"]
    qs += [f"\"{brand} {p}\" review" for p in products[:2]]
    qs += [f"{c} {mkt}" for c in competitors[:2]]
    seen, out = set(), []
    for q in qs:
        if q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out[:10]


def discover(inputs: dict, hits: list[Hit]) -> Discovered:
    brand = inputs["brand"].strip()
    bslug = slug(brand)
    website = (inputs.get("website") or "").strip() or None
    competitors_in = [c.strip() for c in inputs.get("competitors") or [] if c and c.strip()]
    d = Discovered(brand, aliases(brand), None, "not_found")
    if website:
        d.official_site, d.official_site_basis = canonical(website if "//" in website else "https://" + website), "analyst_input"
    seen = set()
    platform_hosts = [x for v in (*MARKETPLACES.values(), *SOCIAL.values(), *REVIEW_SITES.values()) for x in v] + \
        ["reddit.com", "youtu.be", "wikipedia.org", "google.com"]
    site_candidates = []
    site_words = tuple({w for x in [*(inputs.get("products") or []), inputs.get("category") or ""]
                        for w in re.split(r"[\s&/_-]+", str(x)) if len(w) >= 3})
    for rank, h in enumerate(hits):
        if not h.url:
            continue
        hh = host(h.url)
        if not d.official_site and h.kind == "search_result" and not _on(hh, platform_hosts):
            fit = site_match(brand, hh, site_words)
            if fit is not None:
                site_candidates.append((fit, rank, canonical(h.url).split("/", 3)[0] + "//" + hh))
        key = canonical(h.url)
        if key in seen:
            continue
        seen.add(key)
        _classify(d, h, hh, bslug, competitors_in)
    if not d.official_site and site_candidates:
        # the closest name match wins, then search rank; still only a suggestion for the analyst to confirm
        d.official_site, d.official_site_basis = min(site_candidates)[2], "search_result"
    site_host = host(d.official_site) if d.official_site else None
    for h in hits:
        if h.kind == "page" and site_host and host(h.url) == site_host and PRODUCT_PATH.search(urlsplit(h.url).path):
            if not any(p["url"] == h.url for p in d.product_pages):
                d.product_pages.append({"url": h.url, "title": h.title, "basis": "official_website_crawl"})
    d.product_pages = d.product_pages[:20]
    names = []
    for p in inputs.get("products") or []:
        if p and p.strip():
            names.append({"name": p.strip(), "basis": "analyst_input", "status": "confirmed"})
    for p in d.product_pages:
        t = _product_name(p.get("title"), brand)
        if t and not any(slug(t) == slug(n["name"]) for n in names):
            names.append({"name": t, "basis": "official_website_crawl", "status": "suggested", "url": p["url"]})
    d.products = names[:15]
    for c in competitors_in:
        d.competitors.append({"name": c, "basis": "analyst_input", "status": "confirmed"})
    for h in hits:
        for cand in _vs_candidates(h, brand):
            if slug(cand) != bslug and not any(slug(cand) == slug(c["name"]) for c in d.competitors):
                d.competitors.append({"name": cand, "basis": f"search result: {h.title or h.url}"[:200],
                                      "status": "suggested", "url": h.url})
    d.competitors = d.competitors[:8]
    d.search_terms = sorted({brand, *d.aliases, *[p["name"] for p in d.products if p["status"] == "confirmed"]})
    return d


def _classify(d: Discovered, h: Hit, hh: str, bslug: str, competitors: list[str]) -> None:
    path = urlsplit(h.url).path
    text = f"{h.title or ''} {h.snippet or ''} {h.query or ''}"
    comp = next((c for c in competitors if slug(c) and (slug(c) in slug(h.query or "") or slug(c) in slug(h.title or ""))
                 and bslug not in slug(h.title or "")), None)
    for name, domains in MARKETPLACES.items():
        if _on(hh, domains):
            m = ASIN.search(path) if name == "amazon" else None
            if name == "amazon" and not m:
                return
            is_listing = name != "amazon" and ("/p/" in path or "/product/" in path or "/pd/" in path or "/prn/" in path)
            if name == "amazon" or is_listing:
                url = f"https://{hh}/dp/{m.group(1)}" if m else canonical(h.url)
                if not any(x["url"] == url for x in d.marketplace_listings):
                    owner = "competitor" if comp else ("brand" if bslug in slug(text) else "unknown")
                    d.marketplace_listings.append({"marketplace": name, "url": url, "title": h.title,
                                                   "owner": owner, "competitor": comp, "asin": m.group(1) if m else None,
                                                   "basis": f"search: {h.query}" if h.query else "search"})
            return
    if _on(hh, ("reddit.com",)) and "/comments/" in path:
        d.reddit_threads.append({"url": canonical(h.url), "title": h.title, "basis": f"search: {h.query}"})
        return
    if (_on(hh, ("youtube.com",)) and path.startswith("/watch")) or hh == "youtu.be":
        if bslug in slug(text):
            d.youtube_videos.append({"url": h.url, "title": h.title, "basis": f"search: {h.query}"})
        return
    if h.kind == "post" and _on(hh, ("instagram.com",)):
        d.instagram_posts.append({"url": h.url, "caption": h.snippet, "basis": "brand profile posts"})
        return
    for name, domains in SOCIAL.items():
        if _on(hh, domains) and not any(s in path for s in SOCIAL_SKIP):
            handle = path.strip("/").split("/")[0] if path.strip("/") else ""
            if handle and bslug and (bslug in slug(handle) or slug(handle) in bslug):
                url = canonical(h.url)
                if not any(x["url"] == url for x in d.social_profiles):
                    d.social_profiles.append({"platform": name, "url": url, "handle": handle,
                                              "basis": f"search: {h.query}", "status": "suggested"})
            return
    for name, domains in REVIEW_SITES.items():
        if _on(hh, domains) or (name == "google_maps" and _on(hh, ("google.com",)) and path.startswith("/maps")):
            d.review_sites.append({"site": name, "url": h.url, "title": h.title})
            return


def _product_name(title: Optional[str], brand: str) -> Optional[str]:
    if not title:
        return None
    t = re.split(r"\s[|–—-]\s", title)[0].strip()
    t = re.sub(rf"^{re.escape(brand)}\s*", "", t, flags=re.I).strip(" :|-")
    return t[:120] if 2 < len(t) <= 120 else None


_VS = re.compile(r"\b{b}\b\s+(?:vs\.?|versus)\s+([A-Z][\w&'.-]*(?:\s+[A-Z][\w&'.-]*){0,2})|"
                 r"([A-Z][\w&'.-]*(?:\s+[A-Z][\w&'.-]*){0,2})\s+(?:vs\.?|versus)\s+\b{b}\b")


def _vs_candidates(h: Hit, brand: str) -> list[str]:
    if not h.title:
        return []
    rx = re.compile(_VS.pattern.replace("{b}", re.escape(brand)), re.I)
    out = []
    for m in rx.finditer(h.title):
        c = (m.group(1) or m.group(2) or "").strip(" .:-")
        if c and c.lower() not in ("which", "the", "review", "reviews", "best"):
            out.append(c)
    return out


# --------------------------------------------------------------------------- planning
@dataclass
class PlannedJob:
    source_kind: str            # actor key or an unsupported source name
    platform: str
    target: Optional[str]
    params: dict
    require_match: bool
    competitor: Optional[str] = None
    query: Optional[str] = None
    unavailable_reason: Optional[str] = None
    depends_on: Optional[str] = None     # 'instagram_posts': comments are planned after posts are found
    # Why the job cannot run (see coverage.JOB_STATUSES): blocked_policy | not_found | inaccessible |
    # unsupported | skipped. None with an unavailable_reason means unsupported (no collector in Apex).
    outcome: Optional[str] = None

    @property
    def blocked_status(self) -> Optional[str]:
        if not self.unavailable_reason:
            return None
        return self.outcome or "unsupported"


def plan(d: Discovered, inputs: dict, registry: dict[str, ActorSpec], unsupported: dict[str, str],
         lim: Limits) -> list[PlannedJob]:
    jobs: list[PlannedJob] = []
    n = lim.max_records_per_actor
    category = (inputs.get("category") or "").lower().replace(" ", "_")

    def actor_ok(key: str) -> Optional[str]:
        a = registry.get(key)
        if a is None:
            return f"no Actor configured for {key}"
        if not a.enabled:
            return f"Actor for {key} is disabled in the registry"
        return None

    brand = d.brand
    queries = [f"\"{brand}\""] + [f"\"{brand}\" {p['name']}" for p in d.products if p["status"] == "confirmed"]
    for q in queries[:lim.max_reddit_queries]:
        jobs.append(PlannedJob("reddit", "reddit", brand, {"query": q, "max_items": n}, True, query=q,
                               unavailable_reason=actor_ok("reddit")))
    brand_listings = [x for x in d.marketplace_listings if x["owner"] != "competitor"]
    comp_listings = [x for x in d.marketplace_listings if x["owner"] == "competitor"]
    for x in brand_listings:
        if x["marketplace"] != "amazon":
            jobs.append(PlannedJob(x["marketplace"], x["marketplace"], x["url"], {}, False,
                                   unavailable_reason=unsupported.get(x["marketplace"],
                                                                      f"no Actor configured for {x['marketplace']}")))
    for x in [x for x in brand_listings if x["marketplace"] == "amazon"][:lim.max_listings_per_brand]:
        jobs.append(PlannedJob("amazon_reviews", "amazon", x.get("title") or x["url"], {"url": x["url"], "max_items": n},
                               False, unavailable_reason=actor_ok("amazon_reviews")))
    seen_comp = set()
    for x in comp_listings:
        if x["marketplace"] == "amazon" and x["competitor"] not in seen_comp and len(seen_comp) < lim.max_competitors:
            seen_comp.add(x["competitor"])
            jobs.append(PlannedJob("amazon_reviews", "amazon", x.get("title") or x["url"], {"url": x["url"], "max_items": n},
                                   False, competitor=x["competitor"], unavailable_reason=actor_ok("amazon_reviews")))
    for c in d.competitors:
        if c["status"] == "confirmed" and c["name"] not in seen_comp:
            jobs.append(PlannedJob("amazon_reviews", "amazon", c["name"], {}, False, competitor=c["name"],
                                   unavailable_reason="no Amazon listing discovered for this competitor",
                                   outcome="not_found"))
    ig = next((p for p in d.social_profiles if p["platform"] == "instagram"), None)
    if ig:
        jobs.append(PlannedJob("instagram_comments", "instagram", ig["url"], {"max_items": n}, False,
                               unavailable_reason=actor_ok("instagram_posts") or actor_ok("instagram_comments"),
                               depends_on="instagram_posts"))
    else:
        jobs.append(PlannedJob("instagram_comments", "instagram", None, {}, False,
                               unavailable_reason="no public Instagram profile discovered for the brand",
                               outcome="not_found"))
    jobs.append(PlannedJob("instagram_ads", "instagram", None, {}, False,
                           unavailable_reason=CP.SOURCE_LIMITATIONS["instagram_ads"], outcome="inaccessible"))
    vids = d.youtube_videos[:lim.max_videos]
    if vids:
        jobs.append(PlannedJob("youtube_comments", "youtube", ", ".join(v.get("title") or v["url"] for v in vids)[:300],
                               {"urls": [v["url"] for v in vids], "max_items": n}, False,
                               unavailable_reason=actor_ok("youtube_comments")))
    maps = [r for r in d.review_sites if r["site"] == "google_maps"]
    if category in OFFLINE_CATEGORIES and maps:
        jobs.append(PlannedJob("google_maps_reviews", "google_maps", maps[0]["url"], {"url": maps[0]["url"], "max_items": n},
                               False, unavailable_reason=actor_ok("google_maps_reviews")))
    for r in d.review_sites:
        if r["site"] in ("trustpilot", "mouthshut"):
            jobs.append(PlannedJob(r["site"], r["site"], r["url"], {}, False,
                                   unavailable_reason=f"no Actor configured for {r['site']}"))
    jobs.append(PlannedJob("brand_website_reviews", "website", d.official_site, {}, False,
                           unavailable_reason=unsupported.get("brand_website_reviews", "no adapter")))
    # The collection policy has the last word: a source outside it is never runnable, whatever is configured.
    for j in jobs:
        why = CP.planning_refusal(j.source_kind, j.platform)
        if why and j.source_kind not in CP.SOURCE_LIMITATIONS:
            j.unavailable_reason, j.outcome = why, "blocked_policy"
    runnable = [j for j in jobs if not j.unavailable_reason]
    if len(runnable) > lim.max_collection_jobs:
        for j in runnable[lim.max_collection_jobs:]:
            j.unavailable_reason = f"skipped: run limit of {lim.max_collection_jobs} collection jobs reached"
            j.outcome = "skipped"
    return jobs
