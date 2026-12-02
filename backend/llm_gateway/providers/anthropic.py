"""Anthropic Messages API adapter (default provider).

Structured output uses a single forced tool whose input_schema is the requested
JSON schema, so the response is a parsed object rather than free text.
"""
from llm_gateway.providers.base import Provider, ProviderCall, ProviderResponse

URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
TOOL_NAME = "submit_result"


class AnthropicProvider(Provider):
    name = "anthropic"

    def call(self, c: ProviderCall) -> ProviderResponse:
        body = {
            "model": c.model,
            "max_tokens": c.max_tokens,
            "temperature": c.temperature,
            "system": c.system,
            "messages": [{"role": "user", "content": c.prompt}],
        }
        if c.json_schema is not None:
            body["tools"] = [{"name": TOOL_NAME, "description": "Return the result in the required structure.",
                              "input_schema": c.json_schema}]
            body["tool_choice"] = {"type": "tool", "name": TOOL_NAME}
        headers = {"x-api-key": self._api_key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        data = self._post(URL, headers, body, c.timeout_s)
        text, structured = None, None
        for block in data.get("content", []):
            if block.get("type") == "tool_use" and block.get("name") == TOOL_NAME:
                structured = block.get("input")
            elif block.get("type") == "text":
                text = (text or "") + block.get("text", "")
        usage = data.get("usage") or {}
        return ProviderResponse(text=text, data=structured, input_tokens=int(usage.get("input_tokens", 0)),
                                output_tokens=int(usage.get("output_tokens", 0)))

    def _is_quota(self, body_text: str) -> bool:
        return "credit balance" in body_text
