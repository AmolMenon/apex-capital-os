"""Apex consumer-evidence collection policy: the single authority for what may be collected, from where,
at whose cost and with whose approval.

Discovery (what is planned), execution (what is started) and the generic Apify connector all read this
module; nothing else decides whether a source is in scope. It is company-agnostic: the same rules apply
to every portfolio company, and nothing here names a brand.

Decision record
---------------
Policy version 2026-12-07 was approved by the deal owner on 2026-12-07. It replaces the earlier
"YouTube, allowlisted websites and forums only" rule for consumer due diligence. Permitted sources are
listed in SOURCES, always subject to platform terms, applicable law and public accessibility.

Rules that never change by configuration
----------------------------------------
* Public content only: no private accounts or groups, nothing behind a login, no bypassing of access
  controls or platform restrictions, no restricted personal information (PROHIBITED_ACCESS).
* Comments on paid Instagram ads are not publicly accessible: a recorded source limitation, never collected.
* Every paid Actor run needs a collection-specific approval naming the Actor, the exact queries or targets,
  the record limit, the maximum spend and who pays platform usage (compute and proxy). An approval is used
  for one collection run only.
* Platform usage paid by the user (compute or proxy billed to Apex's account) is refused unless the
  approval says so explicitly (cost_responsibility "user_pays_platform").
* An Actor's pricing must have been reviewed (registry declaration) and must still match Apify's own
  pricing when the run starts; a change refuses the run (fail closed) until it is reviewed again.
* While a platform's terms of use have not been verified for commercial use, its collections stay at
  pilot scale (PILOT_MAX_RECORDS_PER_RUN, PILOT_MAX_SPEND_PER_RUN_USD). Reddit is in this state. This is an
  internal operating cap that limits exposure while the terms question is open; it is NOT a finding that the
  platform permits collection at or below it. It is checked when a collection is created and again before each
  Actor run starts.
* HARD_SPEND_CEILING_USD caps all live Apify spend recorded by Apex, across every path and workspace. It is
  a ceiling, never an approval to spend.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable, Mapping, Optional
from urllib.parse import urlsplit

POLICY_ID = "apex-consumer-collection-policy"
POLICY_VERSION = "2026-12-07"
POLICY_DECISION = ("Revised consumer collection policy approved by the deal owner on 2026-12-07; it replaces the "
                   "YouTube/web-only Apify rule for consumer due diligence.")

# --------------------------------------------------------------------------- spend
HARD_SPEND_CEILING_USD = Decimal("15.00")
# Live spend made before this policy existed and not recorded in Apex's database (the approved 10-record
# Reddit pilot of 2026-12-06). It counts against the ceiling.
PRIOR_UNRECORDED_SPEND_USD = Decimal("0.00799")
PRIOR_UNRECORDED_SPEND_AT = datetime(2026, 12, 6, 16, 1)

# --------------------------------------------------------------------------- scale before terms are verified
PILOT_MAX_RECORDS_PER_RUN = 25
PILOT_MAX_SPEND_PER_RUN_USD = Decimal("0.25")

COST_DEVELOPER = "developer_pays_platform"   # the Actor's developer pays compute and proxy; Apex pays the listed price
COST_USER = "user_pays_platform"             # compute and proxy are billed to Apex's account on top of any price
COST_RESPONSIBILITIES = (COST_DEVELOPER, COST_USER)


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    permitted: tuple[str, ...]            # what may be collected from this source
    platforms: tuple[str, ...]            # platform labels used by the Actor registry and the planner
    hosts: tuple[str, ...] = ()           # host suffixes that belong to this source
    # Reference to the record of a reviewed check of the platform's terms for commercial use; None = not
    # verified, so collection is limited to pilot scale. Set only by a reviewed change to this file.
    terms_verified: Optional[str] = None


SOURCES: tuple[Source, ...] = (
    Source("reddit", "Reddit", ("public posts", "public comments"), ("reddit",), ("reddit.com", "redd.it")),
    Source("youtube", "YouTube", ("public videos", "public comments"), ("youtube",), ("youtube.com", "youtu.be")),
    Source("instagram", "Instagram", ("the brand's public posts", "publicly accessible comments on those posts"),
           ("instagram",), ("instagram.com",)),
    Source("marketplace", "E-commerce marketplaces",
           ("publicly accessible product reviews and ratings, where the marketplace permits it",),
           ("amazon", "flipkart", "nykaa", "myntra"),
           ("amazon.in", "amazon.com", "flipkart.com", "nykaa.com", "myntra.com")),
    Source("brand_website", "The company's own website",
           ("product pages", "product claims", "FAQs", "policies", "customer reviews shown on the site"),
           ("website",)),
    Source("open_web", "Open web",
           ("press coverage", "founder interviews", "independent reviews", "category discussions"),
           ("web_search", "web", "news", "blogs", "forums", "rss", "trustpilot", "mouthshut")),
)
SOURCE_BY_KEY = {s.key: s for s in SOURCES}
PLATFORM_SOURCE = {p: s.key for s in SOURCES for p in s.platforms}

# Platforms outside the policy: never planned, never collected, whatever Actor is configured.
NOT_IN_POLICY = {
    "google_maps": "Google Maps reviews are not a source in the collection policy",
    "facebook": "Facebook is not a source in the collection policy",
    "x": "X (Twitter) is not a source in the collection policy",
    "tiktok": "TikTok is not a source in the collection policy",
    "linkedin": "LinkedIn is not a source in the collection policy",
    "telegram": "Telegram is not a source in the collection policy",
    "threads": "Threads is not a source in the collection policy",
}
NOT_IN_POLICY_HOSTS = ("facebook.com", "fb.com", "x.com", "twitter.com", "tiktok.com", "linkedin.com", "t.me",
                       "telegram.org", "threads.net")

# Known limitations: in scope in principle, never accessible to public collection.
SOURCE_LIMITATIONS = {
    "instagram_ads": ("Comments on paid Instagram ads are not publicly accessible to public-post collection; this "
                      "is a source limitation, not a pending task, and they are never collected."),
}

PROHIBITED_ACCESS = (
    "private accounts or private groups",
    "content behind a login or any other access control",
    "bypassing access controls, rate limits or platform restrictions",
    "restricted personal information (contact details, health, financial or identity data about individuals)",
    "comments on paid Instagram ads",
)

# Actor input keys that would configure logins, cookies, proxies or evasion. Never sent.
FORBIDDEN_INPUT_FRAGMENTS = ("proxy", "cookie", "session", "login", "password", "credential", "fingerprint",
                             "stealth", "useragent", "captcha", "residential", "headers", "authorization",
                             "bypass", "evasion", "antiblock", "antibot")

# The generic, mapping-based Apify connector (consumer_intel.apify) has no per-platform adapters, terms
# checks or pricing review; it is therefore limited to YouTube and allowlisted open-web sites. Dedicated,
# reviewed Actors (consumer_intel.discovery) are the only path for Reddit, Instagram and marketplaces.
GENERIC_CONNECTOR_SOURCES = ("youtube", "open_web")
GENERIC_CONNECTOR_REFUSED_HOSTS = NOT_IN_POLICY_HOSTS + (
    "instagram.com", "amazon.in", "amazon.com", "flipkart.com", "nykaa.com", "myntra.com", "trustpilot.com")


# --------------------------------------------------------------------------- the older Apify connector
# Decided by the deal owner on 2026-12-07: the older, subscription-based Apify connector (consumer_intel.apify)
# may not start any live Actor run. It is not integrated with this policy's per-collection approvals and
# approval reservations, so its own approvals (two-person Actor and subscription approval, a budget) are not
# enough. Live collection runs only through consumer discovery (consumer_intel.discovery). Reading runs and
# datasets that already exist, and aborting a run, stay possible. This is a constant, not a setting: no
# configuration, budget or approval can turn starts back on; only a reviewed change to this file can.
LEGACY_APIFY_LIVE_STARTS = False
LEGACY_APIFY_DECIDED_ON = "2026-12-07"
LEGACY_APIFY_DISABLED_CODE = "apify_legacy_live_collection_disabled"
LEGACY_APIFY_DISABLED_REASON = (
    "Live collection through the older Apify connector is disabled: it has not been integrated with the "
    "authoritative collection policy or with per-collection approvals and approval reservations. Live "
    "collection runs only through consumer discovery. Existing runs and datasets can still be read.")
PERMITTED_LIVE_ROUTE = "consumer_discovery"
# Apify resources whose non-read requests can start, restart, build or change paid work. For the older
# connector's transport this is fail-closed: anything but GET/HEAD on them is refused, except aborting a run,
# and a run-sync request (which starts a run even as a GET) is always refused.
_APIFY_RESOURCES = {"acts", "actor-tasks", "actor-runs", "actor-builds"}
_APIFY_ABORT = re.compile(r"^/v2/(actor-runs/[^/]+|(acts|actor-tasks)/[^/]+/runs/[^/]+)/abort$")


def _normalised_path(url: str) -> str:
    from urllib.parse import unquote

    path = urlsplit(url).path
    for _ in range(3):                                   # undo (double) percent-encoding
        path = unquote(path)
    path = re.sub(r";[^/]*", "", path.lower())          # path parameters
    path = re.sub(r"/{2,}", "/", path)
    return path.rstrip("/") or "/"


def legacy_apify_live_status() -> dict:
    """The structured reason shown wherever the older connector's live state is reported."""
    return {"live_starts": "enabled" if LEGACY_APIFY_LIVE_STARTS else "disabled",
            "code": None if LEGACY_APIFY_LIVE_STARTS else LEGACY_APIFY_DISABLED_CODE,
            "reason": None if LEGACY_APIFY_LIVE_STARTS else LEGACY_APIFY_DISABLED_REASON,
            "decided_on": LEGACY_APIFY_DECIDED_ON, "permitted_live_route": PERMITTED_LIVE_ROUTE}


