"""Apify API v2 client (production): authentication, Actor runs, polling, datasets, retries.

Endpoints used (Apify API v2):
  GET  /v2/users/me                                    authentication check
  GET  /v2/store?search=&limit=                        Actor discovery in the Apify Store
  GET  /v2/acts/{actorId}                              Actor metadata (pricing, versions)
  POST /v2/acts/{actorId}/runs?timeout&memory&maxItems&maxTotalChargeUsd   start a run (body = Actor input)
  GET  /v2/actor-runs/{runId}?waitForFinish=N          run status (long-poll up to N seconds)
  POST /v2/actor-runs/{runId}/abort                    cancel
  GET  /v2/datasets/{datasetId}/items?offset&limit&clean=true&format=json   dataset pages

LIVE STATUS: implemented against the documented API; NOT yet verified against the live service from this
build environment (api.apify.com is unreachable from it). `python -m scripts.apify_live_test` verifies it.

The token is read from APIFY_API_TOKEN (APIFY_TOKEN accepted for compatibility), sent only in the
Authorization header, and never logged, returned or stored. Transient failures (connection errors, 408,
429, 5xx) are retried with exponential backoff; every response is shape-checked and a mismatch raises
ApifyContractError rather than being treated as success.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional, Protocol
from urllib.parse import quote

logger = logging.getLogger("apex.apify")
TOKEN_ENVS = ("APIFY_API_TOKEN", "APIFY_TOKEN")
DEFAULT_BASE = "https://api.apify.com"
TERMINAL = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}
RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}


class ApifyConfigError(RuntimeError):
    """Apify is not configured (no token). Raised before any network call."""


class ApifyHTTPError(RuntimeError):
    def __init__(self, status: int, code: str, message: str, retryable: bool):
        super().__init__(f"HTTP {status} {code}: {message}")
        self.status, self.code, self.retryable = status, code, retryable


class ApifyContractError(ValueError):
    """A response did not have the documented shape."""


def token_from_env() -> Optional[str]:
    for k in TOKEN_ENVS:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    return None


def token_configured() -> bool:
    return token_from_env() is not None


def actor_path_id(actor_id: str) -> str:
    """'username/actor-name' or 'username~actor-name' -> 'username~actor-name' (URL form)."""
    return quote(actor_id.replace("/", "~"), safe="~")


class Transport(Protocol):
    def request(self, method: str, url: str, *, params: Optional[dict], json_body, headers: dict,
                timeout_s: float) -> tuple[int, object]:
        """Returns (http status, parsed JSON body or None)."""


class RequestsTransport:
    def __init__(self):
        import requests

        self._s = requests.Session()
        self._exc = requests.RequestException

    def request(self, method, url, *, params, json_body, headers, timeout_s):
        try:
            r = self._s.request(method, url, params=params, json=json_body, headers=headers, timeout=timeout_s)
        except self._exc as e:   # connection error / timeout: retryable, no detail that could carry secrets
            raise ApifyHTTPError(0, "connection_error", type(e).__name__, True) from None
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body


@dataclass
class RunInfo:
    run_id: str
    status: str
    dataset_id: Optional[str]
    usage_usd: Optional[float]
    status_message: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL


def _data(body) -> dict:
    if not isinstance(body, dict) or not isinstance(body.get("data"), dict):
        raise ApifyContractError("expected {'data': {...}}")
    return body["data"]


def _run(d: dict) -> RunInfo:
    if not isinstance(d.get("id"), str) or not isinstance(d.get("status"), str):
        raise ApifyContractError("run without id/status")
    usage = d.get("usageTotalUsd")
    return RunInfo(d["id"], d["status"], d.get("defaultDatasetId") if isinstance(d.get("defaultDatasetId"), str) else None,
                   float(usage) if isinstance(usage, (int, float)) and not isinstance(usage, bool) else None,
                   d.get("statusMessage") if isinstance(d.get("statusMessage"), str) else None,
                   d.get("startedAt"), d.get("finishedAt"), d)


class ApifyApi:
    def __init__(self, token: Optional[str] = None, *, transport: Optional[Transport] = None, base: str = DEFAULT_BASE,
                 max_retries: int = 3, backoff_s: float = 1.0, timeout_s: float = 60.0,
                 sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic):
        tok = token if token is not None else token_from_env()
        if not tok:
            raise ApifyConfigError("APIFY_API_TOKEN is not set: live Apify collection is unavailable")
        self._token = tok
        self.t = transport or RequestsTransport()
        self.base = base.rstrip("/")
        self.max_retries, self.backoff_s, self.timeout_s = max_retries, backoff_s, timeout_s
        self.sleep, self.monotonic = sleep, monotonic
        self.calls = 0

    def __repr__(self) -> str:
        return f"ApifyApi(base={self.base!r}, token=<redacted>)"

    # ------------------------------------------------------------------ transport with retries
    def _request(self, method: str, path: str, *, params: Optional[dict] = None, json_body=None):
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        last: Optional[ApifyHTTPError] = None
        for attempt in range(self.max_retries + 1):
            self.calls += 1
            try:
                status, body = self.t.request(method, f"{self.base}{path}", params=params, json_body=json_body,
                                              headers=headers, timeout_s=self.timeout_s)
            except ApifyHTTPError as e:
                last = e
            else:
                if 200 <= status < 300:
                    return body
                err = body.get("error") if isinstance(body, dict) else None
                code = (err or {}).get("type") if isinstance(err, dict) else None
                msg = (err or {}).get("message") if isinstance(err, dict) else None
                last = ApifyHTTPError(status, str(code or "http_error"), str(msg or "")[:300], status in RETRYABLE_HTTP)
                if status in (401, 403):
                    last.code = "authentication_failed" if status == 401 else (code or "forbidden")
            if not last.retryable or attempt == self.max_retries:
                raise last
            delay = self.backoff_s * (2 ** attempt)
            logger.info("apify %s %s retry %d after %s (%.1fs)", method, path.split("?")[0], attempt + 1, last.code, delay)
            self.sleep(delay)
        raise last  # pragma: no cover

    # ------------------------------------------------------------------ API
    def me(self) -> dict:
        d = _data(self._request("GET", "/v2/users/me"))
        return {"username": d.get("username"), "plan": (d.get("plan") or {}).get("id") if isinstance(d.get("plan"), dict) else None}

    def store_search(self, query: str, limit: int = 10) -> list[dict]:
        d = _data(self._request("GET", "/v2/store", params={"search": query, "limit": int(limit)}))
        items = d.get("items")
        if not isinstance(items, list):
            raise ApifyContractError("store search without items")
        out = []
        for it in items:
            if isinstance(it, dict):
                out.append({"id": f"{it.get('username')}/{it.get('name')}", "title": it.get("title"),
                            "description": it.get("description"),
                            "pricing": (it.get("currentPricingInfo") or {}).get("pricingModel")
                            if isinstance(it.get("currentPricingInfo"), dict) else None})
        return out

    def actor(self, actor_id: str) -> dict:
        return _data(self._request("GET", f"/v2/acts/{actor_path_id(actor_id)}"))

    def start_run(self, actor_id: str, run_input: dict, *, max_items: int, timeout_s: int, memory_mb: int,
                  max_charge_usd: float) -> RunInfo:
        params = {"timeout": int(timeout_s), "memory": int(memory_mb), "maxItems": int(max_items),
                  "maxTotalChargeUsd": f"{max_charge_usd:.4f}"}
        return _run(_data(self._request("POST", f"/v2/acts/{actor_path_id(actor_id)}/runs", params=params,
                                        json_body=run_input)))

    def get_run(self, run_id: str, wait_s: int = 0) -> RunInfo:
        params = {"waitForFinish": int(wait_s)} if wait_s else None
        return _run(_data(self._request("GET", f"/v2/actor-runs/{quote(run_id, safe='')}", params=params)))

    def abort_run(self, run_id: str) -> RunInfo:
        return _run(_data(self._request("POST", f"/v2/actor-runs/{quote(run_id, safe='')}/abort")))

    def wait_for_run(self, run_id: str, *, deadline_s: float, poll_s: int = 10) -> RunInfo:
        """Poll until the run is terminal or the local deadline passes (then the run is aborted)."""
        end = self.monotonic() + deadline_s
        info = self.get_run(run_id)
        while not info.terminal:
            left = end - self.monotonic()
            if left <= 0:
                try:
                    info = self.abort_run(run_id)
                except (ApifyHTTPError, ApifyContractError):
                    pass
                info.status_message = "aborted by Apex: local runtime limit reached"
                if not info.terminal:
                    info.status = "ABORTED"
                return info
            info = self.get_run(run_id, wait_s=int(min(poll_s, max(1, left))))
        return info

    def dataset_items(self, dataset_id: str, *, max_items: int, page_size: int = 250) -> Iterator[dict]:
        """Paginate the dataset (offset/limit) up to max_items. Non-object entries raise ApifyContractError."""
        offset = 0
        while offset < max_items:
            limit = min(page_size, max_items - offset)
            body = self._request("GET", f"/v2/datasets/{quote(dataset_id, safe='')}/items",
                                 params={"offset": offset, "limit": limit, "clean": "true", "format": "json"})
            if not isinstance(body, list):
                raise ApifyContractError("dataset items must be a JSON array")
            if not body:
                return
            for it in body:
                if not isinstance(it, dict):
                    raise ApifyContractError("dataset item is not an object")
                yield it
            offset += len(body)
            if len(body) < limit:
                return
