"""Apify governance: which Actors, inputs and outputs are acceptable.

Policy (approved): Apify may collect ONLY from sources already permitted by the Consumer
Intelligence policy (YouTube public comments, approved allowlisted websites/forums,
RSS-compatible sources). It is never used for the declared coverage gaps (third-party
Instagram/Facebook, X, TikTok, LinkedIn, marketplaces, ...). Free, pay-per-result or
pay-per-event Actors (no rentals), pinned builds, a per-run charge cap within the total
budget, no proxies, no logins/cookies, no fingerprinting or stealth.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional
from urllib.parse import unquote, urlsplit

from consumer_intel.connectors.base import parse_time
from consumer_intel.connectors.feeds import platform_for
from consumer_intel.fetcher import PolicyBlocked
from consumer_intel.pipeline import ITEM_TYPES, RawItem
from consumer_intel.secrets_guard import find_secrets

ACTOR_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}~[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
BUILD_RX = re.compile(r"^\d+\.\d+(\.\d+)?$")                     # pinned version, never "latest"
PLATFORM_HOSTS = {"youtube": {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}}
SITE_PLATFORMS = {"web", "forums", "rss", "blogs", "news"}       # require approved allowlist domains
PERMITTED_PLATFORMS = set(PLATFORM_HOSTS) | SITE_PLATFORMS
GAP_HOST_SUFFIXES = ("instagram.com", "facebook.com", "fb.com", "x.com", "twitter.com", "tiktok.com",
                     "linkedin.com", "amazon.in", "amazon.com", "flipkart.com", "nykaa.com", "myntra.com",
                     "trustpilot.com", "t.me", "telegram.org", "threads.net")
FORBIDDEN_INPUT_FRAGMENTS = ("proxy", "cookie", "session", "login", "password", "credential", "fingerprint",
                             "stealth", "useragent", "captcha", "residential", "headers", "authorization",
                             "bypass", "evasion", "antiblock", "antibot")
PRICING_MODELS = ("free", "pay_per_result", "pay_per_event")
CONFIRMATIONS = ("pricing_verified", "no_proxy", "no_login_or_cookies", "no_fingerprinting_or_stealth",
                 "terms_permit_collection", "implementation_reviewed")
MAPPABLE = ("external_id", "url", "title", "text", "author", "published_at", "item_type", "parent_external_id",
            "thread_external_id")
_RANK = {"no": 0, "partial": 1, "yes": 2}
# Apify pricing model names (UNVERIFIED API contract) -> Apex pricing_model.
APIFY_PRICING = {"FREE": "free", "PRICE_PER_DATASET_ITEM": "pay_per_result", "PAY_PER_EVENT": "pay_per_event",
                 "FLAT_PRICE_PER_MONTH": "rental"}
_URL_HOST_RX = re.compile(r"(?:[a-z][a-z0-9+.\-|\[\]()]*:)?//([^/\s?#\\\"']+)", re.I)
_WILDCARD = set("*[]()|{}+?^$\\")


class ApifyPolicyError(PolicyBlocked):
    """A refusal by policy (never retried; reported as blocked_policy)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code, detail or code)


