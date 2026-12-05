"""Policy-enforcing HTTP fetcher: the only path by which consumer-intelligence code
reaches the network.

Enforced for every request (tests prove each rule):
* Network scope: with CI_LIVE_COLLECTION=disabled (the default) only loopback hosts
  (synthetic mock servers) are reachable. When enabled (requires a recorded approval),
  only the source's registered official API hosts or an approved allowlist domain.
* robots.txt (Protego) for allowlisted web sources, including Crawl-delay.
* Per-host token bucket (shared, in the database) and a circuit breaker that opens
  after repeated 401/403/429/5xx responses.
* Retry-After honoured; bounded backoff; response size cap; timeout.
* No proxies (environment ignored), no cookies, no Cookie/Proxy-Authorization headers,
  no login flows. Authorization is accepted only from a named secret for sources whose
  catalog entry requires an API key or the company's own OAuth token.
* Honest User-Agent.
"""
from __future__ import annotations

import ipaddress
import logging
import time
from dataclasses import dataclass, field
from datetime import timedelta
from http.cookiejar import DefaultCookiePolicy
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests

from agent_runtime.common import utcnow
from core.config import settings
from db.models import CIRateState

logger = logging.getLogger("apex.consumer_intel")
FORBIDDEN_HEADERS = {"cookie", "proxy-authorization", "proxy-connection"}
LOOPBACK_NAMES = {"localhost"}
CIRCUIT_THRESHOLD = 5
CIRCUIT_COOLDOWN = timedelta(minutes=30)
MAX_RETRY_AFTER_S = 120


