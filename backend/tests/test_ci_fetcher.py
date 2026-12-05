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
