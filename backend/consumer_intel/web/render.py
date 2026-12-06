"""Playwright renderer for approved allowlisted pages that need JavaScript.

Every navigation goes through PoliteFetcher.permit (live gate, scope, robots, rate
limit, circuit breaker). Inside the browser every sub-request is routed: hosts outside
the approved scope are aborted, as are images, media and fonts. Fresh context per run:
no stored state, no cookies kept, no proxy, no stealth or fingerprint changes, honest
User-Agent. Size-capped page content."""
from __future__ import annotations

from urllib.parse import urlsplit

from consumer_intel.fetcher import PoliteFetcher, PolicyBlocked
from consumer_intel.web.extract import extract_items, follow_links
from core.config import settings

BLOCKED_RESOURCES = {"image", "media", "font"}


def render_pages(fetcher: PoliteFetcher, extraction: dict, *, max_pages: int, browser_factory=None):
    from playwright.sync_api import sync_playwright

    allowed = {h.lower() for h in (*fetcher.scope.api_hosts, *fetcher.scope.allowlisted_hosts)}
    stats = {"pages": 0, "scope_blocked": 0, "size_exceeded": 0, "http_errors": 0}
    items, queue, seen = [], list(extraction["start_urls"]), set(extraction["start_urls"])

    def route(r):
        p = urlsplit(r.request.url)
        if p.scheme not in ("http", "https") or (p.netloc.lower() not in allowed and (p.hostname or "") not in allowed):
            stats["scope_blocked"] += 1
            return r.abort()
        if r.request.resource_type in BLOCKED_RESOURCES:
            return r.abort()
        return r.continue_()

    with sync_playwright() as pw:
        args = ["--no-proxy-server", "--disable-extensions"]
        pins = fetcher.pins                       # hostnames vetted by permit(): Chromium resolves nothing else
        if pins:
            rules = [f"MAP {h} {ip if ':' not in ip else '[' + ip + ']'}" for h, ip in pins.items()]
            args.append("--host-resolver-rules=" + ", ".join(rules + ["MAP * ~NOTFOUND"]))
        from consumer_intel.secrets_guard import scrubbed_environ

        launch = dict(headless=True, args=args, env=scrubbed_environ())     # no credentials in the browser
        if settings.CI_BROWSER_EXECUTABLE:
            launch["executable_path"] = settings.CI_BROWSER_EXECUTABLE
        browser = (browser_factory or pw.chromium.launch)(**launch)
        try:
            context = browser.new_context(user_agent=settings.CI_USER_AGENT, accept_downloads=False,
                                          service_workers="block")
            context.route("**/*", route)
            page = context.new_page()
            page.set_default_timeout(settings.CI_REQUEST_TIMEOUT_SECONDS * 1000)
            while queue and stats["pages"] < max_pages:
                url = queue.pop(0)
                if stats["pages"]:
                    fetcher.permit(url)            # first URL(s) were permitted by the connector
                resp = page.goto(url, wait_until="networkidle")
                stats["pages"] += 1
                if resp is None or resp.status >= 400:
                    stats["http_errors"] += 1
                    continue
                if 300 <= resp.status < 400 or urlsplit(page.url).netloc != urlsplit(url).netloc:
                    raise PolicyBlocked("redirect_not_followed")
                html = page.content()
                if len(html.encode()) > settings.CI_MAX_RESPONSE_BYTES:
                    stats["size_exceeded"] += 1
                    continue
                items.extend(extract_items(html, page.url, extraction))
                for link in follow_links(html, page.url, extraction):
                    if link not in seen:
                        seen.add(link)
                        queue.append(link)
            context.close()
        finally:
            browser.close()
    return items, stats
