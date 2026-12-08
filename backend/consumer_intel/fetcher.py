"""Policy-enforcing HTTP fetcher: the only path by which consumer-intelligence code
reaches the network.

Enforced for every request (tests prove each rule):
* Network scope: with CI_LIVE_COLLECTION=disabled (the default) only loopback hosts
  (synthetic mock servers) are reachable, and only in development/test. When enabled
  (requires a recorded approval), only the source's registered official API hosts or an
  approved allowlist domain.
* Internal destinations (SSRF): outside development/test, every destination is resolved
  and refused unless ALL its addresses are public (no loopback, private, link-local,
  CGNAT, multicast, reserved, unspecified, IPv4-mapped/NAT64/6to4/Teredo forms of
  those). The connection is then made to the vetted address itself (pinned), so a
  second DNS answer (rebinding) can never redirect it.
* robots.txt (Protego) for allowlisted web sources, including Crawl-delay.
* Per-host token bucket (shared, in the database) and a circuit breaker that opens
  after repeated 401/403/429/5xx responses.
* Retry-After honoured; bounded backoff; response size cap; a per-read timeout and a total
  deadline per request (a slow server cannot hold a request open indefinitely).
* No proxies (environment ignored), no cookies, no Cookie/Proxy-Authorization headers,
  no login flows. Authorization is accepted only from a named secret for sources whose
  catalog entry requires an API key or the company's own OAuth token.
* Honest User-Agent.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from http.cookiejar import DefaultCookiePolicy
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import connection as _u3conn

from agent_runtime.common import utcnow
from consumer_intel import collection_policy as CP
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


DEV_ENVS = frozenset({"development", "test"})
NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def dev_environment() -> bool:
    return settings.APP_ENV in DEV_ENVS


def is_public_ip(value) -> bool:
    """True only for globally routable unicast addresses (embedded IPv4 forms checked)."""
    try:
        ip = ipaddress.ip_address(str(value).split("%")[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return is_public_ip(ip.sixtofour)
        if ip.teredo is not None:
            return False
        if any(ip in n for n in NAT64):
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return bool(ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                                      or ip.is_private or ip.is_unspecified))


def resolve_host(hostname: str) -> list[str]:
    """All addresses for a host (an IP literal resolves to itself)."""
    h = (hostname or "").strip("[]")
    try:
        return [str(ipaddress.ip_address(h.split("%")[0]))]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(h, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        raise PolicyBlocked("dns_resolution_failed") from None
    return list(dict.fromkeys(i[4][0] for i in infos))


def vet_destination(hostname: str) -> Optional[str]:
    """Return the vetted address to connect to (None for dev/test loopback, which needs no
    pin). Raises PolicyBlocked('internal_destination') for any non-public destination."""
    if is_loopback(hostname):
        if dev_environment():
            return None
        raise PolicyBlocked("internal_destination")
    addresses = resolve_host(hostname)
    if not addresses or not all(is_public_ip(a) for a in addresses):
        raise PolicyBlocked("internal_destination")
    return addresses[0]


class _PinnedAdapter(HTTPAdapter):
    """Connects to the address vetted for the request's host; the hostname is kept for
    the Host header and TLS (SNI and certificate verification)."""

    def __init__(self):
        super().__init__(max_retries=0)
        self.pins: dict[str, str] = {}

    def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
        pool = super().get_connection_with_tls_context(request, verify, proxies=proxies, cert=cert)
        host = (urlsplit(request.url).hostname or "").lower()
        base = pool.__dict__.get("_apex_base_cls") or pool.ConnectionCls
        pool._apex_base_cls = base
        ip = self.pins.get(host)
        pool.ConnectionCls = _pinned_connection_cls(base, ip)
        return pool


# Sockets opened by the request running on this thread, so its deadline watchdog can end it (see _send).
_open_sockets = threading.local()


def _pinned_connection_cls(base, ip: Optional[str]):
    """Connect to the vetted address (when pinned) and record the socket for the deadline watchdog."""
    class Pinned(base):
        def _new_conn(self):
            if ip:
                sock = _u3conn.create_connection((ip, self.port), self.timeout, source_address=self.source_address,
                                                 socket_options=self.socket_options)
            else:
                sock = super()._new_conn()
            reg = getattr(_open_sockets, "items", None)
            if reg is not None:
                reg.append(sock)
            return sock
    return Pinned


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
        self._adapter = _PinnedAdapter()
        self._session.mount("http://", self._adapter)
        self._session.mount("https://", self._adapter)

    @property
    def pins(self) -> dict:
        """hostname -> vetted address, for engines that connect on their own (Scrapy, Chromium)."""
        return dict(self._adapter.pins)

    # ------------------------------------------------------------------ public
    def get(self, url: str, *, params: Optional[dict] = None, headers: Optional[dict] = None,
            bearer: Optional[str] = None) -> Response:
        return self._request("GET", url, params=params, headers=headers, bearer=bearer)

    def post_form(self, url: str, data: dict, *, basic: Optional[tuple[str, str]] = None,
                  headers: Optional[dict] = None) -> Response:
        """Form POST, used only for OAuth client-credential token exchanges."""
        return self._request("POST", url, data=data, headers=headers, basic=basic)

    def post_json(self, url: str, body, *, params: Optional[dict] = None, bearer: Optional[str] = None,
                  headers: Optional[dict] = None) -> Response:
        """JSON POST (Apify run start / abort). Same policy as every other request."""
        import json as _json

        hdrs = {"Content-Type": "application/json", **(headers or {})}
        # never retried: repeating a run-start could start (and pay for) a second run
        return self._request("POST", url, params=params, data=_json.dumps(body).encode(), headers=hdrs,
                             bearer=bearer, retry=False)

    def _request(self, method: str, url: str, *, params=None, data=None, headers=None, bearer=None,
                 basic=None, retry: bool = True) -> Response:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise PolicyBlocked("scheme_not_allowed")
        if parts.username is not None or parts.password is not None:
            raise PolicyBlocked("credentials_in_url")         # credentials only via named secrets
        if not CP.LEGACY_APIFY_LIVE_STARTS and CP.is_apify_run_start(method, url):
            # the older connectors' transport never starts a paid Apify run (collection policy, 2026-12-07)
            raise PolicyBlocked(CP.LEGACY_APIFY_DISABLED_CODE, CP.LEGACY_APIFY_DISABLED_REASON)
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
        self._vet(parts.hostname or "")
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
            if resp.status == 402:
                raise AccessFailed("payment_required", 402)
            if retry and resp.status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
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
            if not dev_environment():
                raise PolicyBlocked("internal_destination")
            if not self._in_scope(hostname, host):
                raise PolicyBlocked("host_not_in_scope")
            return
        if not self._in_scope(hostname, host):
            raise PolicyBlocked("host_not_in_scope")

    def _vet(self, hostname: str) -> None:
        ip = vet_destination(hostname)           # re-resolved and re-vetted for every request
        if ip:
            self._adapter.pins[hostname.lower()] = ip
        else:
            self._adapter.pins.pop(hostname.lower(), None)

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
            except (requests.RequestException, AccessFailed):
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
            now = self.clock()
            # Create the host row idempotently: concurrent workers must not race on the insert.
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            if db.bind.dialect.name == "postgresql":
                db.execute(pg_insert(CIRateState).values(host=host, tokens=1.0, updated_at=now, consecutive_failures=0)
                           .on_conflict_do_nothing(index_elements=["host"]))
            state = db.query(CIRateState).filter_by(host=host).with_for_update().first()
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
        """One request, bounded twice: each read waits at most CI_REQUEST_TIMEOUT_SECONDS, and the whole request
        (connect, headers and body) at most CI_REQUEST_DEADLINE_SECONDS. A server that sends a byte just before each
        read timeout would otherwise hold the request open indefinitely. At the deadline a watchdog shuts the
        request's sockets down, which ends any blocked read at once."""
        sockets: list = []
        expired = threading.Event()

        def _expire():
            expired.set()
            for sock in list(sockets):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        _open_sockets.items = sockets
        watchdog = threading.Timer(settings.CI_REQUEST_DEADLINE_SECONDS, _expire)
        watchdog.daemon = True
        watchdog.start()
        try:
            return self._send_once(url, params, headers, method, data, sockets, expired)
        finally:
            watchdog.cancel()
            _open_sockets.items = None

    def _send_once(self, url, params, headers, method, data, sockets, expired) -> Response:
        try:
            r = self._session.request(method, url, params=params, data=data, headers=headers,
                                      timeout=settings.CI_REQUEST_TIMEOUT_SECONDS, allow_redirects=False,
                                      stream=True)
        except requests.RequestException as exc:
            if expired.is_set():
                raise AccessFailed("deadline_exceeded") from None
            # requests' messages embed the full URL (query strings may hold API keys): drop them
            raise AccessFailed("network_error:" + type(exc).__name__) from None
        conn = getattr(r.raw, "_connection", None)          # a pooled connection opened by an earlier request
        if conn is not None and getattr(conn, "sock", None) is not None:
            sockets.append(conn.sock)
            if expired.is_set():
                _shutdown(conn.sock)
        try:
            chunks, size = [], 0
            try:
                for chunk in r.iter_content(65536):
                    size += len(chunk)
                    if size > settings.CI_MAX_RESPONSE_BYTES:
                        raise PolicyBlocked("response_too_large")
                    chunks.append(chunk)
            except (requests.RequestException, OSError) as exc:
                if expired.is_set():
                    raise AccessFailed("deadline_exceeded") from None
                raise AccessFailed("network_error:" + type(exc).__name__) from None
            if expired.is_set():                            # the body ended because the watchdog cut it
                raise AccessFailed("deadline_exceeded")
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
        if parts.username is not None or parts.password is not None:
            raise PolicyBlocked("credentials_in_url")
        self._check_scope(parts.hostname or "", parts.netloc.lower())
        self._vet(parts.hostname or "")
        if self.scope.obey_robots:
            self._check_robots(parts)
        self._acquire(parts.netloc.lower())


def _shutdown(sock) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _redact(url: str) -> str:
    """Scheme, host[:port] and path only: query strings and userinfo may carry keys."""
    from consumer_intel.secrets_guard import redact_text

    p = urlsplit(url)
    host = p.hostname or ""
    host = f"[{host}]" if ":" in host else host
    return redact_text(f"{p.scheme}://{host}{':' + str(p.port) if p.port else ''}{p.path}")
