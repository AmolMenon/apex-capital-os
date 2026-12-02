"""Test doubles for the LLM gateway. Test-only: never imported by application code
(enforced by scripts/check_production_boundaries.py)."""
from __future__ import annotations

from collections import deque

from llm_gateway.gateway import LLMGateway
from llm_gateway.providers.base import Provider, ProviderResponse

_NO_JSON = object()


class FakeHTTPResponse:
    def __init__(self, status_code=200, body=None, headers=None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self):
        if self._body is _NO_JSON:
            raise ValueError("not json")
        return self._body


class FakeHTTP:
    """Records requests; replies from a queue (FakeHTTPResponse or an exception)."""

    def __init__(self, *replies):
        self.replies = deque(replies)
        self.requests = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.requests.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        reply = self.replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply


class ScriptedProvider(Provider):
    """Replies from a script of ProviderResponse objects or exceptions."""

    def __init__(self, *script, name="anthropic", configured=True):
        super().__init__("test-key" if configured else None, http=object())
        self.name = name
        self.script = deque(script)
        self.calls = []

    def call(self, c):
        self.calls.append(c)
        if not self.script:
            raise AssertionError("ScriptedProvider ran out of scripted replies")
        reply = self.script.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply


def structured(data, input_tokens=10, output_tokens=5):
    return ProviderResponse(text=None, data=data, input_tokens=input_tokens, output_tokens=output_tokens)


def text(value, input_tokens=10, output_tokens=5):
    return ProviderResponse(text=value, data=None, input_tokens=input_tokens, output_tokens=output_tokens)


def scripted_gateway(*script, settings=None, sleeps=None, **settings_overrides):
    from core.config import Settings

    settings = settings or Settings(_env_file=None, **settings_overrides)
    provider = ScriptedProvider(*script, name=settings.LLM_DEFAULT_PROVIDER)
    sleep = (sleeps.append if sleeps is not None else (lambda s: None))
    gw = LLMGateway({provider.name: provider}, settings, sleep=sleep, rand=lambda: 0.5)
    return gw, provider