def _norm(k: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def is_gap_host(host: str) -> bool:
    h = (host or "").lower().strip(".")
    return any(h == s or h.endswith("." + s) for s in GAP_HOST_SUFFIXES)


def _walk(obj: Any, path: str = ""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, k, v
            yield from _walk(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def urls_in(obj: Any) -> list[str]:
    out = []
    if isinstance(obj, str):
        if obj.strip().lower().startswith(("http://", "https://", "//")):
            out.append(obj.strip())
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(urls_in(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(urls_in(v))
    return out


def _strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _gap_mentioned(text: str) -> Optional[str]:
    """A coverage-gap domain anywhere in the text, including defanged forms (x[.]com)."""
    t = text.lower()
    for a, b in (("[.]", "."), ("(.)", "."), ("\\.", "."), ("[dot]", ".")):
        t = t.replace(a, b)
    for d in GAP_HOST_SUFFIXES:
        if re.search(r"(?<![a-z0-9-])" + re.escape(d) + r"(?![a-z0-9-])", t):
            return d
    return None


def check_input(run_input: dict, allowed_hosts: Iterable[str]) -> None:
    """Reject proxy/login/fingerprint settings, credentials, any mention of a coverage-gap
    platform (also URL-encoded, inside redirect parameters, globs or pseudo-URLs), wildcard
    host patterns, and any URL whose host is not one of the Actor's approved hosts."""
    if not isinstance(run_input, dict):
        raise ApifyPolicyError("invalid_input", "Actor input must be an object")
    for path, key, _ in _walk(run_input):
        n = _norm(key)
        if any(f in n for f in FORBIDDEN_INPUT_FRAGMENTS):
            raise ApifyPolicyError("forbidden_input_key", path)
    if find_secrets(run_input):
        raise ApifyPolicyError("secret_in_input")
    allowed = {h.lower() for h in allowed_hosts}
    for raw in _strings(run_input):
        decoded = raw
        for _ in range(3):                          # nested percent-encoding
            decoded = unquote(decoded)
        gap = _gap_mentioned(decoded)
        if gap:
            raise ApifyPolicyError("coverage_gap_platform", gap)
        for host in _URL_HOST_RX.findall(decoded):
            h = host.lower().rsplit("@", 1)[-1]
            if set(h) & _WILDCARD:
                raise ApifyPolicyError("wildcard_url_pattern", h)
            hostname = (urlsplit("//" + h).hostname or "").lower()
            if hostname not in allowed:
                raise ApifyPolicyError("input_url_not_permitted", hostname)
    for u in urls_in(run_input):
        host = (urlsplit(u if "//" in u else "//" + u).hostname or "").lower()
        if is_gap_host(host):
            raise ApifyPolicyError("coverage_gap_platform", host)
        if host not in allowed:
            raise ApifyPolicyError("input_url_not_permitted", host)


def verify_pricing(apify_model: Optional[str], declared: str) -> None:
    """Fail closed unless Apify's own pricing for the Actor matches the reviewed declaration.
    Rentals are refused whatever was declared."""
    if apify_model is None:
        if declared != "free":
            raise ApifyPolicyError("apify_pricing_unverifiable")
        return
    mapped = APIFY_PRICING.get(apify_model)
    if mapped == "rental":
        raise ApifyPolicyError("apify_rental_refused")
    if mapped is None:
        raise ApifyPolicyError("apify_pricing_unknown", apify_model)
    if mapped != declared:
        raise ApifyPolicyError("apify_pricing_mismatch", f"{apify_model} vs {declared}")


def validate_actor(entry: dict, approved_domains: Iterable[str], budget_usd: float) -> None:
    """Validate an Actor registry entry (on creation and again on approval)."""
    if not ACTOR_ID_RX.match(entry.get("actor_id") or ""):
        raise ApifyPolicyError("invalid_actor_id", "use username~actor-name")
    if not BUILD_RX.match(entry.get("build") or ""):
        raise ApifyPolicyError("build_not_pinned", "pin a numeric build version, not 'latest'")
    if entry.get("pricing_model") not in PRICING_MODELS:
        raise ApifyPolicyError("pricing_model_refused", "rentals and unknown pricing cannot be capped per run")
    if entry.get("collection_method") not in ("official_api", "public_html", "rss"):
        raise ApifyPolicyError("invalid_collection_method")
    platforms = set(entry.get("platforms") or [])
    if not platforms or platforms - PERMITTED_PLATFORMS:
        raise ApifyPolicyError("platform_not_permitted", ", ".join(sorted(platforms - PERMITTED_PLATFORMS)))
    permitted_hosts = {h for p in platforms for h in PLATFORM_HOSTS.get(p, set())}
    if platforms & SITE_PLATFORMS:
        permitted_hosts |= {d.lower() for d in approved_domains}
    hosts = [h.lower() for h in entry.get("allowed_input_hosts") or []]
    if not hosts:
        raise ApifyPolicyError("no_allowed_hosts")
    for h in hosts:
        if is_gap_host(h):
            raise ApifyPolicyError("coverage_gap_platform", h)
        if h not in permitted_hosts:
            raise ApifyPolicyError("host_not_permitted", h)
    caps = entry.get("capabilities") or {}
    if set(caps) != {"posts", "comments", "replies", "history"} or any(
            v not in ("no", "partial") for v in caps.values()):
        raise ApifyPolicyError("invalid_capabilities", "declare posts/comments/replies/history as no|partial")
    cap = float(entry.get("max_charge_usd_per_run") or 0)
    if cap <= 0:
        raise ApifyPolicyError("charge_cap_required")
    if budget_usd > 0 and cap > budget_usd:
        raise ApifyPolicyError("charge_cap_exceeds_budget")
    if not (60 <= int(entry.get("timeout_s") or 0) <= 3600):
        raise ApifyPolicyError("invalid_timeout", "60-3600 seconds")
    if not (128 <= int(entry.get("memory_mb") or 0) <= 4096):
        raise ApifyPolicyError("invalid_memory", "128-4096 MB")
    if not (1 <= int(entry.get("max_items") or 0) <= 20000):
        raise ApifyPolicyError("invalid_max_items", "1-20000")
    template = entry.get("input_template") or {}
    check_input(template, hosts)
    if set(entry.get("overridable_input_keys") or []) - set(template):
        raise ApifyPolicyError("override_key_not_in_template")
    m = entry.get("mapping") or {}
    if set((m.get("fields") or {})) - set(MAPPABLE) or not all((m.get("fields") or {}).get(k) for k in ("text", "url")):
        raise ApifyPolicyError("invalid_mapping", f"fields must be within {MAPPABLE} and include text and url")
    if m.get("item_type", "post") not in ITEM_TYPES:
        raise ApifyPolicyError("invalid_mapping", "item_type")


def build_input(entry: dict, overrides: Optional[dict]) -> dict:
    overrides = overrides or {}
    extra = set(overrides) - set(entry.get("overridable_input_keys") or [])
    if extra:
        raise ApifyPolicyError("override_not_allowed", ", ".join(sorted(extra)))
    run_input = {**(entry.get("input_template") or {}), **overrides}
    check_input(run_input, entry.get("allowed_input_hosts") or [])
    # Apify Proxy is always explicitly off (the Actor's own default may differ).
    run_input["proxyConfiguration"] = {"useApifyProxy": False}
    return run_input


def _get(item: dict, path: Optional[str]):
    if not path:
        return None
    cur: Any = item
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def map_item(entry: dict, item: dict) -> Optional[RawItem]:
    """Dataset record -> RawItem, or None when the record is out of scope."""
    m = entry["mapping"]
    f = m.get("fields") or {}
    s = lambda k: (str(v).strip() or None) if (v := _get(item, f.get(k))) not in (None, "") else None  # noqa: E731
    url = s("url")
    if not url:
        return None                                  # provenance-less records are never ingested
    host = (urlsplit(url).hostname or "").lower()
    if urlsplit(url).scheme not in ("http", "https") or is_gap_host(host) or host not in {
            h.lower() for h in entry["allowed_input_hosts"]} | {
            h for p in entry["platforms"] for h in PLATFORM_HOSTS.get(p, set())}:
        return None
    kind = (s("item_type") or m.get("item_type") or "post").lower()
    if kind not in ITEM_TYPES:
        kind = m.get("item_type") or "post"
    prefix = m.get("external_id_prefix") or f"apify:{entry['actor_id']}:"
    ext = s("external_id")
    eng = {k: v for k, path in (m.get("engagement") or {}).items()
           if isinstance(v := _get(item, path), (int, float)) and not isinstance(v, bool)}
    ref = lambda k: (prefix + s(k)) if s(k) else None  # noqa: E731
    return RawItem(m.get("platform") or platform_for(url or ""), kind, external_id=(prefix + ext) if ext else None,
                   url=url, title=s("title"), text=s("text"), author=s("author"),
                   published_at=parse_time(_get(item, f.get("published_at"))),
                   parent_external_id=ref("parent_external_id"), thread_external_id=ref("thread_external_id"),
                   engagement=eng or None)


def capabilities_within(actor_caps: dict, ceiling: dict) -> bool:
    return all(_RANK[actor_caps.get(k, "no")] <= _RANK[ceiling[k]] for k in ceiling)
