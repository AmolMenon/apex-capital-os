"""Allowlisted-site connector: static pages through Scrapy (child process), JavaScript
pages through the Playwright renderer. The runner supplies the APPROVED allowlist entry
in ctx.config["allowlist"]; nothing else can be crawled."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

from consumer_intel.connectors.base import CollectContext, Connector, parse_time
from consumer_intel.fetcher import PolicyBlocked
from consumer_intel.pipeline import RawItem
from consumer_intel.secrets_guard import redact_text, scrubbed_environ
from consumer_intel.web.extract import validate_extraction
from core.config import settings

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROXY_ENV = {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ftp_proxy"}


def _child_env() -> dict:
    """No credentials reach the crawler process: it needs none."""
    env = {k: v for k, v in scrubbed_environ().items() if k.lower() not in PROXY_ENV}
    env["PYTHONPATH"] = str(BACKEND_DIR)
    return env


class AllowlistedWebConnector(Connector):
    source_id = "allowlisted_web"
    ceiling = {"posts": "yes", "comments": "partial", "replies": "no", "history": "partial"}

    def collect(self, ctx: CollectContext) -> Iterator[RawItem]:
        entry = ctx.config.get("allowlist")
        if not entry or entry.get("status") != "approved":
            raise PolicyBlocked("allowlist_not_approved")
        extraction = validate_extraction(entry["extraction"])
        hosts = {urlsplit(u).netloc.lower() for u in extraction["start_urls"]}
        if hosts - {entry["domain"].lower()}:
            raise PolicyBlocked("start_url_outside_allowlisted_domain")
        for u in extraction["start_urls"]:
            ctx.fetcher.permit(u)        # live gate, scope, robots (incl. crawl-delay), circuit breaker
        delay = max(float(entry.get("crawl_delay_s") or 5.0), ctx.fetcher.scope.min_interval_s)
        max_pages = int(entry.get("max_pages") or 20)
        if entry.get("render_js"):
            from consumer_intel.web.render import render_pages

            items, stats = render_pages(ctx.fetcher, extraction, max_pages=max_pages)
        else:
            self._fetcher = ctx.fetcher
            items, stats = self._scrapy(entry["domain"], extraction, delay, max_pages)
        ctx.units += stats.get("pages", 0)
        for code in ("robots_forbidden", "scope_blocked", "http_errors", "redirects_not_followed",
                     "download_errors", "size_exceeded", "not_html"):
            if stats.get(code):
                ctx.gap(code, int(stats[code]))
        if stats.get("pages", 0) >= max_pages:
            ctx.gap("page_cap_reached")
        yield from items[: ctx.max_items]

    def _scrapy(self, domain: str, extraction: dict, delay: float, max_pages: int):
        hostname = (urlsplit("//" + domain).hostname or "").lower()
        # the parent vetted the start host (fetcher.permit); the crawler may connect only there
        pins = {hostname: self._fetcher.pins.get(hostname) or hostname} if hostname else {}
        job = {"extraction": extraction, "allowed_hosts": [domain.lower()], "user_agent": settings.CI_USER_AGENT,
               "dns_pins": pins,
               "delay_s": delay, "max_pages": max_pages, "timeout_s": settings.CI_REQUEST_TIMEOUT_SECONDS,
               "max_bytes": settings.CI_MAX_RESPONSE_BYTES,
               "max_seconds": int(min(3600, 60 + max_pages * (delay + settings.CI_REQUEST_TIMEOUT_SECONDS)))}
        with tempfile.TemporaryDirectory(prefix="apex-crawl-") as tmp:
            job_path, out_path = Path(tmp) / "job.json", Path(tmp) / "out.jsonl"
            job_path.write_text(json.dumps(job))
            proc = subprocess.run([sys.executable, "-m", "consumer_intel.web.spider", str(job_path), str(out_path)],
                                  cwd=str(BACKEND_DIR), env=_child_env(), capture_output=True, text=True,
                                  timeout=job["max_seconds"] + 60)
            if proc.returncode != 0 or not out_path.exists():
                raise PolicyBlocked("crawler_failed", redact_text((proc.stderr or "")[-300:]))
            return parse_output(out_path.read_text(encoding="utf-8"))


def parse_output(text: str) -> tuple[list[RawItem], dict]:
    items, stats = [], {"pages": 0}
    for line in text.splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if "_stats" in d:
            stats.update(d["_stats"])
        elif "_error" in d:
            stats[d["_error"]] = stats.get(d["_error"], 0) + 1
        else:
            d["published_at"] = parse_time(d.get("published_at"))
            items.append(RawItem(**d))
    return items, stats