class PolicyBlocked(Exception):
    """A request was refused by policy (scope, robots, approval, circuit). Never retried."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class AccessFailed(Exception):
    """The source refused or failed (4xx/5xx after retries)."""

    def __init__(self, code: str, status: Optional[int] = None):
        super().__init__(code)
        self.code, self.status = code, status


def is_loopback(host: str) -> bool:
    h = (host or "").strip("[]").lower()
    if h in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


@dataclass
class Scope:
    """What one collection run may reach."""
    api_hosts: tuple[str, ...] = ()           # catalog official hosts
    allowlisted_hosts: tuple[str, ...] = ()   # approved allowlist domains (host or host:port)
    obey_robots: bool = False
    min_interval_s: float = 1.0               # per-host politeness interval (token refill period)


@dataclass
class Response:
    status: int
    headers: dict
    content: bytes
    url: str

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        import json

        return json.loads(self.content)


class _NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False


@dataclass
class PoliteFetcher:
    db_factory: Callable                         # session factory for the shared rate/circuit state
    scope: Scope
    sleep: Callable[[float], None] = time.sleep
    clock: Callable = utcnow
    max_retries: int = 2
    requests_made: list = field(default_factory=list)
    _robots: dict = field(default_factory=dict)

    def __post_init__(self):
        self._session = requests.Session()
        self._session.trust_env = False            # ignore HTTP(S)_PROXY / netrc from the environment
        self._session.proxies = {}
        self._session.cookies.set_policy(_NoCookies())
        self._session.headers.update({"User-Agent": settings.CI_USER_AGENT, "Accept-Encoding": "gzip, deflate"})

    # ------------------------------------------------------------------ public
    def get(self, url: str, *, params: Optional[dict] = None, headers: Optional[dict] = None,
            bearer: Optional[str] = None) -> Response:
        return self._request("GET", url, params=params, headers=headers, bearer=bearer)

    def post_form(self, url: str, data: dict, *, basic: Optional[tuple[str, str]] = None,
                  headers: Optional[dict] = None) -> Response:
        """Form POST, used only for OAuth client-credential token exchanges."""
        return self._request("POST", url, data=data, headers=headers, basic=basic)

    def _request(self, method: str, url: str, *, params=None, data=None, headers=None, bearer=None,
                 basic=None) -> Response:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise PolicyBlocked("scheme_not_allowed")
        host = parts.netloc.lower()
        self._check_scope(parts.hostname or "", host)
        hdrs = {k: v for k, v in (headers or {}).items()}
        if any(k.lower() in FORBIDDEN_HEADERS for k in hdrs):
            raise PolicyBlocked("forbidden_header", "cookies and proxy headers are not allowed")
        if bearer and basic:
            raise PolicyBlocked("ambiguous_auth")
        if bearer:
            hdrs["Authorization"] = f"Bearer {bearer}"
        if basic:
            import base64

            hdrs["Authorization"] = "Basic " + base64.b64encode(f"{basic[0]}:{basic[1]}".encode()).decode()
        if self.scope.obey_robots:
            self._check_robots(parts)
        attempt = 0
        while True:
            self._acquire(host)
            resp = self._send(url, params, hdrs, method=method, data=data)
            self.requests_made.append(_redact(url))
            if resp.status < 400:
                self._record(host, ok=True)
                return resp
            self._record(host, ok=False)
            if resp.status in (401, 403):
                raise AccessFailed("access_denied", resp.status)
            if resp.status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                attempt += 1
                self.sleep(self._retry_after(resp, attempt))
                continue
            raise AccessFailed("rate_limited" if resp.status == 429 else "http_error", resp.status)

    # ------------------------------------------------------------------ rules
    def _check_scope(self, hostname: str, host: str) -> None:
        if settings.CI_LIVE_COLLECTION != "enabled" or not settings.CI_LIVE_COLLECTION_APPROVED_AT:
            if not is_loopback(hostname):
                raise PolicyBlocked("live_collection_disabled", "external hosts are refused until live collection "
                                                                "is approved")
            if not self._in_scope(hostname, host):
                raise PolicyBlocked("host_not_in_scope")
            return
        if not self._in_scope(hostname, host):
            raise PolicyBlocked("host_not_in_scope")

    def _in_scope(self, hostname: str, host: str) -> bool:
        allowed = {h.lower() for h in (*self.scope.api_hosts, *self.scope.allowlisted_hosts)}
        return host in allowed or hostname in allowed

    def _check_robots(self, parts) -> None:
        from protego import Protego

        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                r = self._send(origin + "/robots.txt", None, {})
                self.requests_made.append(origin + "/robots.txt")
                body = r.text if r.status < 400 else ("" if r.status == 404 else None)
            except requests.RequestException:
                body = None
            if body is None:   # robots.txt unreachable / forbidden: be conservative
                raise PolicyBlocked("robots_unavailable")
            self._robots[origin] = Protego.parse(body)
        rp = self._robots[origin]
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if not rp.can_fetch(path, settings.CI_USER_AGENT):
            raise PolicyBlocked("robots_disallow")
        delay = rp.crawl_delay(settings.CI_USER_AGENT)
        if delay:
            self.scope.min_interval_s = max(self.scope.min_interval_s, float(delay))

    def _retry_after(self, resp: Response, attempt: int) -> float:
        ra = resp.headers.get("retry-after") or resp.headers.get("Retry-After")
        if ra and str(ra).strip().isdigit():
            return min(float(ra), MAX_RETRY_AFTER_S)
        return min(2.0 ** attempt, MAX_RETRY_AFTER_S)

    # ------------------------------------------------------------------ shared politeness state
    def _acquire(self, host: str) -> None:
        db = self.db_factory()
        try:
            state = db.query(CIRateState).filter_by(host=host).with_for_update().first()
            now = self.clock()
            if state is None:
                state = CIRateState(host=host, tokens=1.0, updated_at=now, consecutive_failures=0)
                db.add(state)
            if state.open_until and state.open_until > now:
                db.rollback()
                raise PolicyBlocked("circuit_open", "too many recent failures for this host")
            interval = max(self.scope.min_interval_s, 0.001)
            elapsed = (now - state.updated_at).total_seconds()
            tokens = min(1.0, state.tokens + elapsed / interval)
            wait = 0.0 if tokens >= 1.0 else (1.0 - tokens) * interval
            state.tokens = max(0.0, tokens - 1.0) if wait == 0 else 0.0
            state.updated_at = now + timedelta(seconds=wait)
            db.commit()
        finally:
            db.close()
        if wait > 0:
            self.sleep(wait)

    def _record(self, host: str, ok: bool) -> None:
        db = self.db_factory()
        try:
            state = db.query(CIRateState).filter_by(host=host).with_for_update().first()
            if state is None:
                return
            if ok:
                state.consecutive_failures = 0
            else:
                state.consecutive_failures += 1
                if state.consecutive_failures >= CIRCUIT_THRESHOLD:
                    state.open_until = self.clock() + CIRCUIT_COOLDOWN
                    logger.warning("consumer-intel circuit opened host=%s", host)
            db.commit()
        finally:
            db.close()

    def _send(self, url, params, headers, method="GET", data=None) -> Response:
        r = self._session.request(method, url, params=params, data=data, headers=headers,
                                  timeout=settings.CI_REQUEST_TIMEOUT_SECONDS, allow_redirects=False, stream=True)
        try:
            chunks, size = [], 0
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > settings.CI_MAX_RESPONSE_BYTES:
                    raise PolicyBlocked("response_too_large")
                chunks.append(chunk)
        finally:
            r.close()
        if 300 <= r.status_code < 400:   # redirects are not followed: they could leave the approved scope
            raise PolicyBlocked("redirect_not_followed")
        return Response(r.status_code, dict(r.headers), b"".join(chunks), _redact(r.url))

    def permit(self, url: str) -> None:
        """Apply scope, robots and rate limiting for a request sent by another engine
        (the Playwright renderer) without sending it through this session."""
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise PolicyBlocked("scheme_not_allowed")
        self._check_scope(parts.hostname or "", parts.netloc.lower())
        if self.scope.obey_robots:
            self._check_robots(parts)
        self._acquire(parts.netloc.lower())


def _redact(url: str) -> str:
    """Scheme, host and path only: query strings may carry API keys."""
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}{p.path}"
