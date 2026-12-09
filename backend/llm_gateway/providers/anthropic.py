"""Anthropic Messages API adapter (default provider).

Structured output uses the API's JSON outputs (`output_config.format` with a JSON schema): the reply is a text block
holding one JSON object, which the gateway parses and validates against the Pydantic model. Current Claude models
(Opus 5.5, Sonnet 5.5, Fable 5.1/5.2) reject a forced `tool_choice` and every sampling parameter (`temperature`,
`top_p`, `top_k`) with HTTP 400, so neither is sent. Thinking is left at the model's default; its depth is set with
`output_config.effort` when LLM_EFFORT is configured.

The schema sent to the API is a copy reduced to what JSON outputs accept (no length or numeric bounds, no
`pattern`, `additionalProperties: false` on every object). The gateway still validates the reply against the full
Pydantic model, so every dropped constraint is enforced client-side.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Optional

from llm_gateway.errors import LLMInvalidRequest, LLMProviderWorkspaceMismatch
from llm_gateway.providers.base import Provider, ProviderCall, ProviderResponse

DEFAULT_BASE_URL = "https://api.anthropic.com"
API_VERSION = "2023-06-01"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
WORKSPACE_HEADER = "anthropic-workspace-id"   # the workspace a request was counted against (response header)


def workspace_fingerprint(workspace_id: Optional[str]) -> str:
    """A short, non-reversible tag for a pinned workspace id, safe for worker ids and status endpoints."""
    return hashlib.sha256(workspace_id.encode()).hexdigest()[:8] if workspace_id else "none"

# Keywords JSON outputs do not accept; the gateway's Pydantic validation enforces them after the call.
_DROP = {"minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
         "pattern", "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties"}
_FORMATS = {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}


def strict_schema(schema: dict) -> dict:
    """A copy of `schema` that JSON outputs accept. Raises LLMInvalidRequest for a recursive schema (unsupported)."""
    out = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
            return
        if not isinstance(node, dict):
            return
        for k in [k for k in node if k in _DROP]:
            del node[k]
        if "format" in node and isinstance(node["format"], str) and node["format"] not in _FORMATS:
            del node["format"]
        if node.get("type") == "object" or "properties" in node:
            node["additionalProperties"] = False
        for v in list(node.values()):
            walk(v)

    walk(out)
    _refuse_recursion(out)
    return out


def _refuse_recursion(schema: dict) -> None:
    defs = schema.get("$defs") or {}

    def refs(node, acc):
        if isinstance(node, dict):
            r = node.get("$ref")
            if isinstance(r, str) and r.startswith("#/$defs/"):
                acc.add(r.split("/")[-1])
            for v in node.values():
                refs(v, acc)
        elif isinstance(node, list):
            for v in node:
                refs(v, acc)
        return acc

    graph = {name: refs(d, set()) for name, d in defs.items()}

    def reaches(start, target, seen):
        for n in graph.get(start, ()):
            if n == target or (n not in seen and reaches(n, target, seen | {n})):
                return True
        return False

    for name in graph:
        if reaches(name, name, {name}):
            raise LLMInvalidRequest(f"schema definition {name!r} is recursive; JSON outputs do not support it",
                                    provider="anthropic")


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, api_key: Optional[str], http=None, *, base_url: Optional[str] = None,
                 effort: Optional[str] = None, expected_workspace: Optional[str] = None):
        super().__init__(api_key, http=http)
        # Pinned workspace (ANTHROPIC_EXPECTED_WORKSPACE_ID): every response must say it was counted against this
        # workspace, the one carrying the provider-side spend limit. On the first response that does not, this
        # adapter latches and refuses to send anything more.
        self._expected_ws = expected_workspace or None
        self._ws_mismatch = False
        self._url = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/v1/messages"
        if effort is not None and effort not in EFFORTS:
            raise ValueError(f"unknown effort {effort!r}")
        self._effort = effort

    def call(self, c: ProviderCall) -> ProviderResponse:
        if self._ws_mismatch:
            raise LLMProviderWorkspaceMismatch("anthropic: an earlier response was billed outside the pinned "
                                               "workspace; nothing more is sent", provider=self.name)
        body = {
            "model": c.model,
            "max_tokens": c.max_tokens,
            "system": c.system,
            "messages": [{"role": "user", "content": c.prompt}],
        }
        output_config = {}
        if c.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": strict_schema(c.json_schema)}
        if self._effort:
            output_config["effort"] = self._effort
        if output_config:
            body["output_config"] = output_config
        headers = {"x-api-key": self._api_key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        data, resp_headers = self._post(self._url, headers, body, c.timeout_s, with_headers=True)
        if self._expected_ws and resp_headers.get(WORKSPACE_HEADER) != self._expected_ws:
            self._ws_mismatch = True
            raise LLMProviderWorkspaceMismatch("anthropic: response was not counted against the pinned workspace",
                                               provider=self.name, billing_unknown=True)
        text = None
        for block in data.get("content", []):
            if block.get("type") == "text":       # thinking blocks carry no answer and are skipped
                text = (text or "") + block.get("text", "")
        usage = data.get("usage") or {}
        # No cache_control is sent, so cache tokens should be 0. If the API ever reports them they are billed too:
        # count them as billing-equivalent input, conservatively (a cache write at up to 2x the input price, the
        # 1-hour rate; a cache read at the full input price, 20x its real 0.1x), so the ledger never undercounts.
        cache_tokens = 2 * int(usage.get("cache_creation_input_tokens") or 0) + \
            int(usage.get("cache_read_input_tokens") or 0)
        return ProviderResponse(text=text, data=None, input_tokens=int(usage.get("input_tokens", 0)) + cache_tokens,
                                output_tokens=int(usage.get("output_tokens", 0)),
                                stop_reason=data.get("stop_reason"))

    def _is_quota(self, body_text: str) -> bool:
        return "credit balance" in body_text

    def _is_spend_limit(self, status: int, body_text: str) -> bool:
        # A limit you set (organisation or workspace): HTTP 400 "You have reached your specified [workspace] API
        # usage limits". The tier's monthly cap: HTTP 429 with error_code enforced_spend_limit_reached.
        return (status == 400 and "specified" in body_text and "api usage limits" in body_text) or \
            (status == 429 and "enforced_spend_limit_reached" in body_text)
