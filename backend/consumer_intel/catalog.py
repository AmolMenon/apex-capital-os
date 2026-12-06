"""Source catalog: every discovery/collection source Apex can use, with an honest
capability manifest, and every platform it cannot cover, with the reason.

Capability evidence levels (never inflated):
  documented          the provider documents it; NOT verified by Apex
  synthetic_verified  Apex's connector is tested against a synthetic mock of the
                      documented format (proves our code, not the live platform)
  live_verified       verified against the live platform (none yet: live collection
                      has not been approved)
  unsupported         not available through this source
  unverified          claimed by third parties only; treat as unknown

Post-level support never implies comment support: each capability is declared on its own.
Free access only: every source below is free to use; sources that need payment are gaps.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

CAPABILITIES = ("posts", "comments", "replies", "history")


@dataclass(frozen=True)
class Capability:
    support: str            # yes | partial | no
    evidence: str           # documented | synthetic_verified | live_verified | unsupported | unverified
    note: str = ""


@dataclass(frozen=True)
class SourceDef:
    id: str
    name: str
    platforms: tuple[str, ...]
    access: str                                   # official_api | rss | email | manual_import | allowlisted_web | owned_oauth
    automated: bool                               # can run unattended once approved
    ingestion: tuple[str, ...]                    # api | rss | email | import | crawl | render
    capabilities: dict[str, Capability]
    requires: tuple[str, ...]                     # activation prerequisites
    api_hosts: tuple[str, ...] = ()               # official hosts the fetcher may reach (live only)
    limitations: tuple[str, ...] = ()
    discovery_only: bool = False                  # finds links/mentions; not full conversations
    manual_fallback: Optional[str] = None
    extra: dict = field(default_factory=dict)


def C(support, evidence, note=""):
    return Capability(support, evidence, note)


S = "synthetic_verified"
D = "documented"
U = "unsupported"
UV = "unverified"

SOURCES: dict[str, SourceDef] = {s.id: s for s in [
    SourceDef(
        "youtube_data_api", "YouTube Data API v3", ("youtube",), "official_api", True, ("api",),
        {"posts": C("yes", S, "channel uploads / explicit video ids (search costs 100 quota units)"),
         "comments": C("yes", S, "commentThreads.list"),
         "replies": C("yes", S, "comments.list?parentId when a thread has more replies than returned"),
         "history": C("partial", D, "public comments on the videos selected (bounded by max_videos and the "
                                    "quota budget)")},
        ("free_api_key", "legal_basis_review"), ("www.googleapis.com",),
        ("Default quota 10,000 units/day (documented by Google; verify for the project).",
         "Deleted or hidden comments are not returned.",
         "YouTube API Services terms impose data refresh/deletion obligations; review before activation.")),
    SourceDef(
        "reddit_data_api", "Reddit Data API (OAuth)", ("reddit",), "official_api", True, ("api",),
        {"posts": C("yes", S),
         "comments": C("partial", S, "the comment tree returned by one request per post (limit 500, depth 10); "
                                     "collapsed 'more' branches are NOT fetched and are reported as a gap"),
         "replies": C("partial", S, "nested replies present in that tree only; collapsed replies ('more' stubs) "
                                    "are NOT fetched and are reported as collapsed_replies_not_fetched"),
         "history": C("partial", D, "listings capped (~1,000 items); no complete archive")},
        ("reddit_commercial_or_research_approval", "oauth_app", "legal_basis_review"),
        ("www.reddit.com", "oauth.reddit.com"),
        ("Commercial use requires Reddit's approval; free terms are not guaranteed. NOT activatable until "
         "Reddit grants access in writing.",
         "Unauthenticated .json endpoints are not used.")),
    SourceDef(
        "bluesky_public_api", "Bluesky AT Protocol public API", ("bluesky",), "official_api", True, ("api",),
        {"posts": C("yes", S, "app.bsky.feed.searchPosts"),
         "comments": C("partial", S, "getPostThread replies as returned; blocked/not-found replies reported"),
         "replies": C("partial", S, "nested replies up to thread depth 10"),
         "history": C("partial", D, "search depth limited")},
        ("legal_basis_review",), ("public.api.bsky.app",),
        ("Low reach for Indian consumer brands.",)),
    SourceDef(
        "mastodon_api", "Mastodon public API (per instance)", ("mastodon",), "official_api", True, ("api",),
        {"posts": C("partial", S, "latest 40 statuses per hashtag per run (no pagination)"),
         "comments": C("partial", S, "status context as known to the configured instance; replies held only on "
                                     "other federated servers may be missing"),
         "replies": C("partial", S, "context descendants known to the configured instance (federation-limited)"),
         "history": C("partial", D, "recent hashtag timeline only")},
        ("legal_basis_review", "instance_rules_review"), (),
        ("Each instance has its own rules and rate limits; instance hosts must be allowlisted.",
         "Low reach for Indian consumer brands.")),
    SourceDef(
        "hackernews_api", "Hacker News (Algolia HN Search API)", ("hackernews",), "official_api", True, ("api",),
        {"posts": C("yes", S, "stories matching a query"),
         "comments": C("partial", S, "only comments whose own text matches a query; full story threads are NOT "
                                     "fetched"),
         "replies": C("partial", S, "only matching replies (parent ids preserved); the rest of the thread is not "
                                    "collected"),
         "history": C("partial", D, "search_by_date, bounded by max_pages x 100 hits")},
        ("legal_basis_review",), ("hn.algolia.com",), ("Low reach for consumer brands.",)),
    SourceDef(
        "apple_app_store_reviews", "Apple App Store customer-reviews feed", ("app_store",), "rss", True, ("rss",),
        {"posts": C("no", U), "comments": C("yes", S, "customer reviews"), "replies": C("no", U),
         "history": C("partial", D, "most recent reviews only (paged, limited depth)")},
        ("legal_basis_review", "feed_terms_review"), ("itunes.apple.com",),
        ("Feed terms must be verified before activation.",)),
    SourceDef(
        "meta_graph_owned", "Meta Graph API (company-authorised Instagram/Facebook accounts)",
        ("instagram", "facebook"), "owned_oauth", True, ("api",),
        {"posts": C("yes", S, "the company's own media/posts"), "comments": C("yes", S, "on the company's own media"),
         "replies": C("yes", S, "replies returned with each comment"),
         "history": C("partial", D, "authorised account only, bounded by max_pages per listing")},
        ("company_oauth_token", "meta_app_review", "legal_basis_review"), ("graph.facebook.com",),
        ("Owned channels only; third-party Instagram/Facebook content is a coverage gap.",)),
    SourceDef(
        "google_business_profile_owned", "Google Business Profile API (company-authorised)", ("google_reviews",),
        "owned_oauth", True, ("api",),
        {"posts": C("no", U), "comments": C("yes", S, "reviews on the company's own locations"),
         "replies": C("yes", S, "owner replies"), "history": C("partial", D, "bounded by max_pages")},
        ("company_oauth_token", "google_api_access_approval", "legal_basis_review"), ("mybusiness.googleapis.com",),
        ("Owned locations only.",)),
    SourceDef(
        "google_play_developer_owned", "Google Play Developer API (company-authorised apps)", ("google_play",),
        "owned_oauth", True, ("api",),
        {"posts": C("no", U), "comments": C("yes", S, "reviews"), "replies": C("yes", S, "developer replies"),
         "history": C("partial", D, "recent reviews only (documented window)")},
        ("company_oauth_token", "legal_basis_review"), ("androidpublisher.googleapis.com",),
        ("Owned apps only.",)),
    SourceDef(
        "google_alerts", "Google Alerts", ("web", "news", "blogs"), "rss", True, ("rss", "email"),
        {"posts": C("partial", S, "links and snippets of new pages/news matching the alert"), "comments": C("no", U),
         "replies": C("no", U), "history": C("no", U, "new results only; no backfill")},
        ("alert_created_by_operator", "legal_basis_review"), ("www.google.com",),
        ("Discovery only: titles, snippets and links, not conversations.",
         "RSS delivery documented by third-party guides; confirm in the account.",
         "Email format parsed from synthetic fixtures; validate against a real alert email at activation."),
        discovery_only=True, manual_fallback="email (.eml) upload or manual import"),
    SourceDef(
        "talkwalker_alerts", "Talkwalker Alerts (free)", ("web", "news", "blogs", "forums", "x"), "rss", True,
        ("rss", "email"),
        {"posts": C("partial", S, "links and snippets of matching mentions"), "comments": C("no", U),
         "replies": C("no", U), "history": C("no", U, "new results only")},
        ("alert_created_by_operator", "legal_basis_review"), (),
        ("Discovery only. Source coverage is the vendor's and is not independently verifiable.",
         "Feed host is the per-alert URL the operator copies from the Talkwalker 'Manage' tab; it must be "
         "registered on the subscription before activation."),
        discovery_only=True, manual_fallback="email (.eml) upload"),
    SourceDef(
        "f5bot", "F5Bot (free email alerts)", ("reddit", "hackernews", "lobsters"), "email", False, ("email",),
        {"posts": C("partial", S, "link and snippet of matching posts"),
         "comments": C("partial", S, "link and snippet of matching comments (no thread)"),
         "replies": C("no", U, "no thread context"), "history": C("no", U, "new mentions only")},
        ("alert_created_by_operator", "mailbox_or_manual_upload", "legal_basis_review"), (),
        ("Free tier is email-only; RSS/JSON appear to be paid and are not used.",
         "No completeness guarantee (vendor disclaimer).",
         "Email format parsed from synthetic fixtures; validate against a real F5Bot email at activation."),
        discovery_only=True, manual_fallback="email (.eml) upload"),
    SourceDef(
        "social_searcher", "Social Searcher", ("web", "reddit", "youtube", "other"), "manual_import", False,
        ("import", "email"),
        {"posts": C("partial", UV, "free-plan features could not be verified"), "comments": C("no", UV),
         "replies": C("no", UV), "history": C("no", UV)},
        ("operator_export_or_alert_email", "legal_basis_review"), (),
        ("Free API access and limits are unverified; no automated connector is built. Use exports (if the free "
         "plan allows) or alert emails.",),
        discovery_only=True, manual_fallback="CSV/JSON export import or email upload"),
    SourceDef(
        "rss_feed", "Generic RSS/Atom feed", ("web", "blogs", "forums"), "rss", True, ("rss",),
        {"posts": C("partial", S, "feed entries stored as link + summary items"),
         "comments": C("no", U, "comment feeds are not parsed as comments"),
         "replies": C("no", U), "history": C("partial", D, "whatever the feed retains")},
        ("feed_host_allowlisted", "legal_basis_review"), (),
        ("The feed host must be an approved allowlist entry.",)),
    SourceDef(
        "allowlisted_web", "Allow-listed website or forum (Scrapy; Playwright for JS pages)",
        ("web", "forums", "brand_site"), "allowlisted_web", True, ("crawl", "render"),
        {"posts": C("yes", S, "per approved extraction config"),
         "comments": C("partial", S, "only where rendered in public HTML and configured"),
         "replies": C("no", U, "one level of comments per item; nested replies are not extracted"),
         "history": C("partial", D, "site-dependent; bounded by max_pages")},
        ("allowlist_approval_terms_and_robots_reviewed",), (),
        ("robots.txt obeyed; crawl-delay honoured; no cookies, logins, proxies or evasion.",)),
    SourceDef(
        "apify_actor", "Apify Actor (approved free Actors only; permitted sources only)",
        ("youtube", "web", "forums", "rss"), "apify", True, ("apify",),
        {"posts": C("partial", S, "per approved Actor; each Actor entry declares its own capabilities (max partial)"),
         "comments": C("partial", S, "only if the approved Actor collects them from a permitted source"),
         "replies": C("partial", S, "only if the approved Actor's dataset carries parent ids"),
         "history": C("partial", UV, "Actor-dependent; bounded by max_items")},
        ("apify_actor_approved", "apify_budget_verified", "legal_basis_review"), ("api.apify.com",),
        ("Never used for declared coverage gaps (third-party Instagram/Facebook, X, TikTok, LinkedIn, marketplaces).",
         "Free, pay-per-result or pay-per-event Actors (no rentals); hard total budget USD 15 (default 0 = "
         "blocked until configured), enforced per run before start.",
         "No Apify Proxy, logins, cookies, fingerprinting or stealth; pinned builds.",
         "Apify API contract is UNVERIFIED (apify.com unreachable at build).")),
    SourceDef(
        "manual_import", "Manual import (CSV/JSON export or authorised data export)", ("any",), "manual_import",
        False, ("import",),
        {"posts": C("yes", S), "comments": C("yes", S, "if present in the export"),
         "replies": C("yes", S, "if parent ids are present"), "history": C("yes", D, "whatever the export holds")},
        ("operator_upload", "legal_basis_review"), (),
        ("Quality and completeness depend on the export.",)),
]}

# Platforms Apex does NOT cover: explicit, permanent entries in every coverage report.
GAPS: dict[str, str] = {
    "instagram_third_party": "No free, terms-compliant access to third-party Instagram posts or comments "
                             "(only company-authorised accounts via meta_graph_owned).",
    "facebook_third_party": "No free, terms-compliant access to third-party Facebook content.",
    "x_twitter": "No free official read access (the X API is paid); third-party mirrors are not used.",
    "tiktok": "No comment access (oEmbed metadata only; Research API is academic-only; TikTok is banned in India).",
    "linkedin": "Terms prohibit scraping; official APIs are gated.",
    "amazon_reviews": "No free API; terms prohibit scraping.",
    "flipkart_reviews": "No free API; terms prohibit scraping.",
    "nykaa_reviews": "No free API; terms prohibit scraping.",
    "myntra_reviews": "No free API; terms prohibit scraping.",
    "google_reviews_third_party": "Only company-authorised locations (google_business_profile_owned).",
    "trustpilot_third_party": "Terms prohibit scraping; business API covers own reviews only.",
    "telegram": "Not implemented: public channel previews have no comments; terms not yet reviewed.",
}


def source(source_id: str) -> SourceDef:
    if source_id not in SOURCES:
        raise KeyError(f"unknown source {source_id!r}")
    return SOURCES[source_id]


def manifest() -> dict:
    return {
        "sources": [{"id": s.id, "name": s.name, "platforms": list(s.platforms), "access": s.access,
                     "automated": s.automated, "ingestion": list(s.ingestion), "discovery_only": s.discovery_only,
                     "capabilities": {k: vars(v) for k, v in s.capabilities.items()},
                     "requires": list(s.requires), "limitations": list(s.limitations),
                     "manual_fallback": s.manual_fallback} for s in SOURCES.values()],
        "gaps": [{"platform": k, "reason": v} for k, v in GAPS.items()],
        "evidence_levels": ["documented", "synthetic_verified", "live_verified", "unsupported", "unverified"],
    }
