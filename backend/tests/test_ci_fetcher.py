"""Consumer intelligence: the policy-enforcing fetcher against a loopback mock server.
Every rule in consumer_intel/fetcher.py is proven here; a socket guard fails any
non-loopback connection attempt."""
from datetime import datetime, timedelta

import pytest

from consumer_intel.fetcher import AccessFailed, PoliteFetcher, PolicyBlocked, Scope
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.support.ci_mock import MockServer, json_ok, robots, socket_guard


class FakeTime:
    def __init__(self):
        self.now = datetime(2026, 3, 1, 12, 0, 0)
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += timedelta(seconds=s)


@pytest.fixture
def guard():
    with socket_guard() as attempts:
        yield attempts
    assert not attempts


@pytest.fixture
def srv(guard):
    with MockServer() as s:
        yield s


def fetcher(srv, t=None, **scope):
    t = t or FakeTime()
    sc = Scope(api_hosts=(srv.host,), **scope)
    return PoliteFetcher(TestingSessionLocal, sc, sleep=t.sleep, clock=t.clock), t


def test_loopback_request_with_honest_user_agent_and_no_cookies(srv):
    srv.route("/a", (200, {"Set-Cookie": "sid=abc; Path=/"}, {"ok": 1}))
    srv.route("/b", json_ok({"ok": 2}))
    f, _ = fetcher(srv)
    assert f.get(f"{srv.base}/a").json() == {"ok": 1}
    f.get(f"{srv.base}/b")
    req = srv.requests_to("/b")[0]
    assert "cookie" not in req["headers"]
    assert req["headers"]["user-agent"] == settings.CI_USER_AGENT


def test_external_hosts_refused_while_live_collection_disabled(guard):
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=("www.googleapis.com",)))
    with pytest.raises(PolicyBlocked) as e:
        f.get("https://www.googleapis.com/youtube/v3/videos")
    assert e.value.code == "live_collection_disabled"
    assert f.requests_made == []


def test_enabled_without_approval_is_still_disabled(guard, monkeypatch):
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION", "enabled")
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION_APPROVED_AT", None)
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=("hn.algolia.com",)))
    with pytest.raises(PolicyBlocked) as e:
        f.get("https://hn.algolia.com/api/v1/search")
    assert e.value.code == "live_collection_disabled"


def test_out_of_scope_host_refused_even_when_live(guard, monkeypatch):
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION", "enabled")
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION_APPROVED_AT", "2026-01-01")
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=("hn.algolia.com",)))
    with pytest.raises(PolicyBlocked) as e:
        f.get("https://other.example.test/x")
    assert e.value.code == "host_not_in_scope"


def test_loopback_port_outside_scope_refused(srv):
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked) as e:
        f.get("http://127.0.0.1:1/x")
    assert e.value.code == "host_not_in_scope"


def test_non_http_scheme_and_forbidden_headers(srv):
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked):
        f.get("file:///etc/passwd")
    for h in ("Cookie", "Proxy-Authorization"):
        with pytest.raises(PolicyBlocked) as e:
            f.get(f"{srv.base}/a", headers={h: "x"})
        assert e.value.code == "forbidden_header"


