"""Google Gemini generateContent adapter (pluggable). The API key travels in a
header, never in the URL (SYSTEM_AUDIT S3)."""
import json

from llm_gateway.providers.base import Provider, ProviderCall, ProviderResponse

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiProvider(Provider):
    name = "gemini"

    def call(self, c: ProviderCall) -> ProviderResponse:
        prompt = c.prompt
        config = {"maxOutputTokens": c.max_tokens, "temperature": c.temperature}
        if c.json_schema is not None:
            # Gemini's responseSchema accepts only an OpenAPI subset, so the schema is
            # stated in the prompt and the gateway validates the result.
            config["responseMimeType"] = "application/json"
            prompt = f"{prompt}\n\nRespond with JSON matching this JSON Schema:\n{json.dumps(c.json_schema)}"
        body = {
            "systemInstruction": {"parts": [{"text": c.system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": config,
        }
        headers = {"x-goog-api-key": self._api_key, "content-type": "application/json"}
        data = self._post(URL.format(model=c.model), headers, body, c.timeout_s)
        parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        text = "".join(p.get("text", "") for p in parts) or None
        usage = data.get("usageMetadata") or {}
        return ProviderResponse(text=text, data=None, input_tokens=int(usage.get("promptTokenCount", 0)),
                                output_tokens=int(usage.get("candidatesTokenCount", 0)))

    def _is_quota(self, body_text: str) -> bool:
        return "per day" in body_text or "billing" in body_text
