"""Apify credential preflight: local-token mode and proxy-injected-credential mode.

token  APIFY_API_TOKEN in the process; the client sends it as the Authorization header (local execution).
proxy  APIFY_AUTH_MODE=proxy; an HTTPS egress proxy adds the Authorization header, the process holds no token.

The fake proxy below stands in for the egress proxy: it adds the credential to requests on their way to the
(fake) Apify API, exactly as the managed sandbox proxy does, so the production client is what is tested.
"""
from __future__ import annotations

import logging
from decimal import Decimal

import pytest

import db.models as m
from consumer_intel.discovery import apify_api as AA
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery.apify_api import ApifyApi, ApifyConfigError, ApifyHTTPError, auth_status
from consumer_intel.discovery.config import load_registry
from consumer_intel.discovery.mock_apify import ActorScript, FakeApifyTransport, synthetic_scenario
from scripts import apify_live_test as LT
from tests.test_consumer_discovery import (INPUTS, LIVE_APPROVAL, _close_sessions, _session,  # noqa: F401 (fixtures)
                                           tenant)

SECRET = "apify_api_SECRET-must-never-appear-0123456789"
REG, _ = load_registry()
REDDIT = REG["reddit"].actor_id


class CapturingTransport:
    """Records the headers the client sends, then forwards (optionally through a fake proxy)."""

    def __init__(self, inner):
        self.inner, self.sent = inner, []

    def request(self, method, url, *, params, json_body, headers, timeout_s):
        self.sent.append((method, url, dict(headers)))
        return self.inner.request(method, url, params=params, json_body=json_body, headers=headers, timeout_s=timeout_s)


class FakeInjectingProxy:
    """The egress proxy: sets Authorization to the real credential on requests for the Apify host."""

    def __init__(self, upstream, secret: str = SECRET, inject: bool = True):
        self.upstream, self.secret, self.inject = upstream, secret, inject

    def request(self, method, url, *, params, json_body, headers, timeout_s):
        h = dict(headers)
        if self.inject:
            h["Authorization"] = f"Bearer {self.secret}"
        return self.upstream.request(method, url, params=params, json_body=json_body, headers=h, timeout_s=timeout_s)