def test_proxy_environment_is_ignored(srv, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://203.0.113.9:3128")
    monkeypatch.setenv("http_proxy", "http://203.0.113.9:3128")
    srv.route("/p", json_ok({"direct": True}))
    f, _ = fetcher(srv)
    assert f.get(f"{srv.base}/p").json() == {"direct": True}       # socket guard: no proxy connection


def test_retry_after_honoured_then_success(srv):
    calls = []

    def flaky(req):
        calls.append(1)
        return (429, {"Retry-After": "7"}, {"e": 1}) if len(calls) == 1 else (200, {}, {"ok": 1})
    srv.route("/r", flaky)
    f, t = fetcher(srv)
    assert f.get(f"{srv.base}/r").json() == {"ok": 1}
    assert 7 in t.sleeps


def test_persistent_429_fails_after_bounded_retries(srv):
    srv.route("/r", (429, {"Retry-After": "100000"}, {}))
    f, t = fetcher(srv)
    with pytest.raises(AccessFailed) as e:
        f.get(f"{srv.base}/r")
    assert e.value.code == "rate_limited" and len(srv.requests_to("/r")) == 3
    assert max(t.sleeps) <= 120                                        # Retry-After is capped


def test_403_is_not_retried(srv):
    srv.route("/d", (403, {}, {}))
    f, _ = fetcher(srv)
    with pytest.raises(AccessFailed) as e:
        f.get(f"{srv.base}/d")
    assert e.value.status == 403 and len(srv.requests_to("/d")) == 1


def test_circuit_breaker_opens_after_repeated_failures(srv):
    srv.route("/d", (403, {}, {}))
    f, t = fetcher(srv)
    for _ in range(5):
        with pytest.raises(AccessFailed):
            f.get(f"{srv.base}/d")
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/d")
    assert e.value.code == "circuit_open" and len(srv.requests_to("/d")) == 5
    t.now += timedelta(minutes=31)
    srv.route("/d", json_ok({"ok": 1}))
    assert f.get(f"{srv.base}/d").json() == {"ok": 1}                   # closes after the cooldown


def test_redirects_are_not_followed(srv):
    srv.route("/redir", (302, {"Location": "http://198.51.100.7/elsewhere"}, b""))
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/redir")
    assert e.value.code == "redirect_not_followed"


def test_oversized_response_refused(srv, monkeypatch):
    monkeypatch.setattr(settings, "CI_MAX_RESPONSE_BYTES", 1000)
    srv.route("/big", (200, {}, b"x" * 5000))
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/big")
    assert e.value.code == "response_too_large"


def test_token_bucket_spaces_requests_per_host(srv):
    srv.route("/t", json_ok({}))
    f, t = fetcher(srv, min_interval_s=2.0)
    for _ in range(3):
        f.get(f"{srv.base}/t")
    assert sum(t.sleeps) >= 3.9                       # two waits of ~2s after the first request


def test_robots_disallow_and_crawl_delay(srv):
    srv.route("/robots.txt", robots("User-agent: *\nDisallow: /private\nCrawl-delay: 9\n"))
    srv.route("/public", (200, {"Content-Type": "text/html"}, "<p>ok</p>"))
    t = FakeTime()
    f = PoliteFetcher(TestingSessionLocal, Scope(allowlisted_hosts=(srv.host,), obey_robots=True),
                      sleep=t.sleep, clock=t.clock)
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/private/x")
    assert e.value.code == "robots_disallow" and not srv.requests_to("/private/x")
    f.get(f"{srv.base}/public")
    assert f.scope.min_interval_s == 9.0


def test_robots_unavailable_blocks_crawling(srv):
    srv.route("/robots.txt", (503, {}, b""))
    f = PoliteFetcher(TestingSessionLocal, Scope(allowlisted_hosts=(srv.host,), obey_robots=True))
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/x")
    assert e.value.code == "robots_unavailable"


def test_missing_robots_allows(srv):
    srv.route("/x", (200, {}, b"ok"))
    f = PoliteFetcher(TestingSessionLocal, Scope(allowlisted_hosts=(srv.host,), obey_robots=True),
                      sleep=lambda s: None)
    assert f.get(f"{srv.base}/x").status == 200


def test_query_strings_with_keys_are_redacted_from_request_log(srv):
    srv.route("/k", json_ok({}))
    f, _ = fetcher(srv)
    f.get(f"{srv.base}/k", params={"key": "SYNTHETIC-SECRET"})
    assert f.requests_made == [f"{srv.base}/k"]
    assert all("SYNTHETIC-SECRET" not in r for r in f.requests_made)


# ------------------------------------------------------------------ SSRF / internal destinations
def _staging_live(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION", "enabled")
    monkeypatch.setattr(settings, "CI_LIVE_COLLECTION_APPROVED_AT", "2026-12-01")


def test_loopback_refused_in_staging_even_with_live_collection_disabled(srv, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/x")
    assert e.value.code == "internal_destination" and srv.log == []


@pytest.mark.parametrize("target", ["http://169.254.169.254/latest/meta-data/", "http://10.0.0.8/admin",
                                    "http://[::1]:8080/", "http://[fd00::5]/", "http://[::ffff:127.0.0.1]/",
                                    "http://0.0.0.0/"])
def test_internal_literals_refused_when_live_in_staging(guard, monkeypatch, target):
    _staging_live(monkeypatch)
    from urllib.parse import urlsplit
    p = urlsplit(target)
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=(p.netloc, p.hostname)))
    with pytest.raises(PolicyBlocked) as e:
        f.get(target)
    assert e.value.code == "internal_destination"


def test_hostname_resolving_to_private_address_refused(guard, monkeypatch):
    from tests.test_ci_units import _fake_dns
    _staging_live(monkeypatch)
    _fake_dns(monkeypatch, {"api.evil.example.test": ["93.184.216.34", "10.0.0.9"]})
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=("api.evil.example.test",)))
    with pytest.raises(PolicyBlocked) as e:
        f.get("https://api.evil.example.test/x")
    assert e.value.code == "internal_destination"


