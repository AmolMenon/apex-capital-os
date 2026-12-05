"""Scrapy spider for approved allowlisted sites. Runs in a child process
(`python -m consumer_intel.web.spider <job.json> <out.jsonl>`) because the Twisted
reactor cannot be restarted inside one process.

The child receives a fully resolved job from the parent (which has already applied the
allowlist, live-collection gate, circuit breaker and robots crawl-delay through the
PoliteFetcher). Inside Scrapy the same rules are enforced again:
ROBOTSTXT_OBEY, a scope middleware that drops every request outside the approved hosts,
no cookies, no proxies, no redirects, one request at a time per domain, a fixed delay,
AutoThrottle, a page cap, a response size cap and an honest User-Agent.
"""
from __future__ import annotations

import json
import sys
from urllib.parse import urlsplit

import scrapy
from scrapy.exceptions import IgnoreRequest
from twisted.internet.address import IPv4Address, IPv6Address
from twisted.internet.interfaces import IHostnameResolver, IHostResolution
from zope.interface import implementer

from consumer_intel.web.extract import extract_items, follow_links


class ScopeMiddleware:
    """Downloader middleware: refuses any request whose host is not in the job scope."""

    def __init__(self, allowed: set[str]):
        self.allowed = allowed
        self.blocked = 0

    @classmethod
    def from_crawler(cls, crawler):
        mw = cls({h.lower() for h in crawler.settings.getlist("APEX_ALLOWED_HOSTS")})
        crawler.apex_scope = mw
        return mw

    def process_request(self, request, spider=None):
        p = urlsplit(request.url)
        if p.scheme not in ("http", "https") or (p.netloc.lower() not in self.allowed
                                                  and (p.hostname or "").lower() not in self.allowed):
            self.blocked += 1
            raise IgnoreRequest("host_not_in_scope")
        for h in ("Cookie", "Proxy-Authorization"):
            if h in request.headers:
                del request.headers[h]
        return None


@implementer(IHostResolution)
class _Resolution:
    def __init__(self, name: str):
        self.name = name

    def cancel(self) -> None:
        pass


@implementer(IHostnameResolver)
class PinnedResolver:
    """DNS for the crawl: answers ONLY with addresses the parent process already vetted
    (APEX_DNS_PINS). Unknown names resolve to nothing, so a re-resolution (DNS rebinding)
    can never send the crawler to a different, unvetted address."""

    def __init__(self, reactor, pins: dict):
        self.reactor, self.pins = reactor, {k.lower(): v for k, v in pins.items()}

    @classmethod
    def from_crawler(cls, crawler, reactor):
        return cls(reactor, crawler.settings.getdict("APEX_DNS_PINS"))

    def install_on_reactor(self) -> None:
        self.reactor.installNameResolver(self)

    def resolveHostName(self, resolutionReceiver, hostName, portNumber=0, addressTypes=None,
                        transportSemantics="TCP"):
        res = _Resolution(hostName)
        resolutionReceiver.resolutionBegan(res)
        ip = self.pins.get(hostName.lower().strip("[]"))
        if ip:
            cls = IPv6Address if ":" in ip else IPv4Address
            resolutionReceiver.addressResolved(cls("TCP", ip, portNumber))
        resolutionReceiver.resolutionComplete()
        return res


class AllowlistSpider(scrapy.Spider):
    name = "apex_allowlist"

    def __init__(self, job: dict, out_path: str, **kw):
        super().__init__(**kw)
        self.job = job
        self.extraction = job["extraction"]
        self.out = open(out_path, "w", encoding="utf-8")
        self.pages = 0
        self.seen: set[str] = set()

    async def start(self):
        for u in self.extraction["start_urls"]:
            self.seen.add(u)
            yield scrapy.Request(u, callback=self.parse, dont_filter=False)

    def parse(self, response):
        self.pages += 1
        ctype = response.headers.get("Content-Type", b"").decode("latin-1").lower()
        if "html" not in ctype:
            self.out.write(json.dumps({"_error": "not_html"}) + "\n")
            return
        html = response.text
        for it in extract_items(html, response.url, self.extraction):
            d = dict(vars(it))
            d["published_at"] = d["published_at"].isoformat() if d["published_at"] else None
            self.out.write(json.dumps(d) + "\n")
        for link in follow_links(html, response.url, self.extraction):
            if link not in self.seen:
                self.seen.add(link)
                yield scrapy.Request(link, callback=self.parse)

    def closed(self, reason):
        stats = self.crawler.stats.get_stats()
        scope = getattr(self.crawler, "apex_scope", None)
        summary = {"pages": self.pages, "reason": reason,
                   "robots_forbidden": int(stats.get("robotstxt/forbidden", 0)),
                   "scope_blocked": scope.blocked if scope else 0,
                   "http_errors": int(sum(v for k, v in stats.items()
                                          if k.startswith("downloader/response_status_count/")
                                          and int(k.rsplit("/", 1)[1]) >= 400)),
                   "redirects_not_followed": int(sum(v for k, v in stats.items()
                                                     if k.startswith("downloader/response_status_count/3"))),
                   "size_exceeded": int(stats.get("downloader/exception_type_count/"
                                                  "twisted.internet.error.ConnectionAborted", 0)
                                        + stats.get("apex/maxsize", 0)),
                   "download_errors": int(stats.get("downloader/exception_count", 0))}
        self.out.write(json.dumps({"_stats": summary}) + "\n")
        self.out.close()


def crawl_settings(job: dict) -> dict:
    return {
        "USER_AGENT": job["user_agent"],
        "ROBOTSTXT_OBEY": True,
        "ROBOTSTXT_USER_AGENT": job["user_agent"],
        "COOKIES_ENABLED": False,
        "HTTPPROXY_ENABLED": False,
        "REDIRECT_ENABLED": False,
        "METAREFRESH_ENABLED": False,
        "RETRY_ENABLED": True,
        "RETRY_TIMES": 1,
        "RETRY_HTTP_CODES": [500, 502, 503, 504],
        "CONCURRENT_REQUESTS": 1,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_DELAY": float(job["delay_s"]),
        "RANDOMIZE_DOWNLOAD_DELAY": False,
        "AUTOTHROTTLE_ENABLED": True,
        "AUTOTHROTTLE_START_DELAY": float(job["delay_s"]),
        "AUTOTHROTTLE_MAX_DELAY": max(60.0, float(job["delay_s"])),
        "DOWNLOAD_TIMEOUT": int(job["timeout_s"]),
        "DOWNLOAD_MAXSIZE": int(job["max_bytes"]),
        "DOWNLOAD_WARNSIZE": 0,
        "CLOSESPIDER_PAGECOUNT": int(job["max_pages"]),
        "CLOSESPIDER_TIMEOUT": int(job.get("max_seconds", 600)),
        "TELNETCONSOLE_ENABLED": False,
        "LOG_LEVEL": "WARNING",
        "APEX_ALLOWED_HOSTS": job["allowed_hosts"],
        "DOWNLOADER_MIDDLEWARES": {"consumer_intel.web.spider.ScopeMiddleware": 50},
        "TWISTED_DNS_RESOLVER": "consumer_intel.web.spider.PinnedResolver",
        "APEX_DNS_PINS": job["dns_pins"],
        "REQUEST_FINGERPRINTER_IMPLEMENTATION": "2.7",
    }


def main(job_path: str, out_path: str) -> int:
    from scrapy.crawler import CrawlerProcess

    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    proc = CrawlerProcess(settings=crawl_settings(job), install_root_handler=False)
    proc.crawl(AllowlistSpider, job=job, out_path=out_path)
    proc.start()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