def is_apify_run_start(method: str, url: str) -> bool:
    """True for a request the older connector's transport must refuse: one that could start, restart or build an
    Apify Actor run, whatever the host (mocks included). Reads and aborting a run are not refused."""
    path = _normalised_path(url)
    segments = path.split("/")
    if len(segments) < 3 or segments[1] != "v2" or segments[2] not in _APIFY_RESOURCES:
        return False
    if any(seg.startswith("run-sync") for seg in segments):
        return True
    if method.upper() in ("GET", "HEAD"):
        return False
    return not _APIFY_ABORT.match(path)


class PolicyRefusal(Exception):
    """A refusal by the collection policy. `code` is stable for tests and reports; `detail` holds no data."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


# --------------------------------------------------------------------------- sources
def source_for_platform(platform: str) -> Optional[Source]:
    key = PLATFORM_SOURCE.get((platform or "").lower())
    return SOURCE_BY_KEY.get(key) if key else None


def planning_refusal(source_kind: str, platform: str) -> Optional[str]:
    """Why a planned collection is outside the policy (None when it is in scope). Used by the planner."""
    if source_kind in SOURCE_LIMITATIONS:
        return SOURCE_LIMITATIONS[source_kind]
    p = (platform or "").lower()
    if p in NOT_IN_POLICY:
        return f"outside the collection policy: {NOT_IN_POLICY[p]}"
    if source_for_platform(p) is None:
        return f"outside the collection policy: platform {p or '(none)'} is not a permitted source"
    return None


def terms_verified(source: Source) -> bool:
    return bool(source.terms_verified)


def _host_in(host: str, suffixes: Iterable[str]) -> bool:
    h = (host or "").lower().strip(".")
    return any(h == s or h.endswith("." + s) for s in suffixes)


def host_outside_policy(host: str) -> bool:
    return _host_in(host, NOT_IN_POLICY_HOSTS)


def _walk(obj, path: str = ""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, k, v
            yield from _walk(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def _norm(k) -> str:
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def check_run_input(run_input: dict) -> None:
    """Refuse login, cookie, proxy and evasion settings and URLs on platforms outside the policy."""
    if not isinstance(run_input, dict):
        raise PolicyRefusal("invalid_input", "Actor input must be an object")
    for path, k, v in _walk(run_input):
        if any(f in _norm(k) for f in FORBIDDEN_INPUT_FRAGMENTS):
            raise PolicyRefusal("forbidden_input_key", path)
        if isinstance(v, str) and v.strip().lower().startswith(("http://", "https://")):
            if host_outside_policy(urlsplit(v.strip()).hostname or ""):
                raise PolicyRefusal("platform_outside_policy", path)


# --------------------------------------------------------------------------- pricing and cost responsibility
APIFY_MODELS = ("PAY_PER_EVENT", "PRICE_PER_DATASET_ITEM", "FREE", "FLAT_PRICE_PER_MONTH")


@dataclass(frozen=True)
class Pricing:
    """An Actor's pricing as Apex understands it (declared in the registry, or read from Apify)."""
    model: str
    cost_responsibility: Optional[str]                     # None = not established
    event_prices_usd: Mapping[str, Decimal] = field(default_factory=dict)   # PAY_PER_EVENT: highest price per event
    price_per_result_usd: Optional[Decimal] = None          # PRICE_PER_DATASET_ITEM


