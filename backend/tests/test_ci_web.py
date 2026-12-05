"""Consumer intelligence: allowlisted-site collection with Scrapy (static pages) and the
Playwright renderer (JavaScript pages), against a synthetic loopback forum. Proves
robots.txt obedience, scope confinement, page caps and comment extraction."""
import os
import shutil

import pytest

import db.models as m
from consumer_intel.runner import run_subscription
from core.config import settings
from tests.conftest import TestingSessionLocal
from tests.support.ci_mock import (BRAND_A, MockServer, make_allowlist, make_company, make_subscription,
                                   make_workspace, robots, socket_guard)

NOSLEEP = {"sleep": lambda s: None}


def forum_page(n, next_link=True):
    nxt = f'<a class="next" href="/t/zentora?page={n + 1}">next</a>' if next_link else ""
    return (f'<html><body><article class="post" id="p{n}"><h2>Zentora thread page {n}</h2>'
            f'<span class="author">user{n}</span><div class="body">Zentora crunch review {n}</div>'
            f'<div class="comment" id="c{n}"><span class="c-author">r{n}</span><span class="c-body">reply {n}</span>'
            f'</div></article>{nxt}<a class="next" href="http://198.51.100.20/t/zentora?page=9">offsite</a>'
            f'</body></html>')


EXTRACTION = {"item_selector": "article.post", "item_type": "post",
              "fields": {"external_id": "::attr(id)", "title": "h2::text", "text": ".body::text",
                         "author": ".author::text"},
              "children": {"selector": ".comment", "item_type": "comment",
                           "fields": {"external_id": "::attr(id)", "text": ".c-body::text",
                                      "author": ".c-author::text"}},
              "follow": {"selector": "a.next::attr(href)", "pattern": r"^/t/zentora\?page=\d+$"}}


@pytest.fixture
def forum(clean_db):
    with socket_guard() as attempts, MockServer() as srv:
        def page(req):
            n = int(req["query"].get("page", 1))
            return 200, {"Content-Type": "text/html; charset=utf-8"}, forum_page(n)
        srv.route("/t/zentora", page)
        srv.route("/robots.txt", robots("User-agent: *\nDisallow: /t/zentora?page=3\nDisallow: /private\n"))
        s = TestingSessionLocal()
        ws = make_workspace(s)
        c = make_company(s, ws, "Zentora (synthetic)", "zentora", BRAND_A)
        yield s, srv, ws, c
        s.close()
    assert not attempts


def _items(s, c):
    s.expire_all()
    return s.query(m.CIItem).filter_by(company_id=c.id).order_by(m.CIItem.id).all()


def _sub(s, srv, ws, c, *, status="approved", render_js=False, max_pages=5, start="/t/zentora"):
    a = make_allowlist(s, ws, srv.host, {**EXTRACTION, "start_urls": [srv.base + start]}, status=status,
                       render_js=render_js, max_pages=max_pages)
    return make_subscription(s, c, "allowlisted_web", {"allowlist_id": a.public_id})


def test_scrapy_crawl_obeys_robots_scope_and_extracts_comments(forum):
    s, srv, ws, c = forum
    out = run_subscription(TestingSessionLocal, _sub(s, srv, ws, c).id, **NOSLEEP)
    assert out["error"] is None, out
    got = [(i.item_type, i.text) for i in _items(s, c)]
    assert got == [("post", "Zentora crunch review 1"), ("comment", "reply 1"),
                   ("post", "Zentora crunch review 2"), ("comment", "reply 2")]
    assert out["gaps"]["robots_forbidden"] >= 1                         # page 3 is disallowed: never fetched
    assert not [r for r in srv.log if r["query"].get("page") == "3"]
    assert all(r["headers"].get("user-agent") == settings.CI_USER_AGENT for r in srv.log)
    assert all("cookie" not in r["headers"] for r in srv.log)
    comment = _items(s, c)[1]
    assert comment.parent_external_id == _items(s, c)[0].external_id
    from tests.support.ci_mock import check_capabilities
    check_capabilities("allowlisted_web", {i.item_type for i in _items(s, c)})


def test_page_cap_is_enforced_and_reported(forum):
    s, srv, ws, c = forum
    out = run_subscription(TestingSessionLocal, _sub(s, srv, ws, c, max_pages=1).id, **NOSLEEP)
    assert len([r for r in srv.log if r["path"] == "/t/zentora"]) == 1
    assert out["gaps"].get("page_cap_reached") == 1


def test_unapproved_or_revoked_allowlist_is_never_crawled(forum):
    s, srv, ws, c = forum
    sub = _sub(s, srv, ws, c, status="pending")
    assert run_subscription(TestingSessionLocal, sub.id, **NOSLEEP)["error"] == "allowlist_not_approved"
    entry = s.query(m.CIAllowlistEntry).filter_by(workspace_id=ws).one()
    entry.status = "revoked"                     # the app role cannot delete allowlist history
    s.commit()
    assert run_subscription(TestingSessionLocal, sub.id, **NOSLEEP)["error"] == "allowlist_not_approved"
    assert not [r for r in srv.log if r["path"] == "/t/zentora"]


def test_robots_disallowed_start_url_is_refused_before_crawling(forum):
    s, srv, ws, c = forum
    srv.route("/private", (200, {"Content-Type": "text/html"}, forum_page(1)))
    out = run_subscription(TestingSessionLocal, _sub(s, srv, ws, c, start="/private").id, **NOSLEEP)
    assert out["error"] == "robots_disallow"
    assert not srv.requests_to("/private")


def _browser():
    path = os.environ.get("CI_BROWSER_EXECUTABLE") or settings.CI_BROWSER_EXECUTABLE
    if not path and os.path.exists("/opt/pw-browsers/chromium"):
        path = "/opt/pw-browsers/chromium"
    if path and (os.path.exists(path) or shutil.which(path)):
        return path
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            if os.path.exists(pw.chromium.executable_path):
                return None                                           # Playwright's own browser is installed
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("APEX_REQUIRE_BROWSER") == "1":
        pytest.fail("APEX_REQUIRE_BROWSER=1 but no Chromium is available for the Playwright renderer")
    pytest.skip("no Chromium available for the Playwright renderer")


def test_playwright_renders_js_pages_and_blocks_out_of_scope_requests(forum, monkeypatch):
    s, srv, ws, c = forum
    monkeypatch.setattr(settings, "CI_BROWSER_EXECUTABLE", _browser())
    shell = ('<html><body><div id="root"></div><script src="/app.js"></script></body></html>')
    app_js = ("fetch('http://198.51.100.30/track').catch(()=>{});"
              "document.getElementById('root').innerHTML = '<article class=\"post\" id=\"js1\"><h2>JS</h2>"
              "<div class=\"body\">Zentora rendered by script</div><div class=\"comment\" id=\"jc1\">"
              "<span class=\"c-body\">rendered reply</span></div></article>';")
    srv.route("/app", (200, {"Content-Type": "text/html"}, shell))
    srv.route("/app.js", (200, {"Content-Type": "application/javascript"}, app_js))
    out = run_subscription(TestingSessionLocal, _sub(s, srv, ws, c, render_js=True, start="/app").id, **NOSLEEP)
    assert out["error"] is None, out
    assert [(i.item_type, i.text) for i in _items(s, c)] == [("post", "Zentora rendered by script"),
                                                            ("comment", "rendered reply")]
    assert out["gaps"]["scope_blocked"] >= 1                         # the off-scope fetch was aborted
    assert srv.requests_to("/app")[0]["headers"]["user-agent"] == settings.CI_USER_AGENT