def apify(scripts=None, *, username="proxy-user"):
    return FakeApifyTransport(scripts or {REDDIT: ActorScript(items=[{"id": 1, "text": "x"}])}, token=SECRET,
                              username=username)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("APIFY_API_TOKEN", "APIFY_TOKEN", "APIFY_AUTH_MODE", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def proxy_env(monkeypatch):
    monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
    monkeypatch.setenv("HTTPS_PROXY", "http://egress-proxy.internal:3128")


def start(api_):
    return api_.start_run(REDDIT, {"searches": ["x"]}, max_items=5, timeout_s=60, memory_mb=512, max_charge_usd=0.1)


def posts(transport):
    return [u for (meth, u, _p) in transport.log if meth == "POST"]


# =========================================================================== token mode (local execution)
@pytest.mark.unit
def test_token_mode_is_the_default_and_sends_the_env_token(monkeypatch):
    monkeypatch.setenv("APIFY_API_TOKEN", SECRET)
    assert auth_status() == {"mode": "token", "configured": True, "problem": None}
    cap = CapturingTransport(apify())
    api_ = ApifyApi(transport=cap, sleep=lambda s: None)
    assert api_.auth_mode == "token"
    assert start(api_).status == "READY"
    assert all(h["Authorization"] == f"Bearer {SECRET}" for _m, _u, h in cap.sent)
    # unchanged behaviour: no extra /users/me round trip before a run in token mode
    assert [u.rsplit("/v2", 1)[1] for _m, u, _h in cap.sent] == [f"/acts/{REDDIT.replace('/', '~')}/runs"]


@pytest.mark.unit
def test_token_mode_accepts_the_legacy_apify_token_name(monkeypatch):
    monkeypatch.setenv("APIFY_TOKEN", SECRET)
    assert auth_status()["configured"] and ApifyApi(transport=apify()).auth_mode == "token"


@pytest.mark.unit
def test_token_mode_without_a_token_is_not_configured(monkeypatch):
    st = auth_status()
    assert st["mode"] == "token" and st["configured"] is False and "APIFY_API_TOKEN" in st["problem"]
    with pytest.raises(ApifyConfigError):
        ApifyApi(transport=apify())
    monkeypatch.setenv("APIFY_API_TOKEN", "   ")
    assert auth_status()["configured"] is False


@pytest.mark.unit
def test_token_mode_with_a_wrong_token_is_rejected(monkeypatch):
    monkeypatch.setenv("APIFY_API_TOKEN", "wrong")
    t = apify()
    with pytest.raises(ApifyHTTPError) as e:
        start(ApifyApi(transport=t, sleep=lambda s: None))
    assert e.value.status == 401 and e.value.code == "authentication_failed"


# =========================================================================== proxy mode
@pytest.mark.unit
def test_proxy_mode_is_configured_without_a_token_and_sends_no_authorization_header(proxy_env):
    assert auth_status() == {"mode": "proxy", "configured": True, "problem": None}
    cap = CapturingTransport(FakeInjectingProxy(apify()))
    api_ = ApifyApi(transport=cap, sleep=lambda s: None)
    assert api_.auth_mode == "proxy"
    start(api_)
    assert cap.sent and all("Authorization" not in h for _m, _u, h in cap.sent)


@pytest.mark.unit
def test_proxy_mode_verifies_authentication_once_before_the_first_run(proxy_env):
    t = apify()
    api_ = ApifyApi(transport=FakeInjectingProxy(t), sleep=lambda s: None)
    start(api_)
    start(api_)
    paths = [u.rsplit("/v2", 1)[1] for _m, u, _p in t.log]
    assert paths[0] == "/users/me" and paths.count("/users/me") == 1 and len(posts(t)) == 2


@pytest.mark.unit
def test_proxy_mode_without_injection_is_rejected_before_any_run(proxy_env):
    t = apify()
    api_ = ApifyApi(transport=FakeInjectingProxy(t, inject=False), sleep=lambda s: None)
    with pytest.raises(ApifyHTTPError) as e:
        start(api_)
    assert e.value.status == 401 and e.value.code == "authentication_failed"
    assert posts(t) == []                                   # no Actor run was attempted


@pytest.mark.unit
def test_proxy_mode_with_a_wrong_injected_credential_is_rejected(proxy_env):
    t = apify()
    with pytest.raises(ApifyHTTPError) as e:
        start(ApifyApi(transport=FakeInjectingProxy(t, secret="stale"), sleep=lambda s: None))
    assert e.value.status == 401 and posts(t) == []


@pytest.mark.unit
def test_proxy_mode_requires_an_identified_account(proxy_env):
    class NoAccount:
        def __init__(self):
            self.log = []

        def request(self, method, url, **kw):
            self.log.append((method, url, kw.get("params")))
            return 200, {"data": {"username": None}}

    t = NoAccount()
    with pytest.raises(ApifyHTTPError) as e:
        start(ApifyApi(transport=t, sleep=lambda s: None))
    assert e.value.status == 401 and posts(t) == []


@pytest.mark.unit
def test_proxy_mode_needs_an_https_proxy(monkeypatch):
    monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
    st = auth_status()
    assert st["mode"] == "proxy" and st["configured"] is False and "HTTPS_PROXY" in st["problem"]
    with pytest.raises(ApifyConfigError):
        ApifyApi(transport=apify())
    monkeypatch.setenv("https_proxy", "http://egress-proxy.internal:3128")
    assert auth_status()["configured"]


@pytest.mark.unit
def test_proxy_mode_refuses_an_ambiguous_token(proxy_env, monkeypatch):
    monkeypatch.setenv("APIFY_API_TOKEN", SECRET)
    st = auth_status()
    assert st["configured"] is False and "both set" in st["problem"]
    with pytest.raises(ApifyConfigError):
        ApifyApi(transport=apify())


@pytest.mark.unit
def test_unknown_auth_mode_is_refused(monkeypatch):
    monkeypatch.setenv("APIFY_AUTH_MODE", "none")
    monkeypatch.setenv("APIFY_API_TOKEN", SECRET)
    st = auth_status()
    assert st == {"mode": None, "configured": False, "problem": st["problem"]} and "APIFY_AUTH_MODE" in st["problem"]
    with pytest.raises(ApifyConfigError):
        ApifyApi(transport=apify())


@pytest.mark.unit
def test_real_transport_honours_the_environment_proxy():
    assert AA.RequestsTransport()._s.trust_env is True


# =========================================================================== no secret exposure
@pytest.mark.unit
@pytest.mark.parametrize("mode", ["token", "proxy"])
def test_the_token_never_appears_in_status_repr_errors_or_logs(mode, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    if mode == "token":
        monkeypatch.setenv("APIFY_API_TOKEN", SECRET)
        api_ = ApifyApi(transport=apify(), sleep=lambda s: None, backoff_s=0)
    else:
        monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
        monkeypatch.setenv("HTTPS_PROXY", "http://egress-proxy.internal:3128")
        api_ = ApifyApi(transport=FakeInjectingProxy(apify()), sleep=lambda s: None, backoff_s=0)
    texts = [repr(api_), repr(api_._auth), str(auth_status()), str(api_.verify_authentication())]
    try:
        ApifyApi(transport=FakeInjectingProxy(apify(), secret="x" + SECRET), sleep=lambda s: None).verify_authentication()
    except ApifyHTTPError as e:
        texts.append(str(e))
    monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
    monkeypatch.setenv("APIFY_API_TOKEN", SECRET)
    texts.append(str(auth_status()))                        # the ambiguity error names the variable, not its value
    assert not any(SECRET in t for t in texts + [caplog.text])


# =========================================================================== live-test script preflight
@pytest.mark.unit
@pytest.mark.parametrize("mode", ["token", "proxy"])
def test_live_test_check_authenticates_in_both_modes_without_running_actors(mode, monkeypatch, capsys):
    t = apify(username="check-user")
    if mode == "token":
        monkeypatch.setenv("APIFY_API_TOKEN", SECRET)
        monkeypatch.setattr(AA, "RequestsTransport", lambda: t)
    else:
        monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
        monkeypatch.setenv("HTTPS_PROXY", "http://egress-proxy.internal:3128")
        monkeypatch.setattr(AA, "RequestsTransport", lambda: FakeInjectingProxy(t))
    monkeypatch.setattr(t, "request", _actor_metadata_ok(t.request))
    assert LT.main(["check"]) == 0
    out = capsys.readouterr().out
    assert f"Authentication mode: {mode}" in out and "Authenticated as Apify user 'check-user'" in out
    assert posts(t) == [] and SECRET not in out              # metadata only: no Actor was started


@pytest.mark.unit
def test_live_test_refuses_without_a_credential_and_fails_on_bad_proxy_auth(monkeypatch, capsys):
    with pytest.raises(SystemExit) as e:
        LT.main(["check"])
    assert "REFUSED" in str(e.value) and "APIFY_API_TOKEN" in str(e.value)
    monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
    monkeypatch.setenv("HTTPS_PROXY", "http://egress-proxy.internal:3128")
    t = apify()
    monkeypatch.setattr(AA, "RequestsTransport", lambda: FakeInjectingProxy(t, inject=False))
    assert LT.main(["check"]) == 1 and "AUTH FAILED" in capsys.readouterr().out


def _actor_metadata_ok(inner):
    """The fake API has no GET /v2/acts/{id}; answer it (after the auth check) with a minimal Actor."""
    def request(method, url, *, params, json_body, headers, timeout_s):
        status, body = inner(method, url, params=params, json_body=json_body, headers=headers, timeout_s=timeout_s)
        if status == 404 and method == "GET" and "/v2/acts/" in url:
            return 200, {"data": {"id": "a1", "pricingInfos": [{"pricingModel": "PAY_PER_EVENT"}]}}
        return status, body
    return request


# =========================================================================== orchestrator (postgres tier)
def test_live_run_is_accepted_in_proxy_mode_and_collects(tenant, proxy_env):  # noqa: F811
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                        approvals=[LIVE_APPROVAL])
    assert run.status == "queued"
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    t = FakeApifyTransport(sc, token=SECRET)
    out = OR.execute(s, run.public_id, lambda r: ApifyApi(transport=FakeInjectingProxy(t), sleep=lambda x: None),
                     poll_s=0)
    assert out.status in ("succeeded", "partial"), out.error
    assert t.log[0][1].endswith("/v2/users/me")


def test_live_run_in_proxy_mode_fails_closed_when_the_proxy_does_not_authenticate(tenant, proxy_env):  # noqa: F811
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live", None, "2.00",
                        approvals=[LIVE_APPROVAL])
    sc = synthetic_scenario(INPUTS["brand"], INPUTS["products"], INPUTS["competitors"], INPUTS["website"])
    t = FakeApifyTransport(sc, token=SECRET)
    out = OR.execute(s, run.public_id,
                     lambda r: ApifyApi(transport=FakeInjectingProxy(t, inject=False), sleep=lambda x: None), poll_s=0)
    assert out.status == "failed" and "proxy" in out.error
    assert posts(t) == [] and _no_spend(out.spend_usd)


def test_live_run_in_proxy_mode_without_an_https_proxy_is_blocked(tenant, monkeypatch):  # noqa: F811
    monkeypatch.setenv("APIFY_AUTH_MODE", "proxy")
    s = _session()
    run = OR.create_run(s, tenant.user.id, tenant.ws, tenant.decision, dict(INPUTS), "live")
    assert run.status == "blocked_config" and "HTTPS_PROXY" in run.error
    assert s.query(m.CICollectionJob).filter_by(run_id=run.id).count() == 0


def _no_spend(v) -> bool:
    return Decimal(str(v or 0)) == 0
