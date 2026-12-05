"""Synthetic consumer-intelligence test support: a loopback-only mock HTTP server that
emulates documented provider formats, a socket guard that fails any non-loopback
connection, and fixtures for portfolio companies. No real platform data is used:
every handle, brand and post below is invented."""
from __future__ import annotations

import json
import socket
import threading
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from agent_runtime.common import utcnow
import db.models as m
from consumer_intel.pipeline import normalize


class MockServer:
    """routes: {(method, path): handler(req) -> (status, headers, body)}; or a static tuple."""

    def __init__(self):
        self.routes: dict = {}
        self.log: list[dict] = []
        server = self

        class H(BaseHTTPRequestHandler):
            def _do(self, method):
                p = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                req = {"method": method, "path": p.path, "query": {k: v[0] for k, v in parse_qs(p.query).items()},
                       "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
                server.log.append(req)
                handler = server.routes.get((method, p.path)) or server.routes.get(("*", p.path))
                if handler is None:
                    status, headers, out = 404, {}, b"not found"
                else:
                    status, headers, out = handler(req) if callable(handler) else handler
                if isinstance(out, (dict, list)):
                    out = json.dumps(out).encode()
                    headers = {"Content-Type": "application/json", **headers}
                elif isinstance(out, str):
                    out = out.encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.host = f"127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def route(self, path, response, method="GET"):
        self.routes[(method, path)] = response

    def requests_to(self, path):
        return [r for r in self.log if r["path"] == path]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


def json_ok(obj, **headers):
    return 200, headers, obj


def robots(body="User-agent: *\nAllow: /\n"):
    return 200, {"Content-Type": "text/plain"}, body


# ------------------------------------------------------------------ socket guard
class NetworkAttempt(AssertionError):
    pass


@contextmanager
def socket_guard():
    """Any outbound connection to a non-loopback address fails the test."""
    original = socket.socket.connect
    attempts = []

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else None
        if self.family in (socket.AF_INET, socket.AF_INET6) and host is not None:
            if not (host.startswith("127.") or host in ("::1", "localhost")):
                attempts.append(host)
                raise NetworkAttempt(f"non-loopback connection attempted: {host}")
        return original(self, address)

    socket.socket.connect = connect
    try:
        yield attempts
    finally:
        socket.socket.connect = original


# ------------------------------------------------------------------ DB fixtures
def make_workspace(s, name="Synthetic Fund") -> int:
    w = m.Workspace(name=name)
    s.add(w)
    s.flush()
    return w.id


def make_company(s, workspace_id: int, name: str, slug: str, terms: dict[str, list[str]]) -> m.CICompany:
    now = utcnow()
    c = m.CICompany(public_id=str(uuid.uuid4()), workspace_id=workspace_id, name=name, slug=slug, status="active",
                    created_at=now, updated_at=now)
    s.add(c)
    s.flush()
    for kind, values in terms.items():
        for v in values:
            s.add(m.CITerm(workspace_id=workspace_id, company_id=c.id, kind=kind, value=v, normalized=normalize(v),
                           active=True, created_at=now))
    s.commit()
    return c


def make_subscription(s, company: m.CICompany, source_id: str, config: dict, *, status="approved",
                      secret_ref=None, mode="automated") -> m.CISubscription:
    now = utcnow()
    sub = m.CISubscription(public_id=str(uuid.uuid4()), workspace_id=company.workspace_id, company_id=company.id,
                           source_id=source_id, label=source_id, mode=mode, config=config, secret_ref=secret_ref,
                           status=status, legal_basis="Synthetic test subscription; no real data.",
                           approved_at=now if status in ("approved", "active") else None,
                           created_at=now, updated_at=now)
    s.add(sub)
    s.commit()
    return sub


def make_allowlist(s, workspace_id: int, domain: str, extraction: dict, *, status="approved", render_js=False,
                   crawl_delay_s=1.0, max_pages=5) -> m.CIAllowlistEntry:
    now = utcnow()
    a = m.CIAllowlistEntry(public_id=str(uuid.uuid4()), workspace_id=workspace_id, domain=domain, status=status,
                           terms_url=f"http://{domain}/terms", terms_reviewed_at=now, terms_reviewer="Synthetic Reviewer",
                           robots_reviewed_at=now, review_notes="synthetic", extraction=extraction,
                           render_js=render_js, crawl_delay_s=crawl_delay_s, max_pages=max_pages,
                           created_at=now, updated_at=now)
    s.add(a)
    s.commit()
    return a


# Invented portfolio companies (not real DSGCP companies).
BRAND_A = {"brand": ["Zentora"], "alias": ["Zentora Foods"], "product": ["Zentora Crunch"],
           "competitor": ["Kalvex"], "keyword": ["millet snack"], "misspelling": ["Zentorra", "Zentra"],
           "campaign": ["Crunch Week"], "hashtag": ["#ZentoraCrunch"], "exclude": ["zentora mining"]}
BRAND_B = {"brand": ["Plumora"], "alias": ["Plumora Skin"], "product": ["Plumora Glow Serum"],
           "competitor": ["Vellisa"], "misspelling": ["Plumorra"], "hashtag": ["#PlumoraGlow"]}


# ------------------------------------------------------------------ declared vs emitted capabilities
CAP_TYPES = {"posts": {"post", "alert_hit", "mention"}, "comments": {"comment", "review"}, "replies": {"reply"}}


def check_capabilities(source_id: str, item_types) -> None:
    """Item types a synthetic run emitted must be backed by a declared capability, and every
    capability declared synthetic_verified must actually have been emitted by the run."""
    from consumer_intel import catalog

    types = set(item_types)
    caps = catalog.source(source_id).capabilities
    for cap, kinds in CAP_TYPES.items():
        emitted = bool(types & kinds)
        if emitted:
            assert caps[cap].support != "no", f"{source_id} emitted {cap} but declares none"
        if caps[cap].support != "no" and caps[cap].evidence == "synthetic_verified":
            assert emitted, f"{source_id} declares {cap} as synthetic_verified but the run emitted none"