def _dec(v) -> Optional[Decimal]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d >= 0 else None


def _event_price(ev: dict) -> Optional[Decimal]:
    """The highest price of a charge event across Apify's account tiers (conservative)."""
    prices = []
    flat = _dec(ev.get("eventPriceUsd"))
    if flat is not None:
        prices.append(flat)
    tiers = ev.get("eventTieredPricingUsd")
    if isinstance(tiers, dict):
        for t in tiers.values():
            if isinstance(t, dict) and _dec(t.get("tieredEventPriceUsd")) is not None:
                prices.append(_dec(t.get("tieredEventPriceUsd")))
    return max(prices) if prices else None


def pricing_from_actor(meta: dict) -> Pricing:
    """Apify's current pricing for an Actor (GET /v2/acts/{id}). Raises PolicyRefusal when it cannot be read.

    Who pays platform usage: FREE Actors run on the user's compute; pay-per-result Actors include platform
    usage in the price; pay-per-event Actors include it unless `isPPEPlatformUsagePaidByUser` is true.
    Rentals (FLAT_PRICE_PER_MONTH) are refused outright.
    """
    infos = meta.get("pricingInfos") if isinstance(meta, dict) else None
    if not infos:
        raise PolicyRefusal("pricing_unavailable", "Apify returned no pricing for the Actor")
    cur = infos[-1]
    if not isinstance(cur, dict) or cur.get("pricingModel") not in APIFY_MODELS:
        raise PolicyRefusal("pricing_unknown_model", str(cur.get("pricingModel") if isinstance(cur, dict) else None))
    model = cur["pricingModel"]
    if model == "FLAT_PRICE_PER_MONTH":
        raise PolicyRefusal("rental_refused", "monthly rental Actors cannot be capped per run")
    if model == "FREE":
        return Pricing(model, COST_USER)
    if model == "PRICE_PER_DATASET_ITEM":
        return Pricing(model, COST_DEVELOPER, price_per_result_usd=_dec(cur.get("pricePerUnitUsd")))
    events = ((cur.get("pricingPerEvent") or {}).get("actorChargeEvents") or {})
    if not isinstance(events, dict) or not events:
        raise PolicyRefusal("pricing_events_missing", "pay-per-event Actor without charge events")
    prices = {}
    for name, ev in events.items():
        p = _event_price(ev) if isinstance(ev, dict) else None
        if p is None:
            raise PolicyRefusal("pricing_event_unreadable", str(name))
        prices[str(name)] = p
    user_pays = cur.get("isPPEPlatformUsagePaidByUser")
    if user_pays is not None and not isinstance(user_pays, bool):
        raise PolicyRefusal("pricing_cost_responsibility_unreadable")
    return Pricing(model, COST_USER if user_pays else COST_DEVELOPER, prices)