def test_dns_rebinding_cannot_redirect_a_vetted_connection(srv, monkeypatch):
    """The first answer is vetted and the socket is connected to THAT address (pinned);
    the HTTP library never resolves the name again. A later rebinding answer (internal)
    is re-vetted on the next request and refused."""
    import consumer_intel.fetcher as F
    from tests.test_ci_units import _fake_dns

    _staging_live(monkeypatch)
    # Treat the loopback mock as if it were the public address the name first resolves to.
    real_public = F.is_public_ip
    monkeypatch.setattr(F, "is_public_ip", lambda ip: ip == "127.0.0.1" or real_public(ip))
    monkeypatch.setattr(F, "is_loopback", lambda h: False)
    calls = _fake_dns(monkeypatch, {"rebind.example.test": [["127.0.0.1"], ["10.0.0.9"]]})
    srv.route("/x", json_ok({"ok": 1}))
    host = f"rebind.example.test:{srv.port}"
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=(host,)), sleep=lambda s: None)
    assert f.get(f"http://{host}/x").json() == {"ok": 1}
    assert calls == ["rebind.example.test"]                       # resolved once, by the policy only
    assert srv.requests_to("/x")[0]["headers"]["host"] == host     # Host header keeps the name
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"http://{host}/x")
    assert e.value.code == "internal_destination" and len(srv.requests_to("/x")) == 1


@pytest.mark.parametrize("location", ["http://169.254.169.254/latest/meta-data/", "http://[::1]/",
                                      "http://10.0.0.1/", "http://internal.example.test/"])
def test_redirects_to_internal_destinations_are_never_followed(srv, location):
    srv.route("/r", (301, {"Location": location}, b""))
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"{srv.base}/r")
    assert e.value.code == "redirect_not_followed" and len(srv.log) == 1


# ------------------------------------------------------------------ credential leakage
def test_network_errors_never_carry_urls_or_keys(guard):
    import socket as _s
    sock = _s.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()                                                  # nothing listens: connection refused
    f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=(f"127.0.0.1:{port}",)), sleep=lambda s: None)
    with pytest.raises(AccessFailed) as e:
        f.get(f"http://127.0.0.1:{port}/v3/videos", params={"key": "SYNTHETIC-KEY-123"})
    assert "SYNTHETIC-KEY-123" not in str(e.value) and "127.0.0.1" not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__
    assert e.value.code.startswith("network_error")


def test_credentials_in_urls_are_refused_and_never_logged(srv):
    f, _ = fetcher(srv)
    with pytest.raises(PolicyBlocked) as e:
        f.get(f"http://user:pw@{srv.host}/u")
    assert e.value.code == "credentials_in_url" and srv.log == [] and f.requests_made == []
    from consumer_intel.fetcher import _redact
    assert _redact(f"http://user:pw@{srv.host}/u?key=1") == f"{srv.base}/u"


# ------------------------------------------------------------------ total deadline (M10, closes L6)
class _DripServer:
    """Loopback server that sends one byte at a time, each well inside the per-read timeout."""

    def __init__(self, phase):
        import socket as _s
        import threading as _t

        self.phase, self.stop = phase, _t.Event()
        self.sock = _s.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.thread = _t.Thread(target=self._serve, daemon=True)

    def _serve(self):
        import time as _time

        self.sock.settimeout(0.2)
        while not self.stop.is_set():
            try:
                c, _ = self.sock.accept()
            except OSError:
                continue
            try:
                req = c.recv(65536)
                if req.startswith(b"GET /robots.txt"):     # robots.txt answers at once (missing: crawling allowed)
                    c.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    continue
                head = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 100000\r\n\r\n"
                if self.phase == "body":
                    c.sendall(head)
                    payload = b"x" * 100000
                else:                                   # headers dripped one byte at a time
                    payload = head + b"x" * 100000
                for i in range(len(payload)):
                    if self.stop.is_set():
                        break
                    c.sendall(payload[i:i + 1])
                    _time.sleep(0.05)
            except OSError:
                pass
            finally:
                c.close()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.sock.close()
        self.thread.join(timeout=5)


@pytest.mark.parametrize("phase", ["body", "headers"])
def test_a_slow_drip_server_cannot_hold_a_request_past_the_total_deadline(guard, monkeypatch, phase):
    import time as _time

    monkeypatch.setattr(settings, "CI_REQUEST_TIMEOUT_SECONDS", 2.0)     # each byte arrives well inside this
    monkeypatch.setattr(settings, "CI_REQUEST_DEADLINE_SECONDS", 0.8)
    with _DripServer(phase) as d:
        f = PoliteFetcher(TestingSessionLocal, Scope(api_hosts=(f"127.0.0.1:{d.port}",)), sleep=lambda s: None)
        t0 = _time.monotonic()
        with pytest.raises(AccessFailed) as e:
            f.get(f"http://127.0.0.1:{d.port}/slow")
        elapsed = _time.monotonic() - t0
    assert e.value.code == "deadline_exceeded"
    assert elapsed < 2.5, elapsed                      # ended by the deadline, not by a read timeout


def test_a_normal_response_is_unaffected_by_the_deadline(srv, monkeypatch):
    monkeypatch.setattr(settings, "CI_REQUEST_DEADLINE_SECONDS", 5.0)
    srv.route("/ok", json_ok({"ok": 1}))
    f, _ = fetcher(srv)
    for _ in range(3):                                 # reused connections stay usable after the watchdog ends
        assert f.get(f"{srv.base}/ok").json() == {"ok": 1}
