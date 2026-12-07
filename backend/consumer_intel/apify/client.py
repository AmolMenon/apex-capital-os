"""Minimal Apify API v2 client over the policy-enforcing PoliteFetcher.

Every call therefore inherits the live-collection gate, host scope (api.apify.com only),
internal-destination blocking with DNS pinning, rate limiting, the circuit breaker and
URL redaction. The token is sent only as an Authorization: Bearer header, never in a
URL. The official apify-client library is deliberately not used: it would bypass the
fetcher.

API CONTRACT STATUS: UNVERIFIED. The endpoints and fields below follow Apify's API v2
as known at build time; apify.com and docs.apify.com were unreachable from the build
environment, so they could not be checked. Each response is shape-checked: a mismatch
raises ApifyContractError (reported as a contract violation, never silent success).
Confirm against docs.apify.com before activation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

from consumer_intel import collection_policy as CP
from consumer_intel.apify.credentials import ApifyToken
from consumer_intel.fetcher import PoliteFetcher, PolicyBlocked

DEFAULT_BASE = "https://api.apify.com"
TERMINAL = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}
RUNNING = {"READY", "RUNNING", "TIMING-OUT", "ABORTING"}
PAGE_LIMIT = 1000


class ApifyContractError(ValueError):
    """An Apify response did not have the expected shape."""


@dataclass
class RunInfo:
    run_id: str
    status: str
    dataset_id: Optional[str]
    usage_usd: Optional[float]


def _data(resp) -> dict:
    body = resp.json()
    if not isinstance(body, dict) or not isinstance(body.get("data"), dict):
        raise ApifyContractError("expected {'data': {...}}")
    return body["data"]


def _run(d: dict) -> RunInfo:
    if not isinstance(d.get("id"), str) or not isinstance(d.get("status"), str):
        raise ApifyContractError("run without id/status")
    usage = d.get("usageTotalUsd")
    return RunInfo(d["id"], d["status"], d.get("defaultDatasetId"),
                   float(usage) if isinstance(usage, (int, float)) else None)


class ApifyClient:
    def __init__(self, fetcher: PoliteFetcher, token: ApifyToken, base: str = DEFAULT_BASE):
        self.f, self._token, self.base = fetcher, token, base.rstrip("/")

    def _get(self, path: str, params: Optional[dict] = None):
        return self.f.get(f"{self.base}{path}", params=params, bearer=self._token.reveal())

    def limits(self) -> tuple[float, Optional[float]]:
        """(monthly usage so far in USD, account's max monthly usage in USD or None)."""
        d = _data(self._get("/v2/users/me/limits"))
        cur, lim = d.get("current") or {}, d.get("limits") or {}
        usage = cur.get("monthlyUsageUsd")
        if not isinstance(usage, (int, float)):
            raise ApifyContractError("limits without current.monthlyUsageUsd")
        cap = lim.get("maxMonthlyUsageUsd")
        return float(usage), (float(cap) if isinstance(cap, (int, float)) else None)

    def actor_pricing(self, actor_id: str) -> Optional[str]:
        """Apify's current pricing model for the Actor (latest pricingInfos entry), or None
        when the Actor publishes no pricing information."""
        d = _data(self._get(f"/v2/acts/{quote(actor_id, safe='~')}"))
        infos = d.get("pricingInfos")
        if infos is None:
            return None
        if not isinstance(infos, list) or not all(isinstance(i, dict) for i in infos):
            raise ApifyContractError("pricingInfos must be a list of objects")
        if not infos:
            return None
        latest = infos[-1].get("pricingModel")
        if not isinstance(latest, str):
            raise ApifyContractError("pricingInfos entry without pricingModel")
        return latest

    def start_run(self, actor_id: str, build: str, run_input: dict, *, timeout_s: int, memory_mb: int,
                  max_items: int, max_charge_usd: float) -> RunInfo:
        if not CP.LEGACY_APIFY_LIVE_STARTS:                    # refused here too, without any request
            raise PolicyBlocked(CP.LEGACY_APIFY_DISABLED_CODE, CP.LEGACY_APIFY_DISABLED_REASON)
        params = {"build": build, "timeout": int(timeout_s), "memory": int(memory_mb), "maxItems": int(max_items),
                  "maxTotalChargeUsd": f"{max_charge_usd:.4f}"}
        resp = self.f.post_json(f"{self.base}/v2/acts/{quote(actor_id, safe='~')}/runs", run_input, params=params,
                                bearer=self._token.reveal())
        return _run(_data(resp))

    def get_run(self, run_id: str) -> RunInfo:
        return _run(_data(self._get(f"/v2/actor-runs/{quote(run_id, safe='')}")))

    def abort_run(self, run_id: str) -> RunInfo:
        resp = self.f.post_json(f"{self.base}/v2/actor-runs/{quote(run_id, safe='')}/abort", {},
                                bearer=self._token.reveal())
        return _run(_data(resp))

    def dataset_page(self, dataset_id: str, offset: int, limit: int = PAGE_LIMIT) -> list[dict]:
        resp = self._get(f"/v2/datasets/{quote(dataset_id, safe='')}/items",
                         {"format": "json", "clean": "true", "offset": int(offset), "limit": int(limit)})
        items = resp.json()
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ApifyContractError("dataset items must be a JSON array of objects")
        return items
