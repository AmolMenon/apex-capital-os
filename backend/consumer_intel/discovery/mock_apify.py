"""In-memory Apify API v2 transport (tests and the labelled synthetic demo; never used for live runs).

It implements the HTTP surface the production ApifyApi client calls (start run, get/abort run with
waitForFinish, paginated dataset items, users/me, store search) with the same response shapes, so every
test and the demo exercise the real client, orchestrator, adapters and pipeline. Behaviour per Actor is
scripted with an ActorScript: dataset items (or a function of the run input), the final run status,
transient HTTP failures before success, malformed responses, usage cost, and runs that never finish.

`synthetic_scenario(...)` builds a demo scenario for a FICTIONAL brand: every generated record carries
"_synthetic": true and the run is stored with mode 'mock' and verification_status 'synthetic'.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Callable, Optional, Union
from urllib.parse import unquote, urlsplit

from consumer_intel.discovery.apify_api import ApifyHTTPError


@dataclass
class ActorScript:
    items: Union[list, Callable[[dict], list]] = field(default_factory=list)
    final_status: str = "SUCCEEDED"          # SUCCEEDED | FAILED | TIMED-OUT | ABORTED
    status_message: Optional[str] = None
    start_http_failures: list = field(default_factory=list)   # e.g. [503, 429] before the start succeeds
    start_http_error: Optional[int] = None    # permanent error on start (e.g. 404 actor not found, 402)
    polls_until_done: int = 1                 # RUNNING responses before the final status
    never_finishes: bool = False
    usage_usd: Optional[float] = 0.01
    malformed_dataset: bool = False           # dataset endpoint returns an object instead of an array
    dataset_http_failures: list = field(default_factory=list)
    fail_times: int = 0                       # first N runs end FAILED with no items, then final_status
    pricing_info: Optional[dict] = None       # current entry of the Actor's pricingInfos (GET /v2/acts/{id})
    billing_model: Optional[str] = None       # platformUsageBillingModel reported on finished runs


class FakeApifyTransport:
    def __init__(self, scripts: dict[str, ActorScript], *, token: str = "test-token", username: str = "apex-test"):
        self.scripts = {k.replace("/", "~"): v for k, v in scripts.items()}
        self.token, self.username = token, username
        self.runs: dict[str, dict] = {}
        self.datasets: dict[str, list] = {}
        self.log: list[tuple[str, str, Optional[dict]]] = []
        self.inputs: list[tuple[str, dict, dict]] = []
        self._ids = itertools.count(1)
        self._attempts: dict[str, int] = {}

    def request(self, method, url, *, params, json_body, headers, timeout_s):
        self.log.append((method, url, params))
        if headers.get("Authorization") != f"Bearer {self.token}":
            return 401, {"error": {"type": "token-not-valid", "message": "Authentication token is not valid."}}
        path = unquote(urlsplit(url).path)
        if path == "/v2/users/me":
            return 200, {"data": {"id": f"user-{self.username}", "username": self.username, "plan": {"id": "FREE"}}}
        if path == "/v2/store":
            return 200, {"data": {"items": [{"username": "apify", "name": "google-search-scraper", "title": "Google Search"}]}}
        m = re.fullmatch(r"/v2/acts/([^/]+)/runs", path)
        if m and method == "POST":
            return self._start(m.group(1), json_body or {}, params or {})
        m = re.fullmatch(r"/v2/actor-runs/([^/]+)(/abort)?", path)
        if m:
            return self._run(m.group(1), abort=bool(m.group(2)))
        m = re.fullmatch(r"/v2/datasets/([^/]+)/items", path)
        if m:
            return self._dataset(m.group(1), params or {})
        m = re.fullmatch(r"/v2/acts/([^/]+)", path)
        if m:
            sc = self.scripts.get(m.group(1))
            if sc is None:
                return 404, {"error": {"type": "record-not-found", "message": "Actor was not found"}}
            data = {"id": m.group(1), "name": m.group(1)}
            if sc.pricing_info is not None:
                data["pricingInfos"] = [sc.pricing_info]
            return 200, {"data": data}
        return 404, {"error": {"type": "page-not-found", "message": path}}

    def _start(self, actor: str, run_input: dict, params: dict):
        sc = self.scripts.get(actor)
        if sc is None:
            return 404, {"error": {"type": "record-not-found", "message": f"Actor {actor} was not found"}}
        n = self._attempts.get(actor, 0)
        if sc.start_http_failures and n < len(sc.start_http_failures):
            self._attempts[actor] = n + 1
            code = sc.start_http_failures[n]
            if code == 0:
                raise ApifyHTTPError(0, "connection_error", "ConnectionError", True)
            return code, {"error": {"type": "rate-limit-exceeded" if code == 429 else "internal-error", "message": "x"}}
        if sc.start_http_error:
            return sc.start_http_error, {"error": {"type": "error", "message": f"HTTP {sc.start_http_error}"}}
        self.inputs.append((actor, run_input, params))
        rid, did = f"run{next(self._ids)}", f"ds{next(self._ids)}"
        prior = sum(1 for r in self.runs.values() if r["actor"] == actor)
        failing = prior < sc.fail_times
        items = [] if failing else (sc.items(run_input) if callable(sc.items) else list(sc.items))
        limit = int(params.get("maxItems") or len(items))
        self.datasets[did] = items[:limit]
        self.runs[rid] = {"actor": actor, "dataset": did, "polls": 0, "script": sc, "aborted": False,
                          "final": "FAILED" if failing else sc.final_status}
        return 201, {"data": self._view(rid, "READY")}

    def _view(self, rid: str, status: str) -> dict:
        r = self.runs[rid]
        sc: ActorScript = r["script"]
        d = {"id": rid, "actId": r["actor"], "status": status, "defaultDatasetId": r["dataset"],
             "startedAt": "2026-01-01T00:00:00.000Z"}
        if status in ("SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"):
            d["finishedAt"] = "2026-01-01T00:01:00.000Z"
            if sc.usage_usd is not None:
                d["usageTotalUsd"] = sc.usage_usd
            if sc.status_message:
                d["statusMessage"] = sc.status_message
            if sc.billing_model:
                d["platformUsageBillingModel"] = sc.billing_model
        return d

    def _run(self, rid: str, abort: bool):
        r = self.runs.get(rid)
        if r is None:
            return 404, {"error": {"type": "record-not-found", "message": "run not found"}}
        if abort:
            r["aborted"] = True
            return 200, {"data": self._view(rid, "ABORTED")}
        if r["aborted"]:
            return 200, {"data": self._view(rid, "ABORTED")}
        sc: ActorScript = r["script"]
        r["polls"] += 1
        if sc.never_finishes or r["polls"] < sc.polls_until_done:
            return 200, {"data": self._view(rid, "RUNNING")}
        return 200, {"data": self._view(rid, r["final"])}

    def _dataset(self, did: str, params: dict):
        items = self.datasets.get(did)
        if items is None:
            return 404, {"error": {"type": "record-not-found", "message": "dataset not found"}}
        actor = next(r for r in self.runs.values() if r["dataset"] == did)
        sc: ActorScript = actor["script"]
        key = "ds:" + did
        n = self._attempts.get(key, 0)
        if sc.dataset_http_failures and n < len(sc.dataset_http_failures):
            self._attempts[key] = n + 1
            return sc.dataset_http_failures[n], {"error": {"type": "internal-error", "message": "x"}}
        if sc.malformed_dataset:
            return 200, {"items": items}
        off, lim = int(params.get("offset", 0)), int(params.get("limit", 1000))
        window = items[off:off + lim]
        # As the Apify API does: offset/limit select a window of stored items, then skipEmpty (or clean) drops empty
        # items from it, so a page can hold fewer than `limit` items while more remain; skipHidden (or clean) drops
        # fields starting with '#'.
        on = lambda k: str(params.get(k, "")).lower() in ("true", "1")                         # noqa: E731
        if on("clean") or on("skipEmpty"):
            window = [x for x in window if x != {}]
        if on("clean") or on("skipHidden"):
            window = [{k: v for k, v in x.items() if not str(k).startswith("#")} if isinstance(x, dict) else x
                      for x in window]
        return 200, window


# --------------------------------------------------------------------------- synthetic demo scenario
_POS = ["Love the {p}. Tastes fresh and I've already reordered twice.",
        "The {p} is great value compared with what I used before. Will buy again.",
        "Packaging is premium and the {p} arrived well sealed. Happy with it.",
        "Switched from {c} to {b} {p} because it has less sugar. Much better.",
        "Good quality {p}, consistent every time I order."]
_NEG = ["The {p} arrived late and the box was damaged. Customer service took a week to reply.",
        "Too expensive for the quantity. The {p} is fine but not worth the price.",
        "Second order of {p} tasted different from the first, a bit stale.",
        "Refund still not processed after I returned the {p}. Very disappointed.",
        "I prefer {c}, the {b} {p} is too sweet for me."]
_NEU = ["Has anyone tried {b} {p}? Thinking of ordering.", "Ordered the {p}, will update after a week.",
        "Wish {b} made a bigger pack of the {p}, the small one runs out fast."]


# Pay-per-event pricing that matches the reviewed declaration of the Reddit Actor in actors.json (developer
# pays platform usage; event prices within the reviewed ceilings). Synthetic: used by tests and demos only.
SYNTHETIC_REVIEWED_PRICING = {
    "pricingModel": "PAY_PER_EVENT", "isPPEPlatformUsagePaidByUser": False,
    "pricingPerEvent": {"actorChargeEvents": {
        "apify-actor-start": {"eventTitle": "Actor start", "eventPriceUsd": 0.00099},
        "result-scraped": {"eventTitle": "Result", "eventTieredPricingUsd": {
            "FREE": {"tieredEventPriceUsd": 0.0012}, "BRONZE": {"tieredEventPriceUsd": 0.00099}}},
        "apify-default-dataset-item": {"eventTitle": "Dataset item", "eventPriceUsd": 0.00001}}}}


def synthetic_scenario(brand: str, products: list[str], competitors: list[str], website: Optional[str],
                       geography: str = "IN") -> dict[str, ActorScript]:
    """A FICTIONAL demo scenario for the synthetic data room brand. Records are template text, marked
    _synthetic, and never presented as real consumer evidence."""
    b, prods = brand, products or ["original"]
    comp = competitors[0] if competitors else "a competitor brand"
    site = (website or f"https://www.{re.sub(r'[^a-z0-9]', '', b.lower())}.example").rstrip("/")
    handle = re.sub(r"[^a-z0-9]", "", b.lower())
    mkt = {"IN": "amazon.in", "US": "amazon.com"}.get(geography.upper(), "amazon.in")

    def reviews(prefix: str, n: int, *, with_rating: bool, product: str) -> list[dict]:
        out = []
        pools = [_POS, _NEG, _NEU]
        for i in range(n):
            pool = pools[i % 3] if i % 5 else _POS
            t = pool[i % len(pool)].format(p=product, b=b, c=comp)
            rec = {"_synthetic": True, "id": f"{prefix}{i}", "text": t, "date": f"2025-{(i % 9) + 1:02d}-{(i % 27) + 1:02d}",
                   "username": f"synthetic_user_{i % 7}"}
            if with_rating:
                rec.update({"reviewId": f"{prefix}{i}", "reviewDescription": t,
                            "ratingScore": 5 if pool is _POS else (2 if pool is _NEG else 3),
                            "reviewTitle": t.split(".")[0][:60], "reviewUrl": f"https://www.{mkt}/review/{prefix}{i}"})
            out.append(rec)
        return out

    def search(inp: dict) -> list[dict]:
        qs = [q for q in inp.get("queries", "").split("\n") if q]
        pages = []
        for q in qs:
            res = [{"title": f"{b} — official site", "url": site + "/", "description": f"{b} official store"},
                   {"title": f"{b} {prods[0]} : Amazon", "url": f"https://www.{mkt}/{handle}-{prods[0].lower().replace(' ', '-')}/dp/B0SYNTH001",
                    "description": "synthetic listing"},
                   {"title": f"{b} (@{handle}) • Instagram", "url": f"https://www.instagram.com/{handle}/", "description": ""},
                   {"title": f"{b} review r/IndianFood", "url": f"https://www.reddit.com/r/IndianFood/comments/synth01/{handle}_review/",
                    "description": ""},
                   {"title": f"{b} {prods[0]} honest review", "url": "https://www.youtube.com/watch?v=SYNTH0001", "description": ""},
                   {"title": f"{b} vs {comp}", "url": "https://blog.example/comparison", "description": ""}]
            if comp in q:
                res.append({"title": f"{comp} : Amazon", "url": f"https://www.{mkt}/x/dp/B0SYNTH002", "description": ""})
            pages.append({"_synthetic": True, "searchQuery": {"term": q}, "organicResults": res})
        return pages

    return {
        "apify/google-search-scraper": ActorScript(items=search, usage_usd=0.02),
        "apify/website-content-crawler": ActorScript(items=[
            {"_synthetic": True, "url": f"{site}/products/{p.lower().replace(' ', '-')}", "metadata": {"title": f"{b} {p} | {b}"},
             "text": f"{b} {p}. Synthetic product page."} for p in prods], usage_usd=0.02),
        "apify/instagram-scraper": ActorScript(items=[
            {"_synthetic": True, "url": f"https://www.instagram.com/p/SYNTH{i}/", "caption": f"New {prods[0]} drop", "commentsCount": 12}
            for i in range(3)], usage_usd=0.01),
        "apify/instagram-comment-scraper": ActorScript(items=lambda inp: [
            {**r, "ownerUsername": r["username"], "postUrl": inp["directUrls"][0]} for r in
            reviews("ig", 12, with_rating=False, product=prods[0])], usage_usd=0.02),
        # clearpath/reddit-search-scraper record shape: _type post|comment, permalink, threadUrl on comments
        "clearpath/reddit-search-scraper": ActorScript(items=[
            {**r, "_type": "comment" if i else "post", "body": r["text"], "author": r["username"],
             "createdAt": r["date"], "subreddit": "IndianFood", "postId": "synth01",
             **({"parentId": "t3_synth01", "threadUrl": f"https://www.reddit.com/r/IndianFood/comments/synth01/{handle}_review/",
                 "permalink": f"/r/IndianFood/comments/synth01/{handle}_review/c{i}/"} if i else
                {"title": f"{b} review?", "permalink": f"/r/IndianFood/comments/synth01/{handle}_review/"})}
            for i, r in enumerate(reviews("rd", 10, with_rating=False, product=prods[0]))], usage_usd=0.02,
            pricing_info=SYNTHETIC_REVIEWED_PRICING, billing_model="DEVELOPER"),
        "junglee/amazon-reviews-scraper": ActorScript(items=lambda inp: reviews(
            "az" + inp["productUrls"][0]["url"][-4:], 15, with_rating=True,
            product=prods[0] if "H001" in inp["productUrls"][0]["url"] else comp), usage_usd=0.05),
        "streamers/youtube-comments-scraper": ActorScript(items=[
            {**r, "cid": r["id"], "comment": r["text"], "author": r["username"], "pageUrl": "https://www.youtube.com/watch?v=SYNTH0001"}
            for r in reviews("yt", 8, with_rating=False, product=prods[0])], usage_usd=0.02),
    }