@dataclass(frozen=True)
class DeclaredPricing:
    """The reviewed pricing declaration of a registry entry."""
    model: Optional[str]
    cost_responsibility: Optional[str]
    verified_on: Optional[str]
    event_price_ceilings_usd: Mapping[str, Decimal] = field(default_factory=dict)
    price_per_result_ceiling_usd: Optional[Decimal] = None

    @classmethod
    def parse(cls, d: Optional[dict]) -> "DeclaredPricing":
        d = d or {}
        ceilings = {str(k): _dec(v) for k, v in (d.get("event_price_ceilings_usd") or {}).items()}
        return cls(d.get("model"), d.get("cost_responsibility"), d.get("verified_on"),
                   {k: v for k, v in ceilings.items() if v is not None},
                   _dec(d.get("price_per_result_ceiling_usd")))

    @property
    def reviewed(self) -> bool:
        return bool(self.verified_on and self.model in APIFY_MODELS and self.cost_responsibility in COST_RESPONSIBILITIES)

    def as_dict(self) -> dict:
        return {"model": self.model, "cost_responsibility": self.cost_responsibility or "unverified",
                "verified_on": self.verified_on, "reviewed": self.reviewed,
                "event_price_ceilings_usd": {k: str(v) for k, v in self.event_price_ceilings_usd.items()},
                "price_per_result_ceiling_usd": (str(self.price_per_result_ceiling_usd)
                                                 if self.price_per_result_ceiling_usd is not None else None)}


