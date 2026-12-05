"""Secret detection and redaction for consumer intelligence.

Secrets belong only in CI_SECRET_* environment variables referenced by secret_ref. This
module (a) rejects configuration that looks like it carries a credential, by field name
or by value pattern, case-insensitively and recursively, and (b) redacts credentials
from URLs and free text before anything is logged, raised or persisted.
"""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Field-name fragments (compared after lower-casing and removing non-alphanumerics, so
# access_token, AccessToken, access-token and ACCESS.TOKEN are all the same).
_NAME_PARTS = ("token", "secret", "password", "passwd", "passphrase", "apikey", "accesskey", "privatekey",
               "authorization", "bearer", "cookie", "credential", "sessionid", "signature", "clientsecret",
               "refreshtoken", "idtoken", "jwt")
_NAME_EXACT = {"key", "auth", "pwd", "pass", "sig", "code", "authcode"}
_NAME_ALLOWED = {"tokenurl"}          # the OAuth endpoint URL, not a credential

_VALUE_PATTERNS = [
    re.compile(r"\bbearer\s+[a-z0-9._~+/=-]{8,}", re.I),
    re.compile(r"\bbasic\s+[a-z0-9+/]{12,}={0,2}", re.I),
    re.compile(r"\beyJ[a-z0-9_-]{8,}\.[a-z0-9_-]{8,}\.[a-z0-9_-]{8,}", re.I),       # JWT
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),                                         # Google API key
    re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}"),                                       # Google OAuth access token
    re.compile(r"\b1//[0-9A-Za-z_-]{20,}"),                                          # Google refresh token
    re.compile(r"\bEAA[A-Za-z0-9]{20,}"),                                            # Meta access token
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),                                     # GitHub token
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),                                   # Slack token
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),                                    # AWS access key id
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),                                          # common API secret keys
    re.compile(r"\bapify_api_[A-Za-z0-9]{10,}"),                                     # Apify API token
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
_URL_RX = re.compile(r"https?://[^\s\"'<>]+", re.I)
REDACTED = "[REDACTED]"


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def sensitive_name(name: str) -> bool:
    n = _norm(name)
    if n in _NAME_ALLOWED:
        return False
    return n in _NAME_EXACT or any(p in n for p in _NAME_PARTS)


def _url_has_secret(url: str) -> bool:
    p = urlsplit(url)
    if p.password or (p.username and p.netloc.count("@")):
        return True
    return any(sensitive_name(k) for k, _ in parse_qsl(p.query, keep_blank_values=True))


def secret_in_text(value: str) -> bool:
    if any(rx.search(value) for rx in _VALUE_PATTERNS):
        return True
    return any(_url_has_secret(u) for u in _URL_RX.findall(value))


def find_secrets(obj: Any, path: str = "") -> list[str]:
    """Paths (never values) of fields that look like credentials, at any depth."""
    out: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if sensitive_name(k) and v not in (None, "", [], {}):
                out.append(p)
            else:
                out.extend(find_secrets(v, p))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.extend(find_secrets(v, f"{path}[{i}]"))
    elif isinstance(obj, str) and secret_in_text(obj):
        out.append(path or "<value>")
    return out


def redact_url(url: str | None) -> str | None:
    """Drop userinfo and credential-like query parameters; keep everything else."""
    if not url:
        return url
    p = urlsplit(url)
    host = p.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{p.port}" if p.port else "")
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not sensitive_name(k)])
    out = urlunsplit((p.scheme, netloc, p.path, query, p.fragment))
    return redact_text(out)


def redact_text(text: str | None) -> str | None:
    if not text:
        return text
    for rx in _VALUE_PATTERNS:
        text = rx.sub(REDACTED, text)
    return text


def scrubbed_environ(environ=None) -> dict:
    """A copy of the environment for child processes (Scrapy, Chromium) without any
    credential: API tokens/keys, CI_SECRET_*, APIFY_TOKEN, database URLs, proxies."""
    import os

    env = dict(os.environ if environ is None else environ)
    out = {}
    for k, v in env.items():
        ku = k.upper()
        if (sensitive_name(k) or ku.startswith("CI_SECRET_") or ku.endswith("_KEY") or "HMAC" in ku
                or "DATABASE_URL" in ku
                or ku.endswith("_PROXY") or ku in ("ALL_PROXY", "NO_PROXY")):
            continue
        out[k] = v
    return out


def redact_all(values: Iterable[str]) -> list[str]:
    return [redact_text(v) for v in values]
