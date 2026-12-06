"""APIFY_TOKEN handling. The token lives only in the collection worker's environment.

It is never a setting, never stored, never logged and never returned: status() reports
only whether it is configured, and read_token() returns an opaque wrapper whose
repr/str are redacted. The value is exposed only to the HTTP Authorization header.
"""
from __future__ import annotations

import os

from consumer_intel.fetcher import PolicyBlocked

TOKEN_ENV = "APIFY_TOKEN"


class ApifyToken:
    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:          # used only to build the Authorization header
        return self._value

    def __repr__(self) -> str:
        return "ApifyToken(<redacted>)"

    __str__ = __repr__

    def __reduce__(self):             # never pickled/serialised with its value
        raise TypeError("ApifyToken cannot be serialised")


def status() -> dict:
    """Whether the token is configured. Never the value, its length or any prefix."""
    return {"configured": bool((os.environ.get(TOKEN_ENV) or "").strip())}


def read_token() -> ApifyToken:
    value = (os.environ.get(TOKEN_ENV) or "").strip()
    if not value:
        raise PolicyBlocked("apify_token_not_configured")
    return ApifyToken(value)