def check_pricing(declared: DeclaredPricing, actual: Pricing) -> None:
    """Fail closed unless Apify's current pricing is the one that was reviewed."""
    if not declared.reviewed:
        raise PolicyRefusal("pricing_not_reviewed", "the registry has no reviewed pricing for this Actor")
    if actual.model != declared.model:
        raise PolicyRefusal("pricing_model_changed", f"{actual.model} (reviewed: {declared.model})")
    if actual.cost_responsibility != declared.cost_responsibility:
        raise PolicyRefusal("cost_responsibility_changed",
                            f"{actual.cost_responsibility} (reviewed: {declared.cost_responsibility})")
    for name, price in actual.event_prices_usd.items():
        ceiling = declared.event_price_ceilings_usd.get(name)
        if ceiling is None:
            raise PolicyRefusal("pricing_event_not_reviewed", name)
        if price > ceiling:
            raise PolicyRefusal("pricing_event_above_reviewed_ceiling", f"{name}: {price} > {ceiling}")
    if actual.model == "PRICE_PER_DATASET_ITEM":
        ceiling = declared.price_per_result_ceiling_usd
        if actual.price_per_result_usd is None or ceiling is None or actual.price_per_result_usd > ceiling:
            raise PolicyRefusal("pricing_result_price_not_within_reviewed_ceiling")


# --------------------------------------------------------------------------- approvals
_REF_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{2,99}$")


@dataclass(frozen=True)
class CollectionApproval:
    """One collection-specific approval: one Actor, exact queries or targets, limits and cost responsibility."""
    ref: str
    approved_on: str
    brand: str
    source_kind: str
    actor_id: str
    scope: tuple[str, ...]             # exact queries (search Actors) or targets (URL Actors) covered
    max_records: int                   # per Actor run
    max_spend_usd: Decimal             # per Actor run (also sent to Apify as maxTotalChargeUsd)
    cost_responsibility: str

    def as_dict(self) -> dict:
        return {"ref": self.ref, "approved_on": self.approved_on, "brand": self.brand, "source_kind": self.source_kind,
                "actor_id": self.actor_id, "scope": list(self.scope), "max_records": self.max_records,
                "max_spend_usd": str(self.max_spend_usd), "cost_responsibility": self.cost_responsibility}


def parse_approval(d: dict, *, today: Optional[date] = None) -> CollectionApproval:
    if not isinstance(d, dict):
        raise PolicyRefusal("approval_invalid", "an approval must be an object")
    missing = [k for k in ("ref", "approved_on", "brand", "source_kind", "actor_id", "scope", "max_records",
                           "max_spend_usd", "cost_responsibility") if d.get(k) in (None, "", [])]
    if missing:
        raise PolicyRefusal("approval_incomplete", ", ".join(missing))
    ref = str(d["ref"]).strip()
    if not _REF_RX.match(ref):
        raise PolicyRefusal("approval_invalid", "ref")
    try:
        approved = date.fromisoformat(str(d["approved_on"]))
    except ValueError:
        raise PolicyRefusal("approval_invalid", "approved_on must be YYYY-MM-DD") from None
    if approved > (today or date.today()):
        raise PolicyRefusal("approval_invalid", "approved_on is in the future")
    scope = d["scope"]
    if isinstance(scope, str) or not isinstance(scope, list) or not all(isinstance(s, str) and s.strip() for s in scope):
        raise PolicyRefusal("approval_invalid", "scope must be a list of exact queries or targets")
    if any(set(s) & set("*?") for s in scope):
        raise PolicyRefusal("approval_invalid", "scope entries are exact; wildcards are not accepted")
    try:
        n = int(d["max_records"])
    except (TypeError, ValueError):
        raise PolicyRefusal("approval_invalid", "max_records") from None
    spend = _dec(d["max_spend_usd"])
    if n < 1 or spend is None or spend <= 0:
        raise PolicyRefusal("approval_invalid", "max_records and max_spend_usd must be positive")
    if spend > HARD_SPEND_CEILING_USD:
        raise PolicyRefusal("approval_above_ceiling", f"{spend} > {HARD_SPEND_CEILING_USD}")
    if d["cost_responsibility"] not in COST_RESPONSIBILITIES:
        raise PolicyRefusal("approval_invalid", f"cost_responsibility must be one of {', '.join(COST_RESPONSIBILITIES)}")
    return CollectionApproval(ref, approved.isoformat(), str(d["brand"]).strip(), str(d["source_kind"]),
                              str(d["actor_id"]).strip(), tuple(s.strip() for s in scope), n, spend,
                              d["cost_responsibility"])


def parse_approvals(items: Optional[list], *, today: Optional[date] = None) -> list[CollectionApproval]:
    out = [parse_approval(x, today=today) for x in (items or [])]
    refs = [a.ref for a in out]
    if len(refs) != len(set(refs)):
        raise PolicyRefusal("approval_duplicate_ref")
    return out


