"""OpenAI Chat Completions adapter (pluggable)."""
from llm_gateway.providers.base import Provider, ProviderCall, ProviderResponse

URL = "https://api.openai.com/v1/chat/completions"


class OpenAIProvider(Provider):
    name = "openai"

    def call(self, c: ProviderCall) -> ProviderResponse:
        body = {
            "model": c.model,
            "max_completion_tokens": c.max_tokens,
            "temperature": c.temperature,
            "messages": [{"role": "system", "content": c.system}, {"role": "user", "content": c.prompt}],
        }
        if c.json_schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "result", "schema": c.json_schema, "strict": False}}
        headers = {"Authorization": f"Bearer {self._api_key}", "content-type": "application/json"}
        data = self._post(URL, headers, body, c.timeout_s)
        choices = data.get("choices") or [{}]
        text = (choices[0].get("message") or {}).get("content")
        usage = data.get("usage") or {}
        return ProviderResponse(text=text, data=None, input_tokens=int(usage.get("prompt_tokens", 0)),
                                output_tokens=int(usage.get("completion_tokens", 0)))

    def _is_quota(self, body_text: str) -> bool:
        return "insufficient_quota" in body_text