def check_approval_scale(a: CollectionApproval, platform: str) -> None:
    """Internal operating cap while a platform's terms are not verified (see the policy document). It is Apex's own
    conservative limit, not a statement that the platform permits collection at or below it."""
    source = source_for_platform(platform)
    if source is not None and not terms_verified(source) and (
            a.max_records > PILOT_MAX_RECORDS_PER_RUN or a.max_spend_usd > PILOT_MAX_SPEND_PER_RUN_USD):
        raise PolicyRefusal("scale_requires_terms_verification",
                            f"{source.label} terms are not verified: Apex's internal pilot cap is "
                            f"{PILOT_MAX_RECORDS_PER_RUN} records and {PILOT_MAX_SPEND_PER_RUN_USD} USD per run")


@dataclass(frozen=True)
class Authorisation:
    approval_ref: str
    max_items: int
    max_charge_usd: Decimal
    cost_responsibility: str


def authorise_run(*, brand: str, source_kind: str, platform: str, actor_id: str, scope: Optional[str],
                  requested_items: int, requested_charge_usd: Decimal, declared: DeclaredPricing,
                  actual: Optional[Pricing], approvals: Iterable[CollectionApproval],
                  spent_total_usd: Decimal) -> Authorisation:
    """Decide whether one live Actor run may start, and with which limits. Raises PolicyRefusal otherwise.

    `actual` is Apify's current pricing for the Actor, read just before the run; None refuses the run.
    The returned limits are never above what was requested or approved.
    """
    why = planning_refusal(source_kind, platform)
    if why:
        raise PolicyRefusal("source_outside_policy", why)
    if actual is None:
        raise PolicyRefusal("pricing_unverified", "Apify's current pricing could not be read")
    check_pricing(declared, actual)
    want = (actor_id or "").replace("~", "/")
    match = [a for a in approvals
             if a.source_kind == source_kind and a.actor_id.replace("~", "/") == want
             and a.brand.casefold() == (brand or "").casefold() and scope is not None and scope in a.scope]
    if not match:
        raise PolicyRefusal("no_collection_approval", f"{source_kind} / {want}")
    a = match[0]
    if a.cost_responsibility != actual.cost_responsibility:
        raise PolicyRefusal("approval_cost_responsibility_mismatch",
                            f"approved {a.cost_responsibility}, Actor is {actual.cost_responsibility}")
    items = min(int(requested_items), a.max_records)
    charge = min(Decimal(str(requested_charge_usd)), a.max_spend_usd)
    if items < 1 or charge <= 0:
        raise PolicyRefusal("nothing_left_to_authorise")
    check_approval_scale(a, platform)
    if Decimal(str(spent_total_usd)) + charge > HARD_SPEND_CEILING_USD:
        raise PolicyRefusal("hard_spend_ceiling", f"{HARD_SPEND_CEILING_USD} USD across all live collection")
    return Authorisation(a.ref, items, charge, a.cost_responsibility)


def check_run_billing(reported: Optional[str], authorised: str) -> Optional[str]:
    """After a run: Apify's reported platform-usage billing must match the authorised cost responsibility.
    Returns a description of the mismatch, or None. Absent reports are not treated as a mismatch."""
    if not reported:
        return None
    expected = "DEVELOPER" if authorised == COST_DEVELOPER else "USER"
    return None if str(reported).upper() == expected else (
        f"Apify billed platform usage to {reported} but the run was approved as {authorised}")


def summary() -> dict:
    """The policy as data (status endpoints, reports, documentation tests)."""
    return {"policy_id": POLICY_ID, "version": POLICY_VERSION, "decision": POLICY_DECISION,
            "sources": [{"key": s.key, "label": s.label, "permitted": list(s.permitted), "platforms": list(s.platforms),
                         "terms_verified": terms_verified(s)} for s in SOURCES],
            "not_in_policy": dict(NOT_IN_POLICY), "source_limitations": dict(SOURCE_LIMITATIONS),
            "prohibited_access": list(PROHIBITED_ACCESS),
            "hard_spend_ceiling_usd": str(HARD_SPEND_CEILING_USD),
            "pilot_limits_until_terms_verified": {"max_records_per_run": PILOT_MAX_RECORDS_PER_RUN,
                                                  "max_spend_per_run_usd": str(PILOT_MAX_SPEND_PER_RUN_USD)},
            "cost_responsibilities": list(COST_RESPONSIBILITIES),
            "approval_required_for": "every live Actor run (one approval per collection run)"}
