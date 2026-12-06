"""Central model configuration: purpose -> provider/model route, limits and prices.

Defaults: Claude (Anthropic) for every purpose. A purpose can be re-routed with
APEX_<PURPOSE>_PROVIDER / APEX_<PURPOSE>_MODEL; the default provider with
LLM_DEFAULT_PROVIDER. Prices are configuration (LLM_PRICES_JSON), never guessed:
an unpriced model reports cost as None.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Optional

PROVIDERS = ("anthropic", "openai", "gemini")
PURPOSES = ("default", "extraction", "reasoning", "synthesis", "grader", "agent")
_DEFAULT_MODEL_SETTING = {"anthropic": "ANTHROPIC_MODEL", "openai": "OPENAI_MODEL", "gemini": "GEMINI_MODEL"}
_KEY_SETTING = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


@dataclass(frozen=True)
class ModelRoute:
    purpose: str
    provider: str
    model: str
    max_tokens: int
    timeout_s: float
    max_retries: int


def resolve_route(purpose: str, settings, model_override: Optional[str] = None) -> ModelRoute:
    if purpose not in PURPOSES:
        raise ValueError(f"unknown LLM purpose {purpose!r}")
    p = purpose.upper()
    provider = (getattr(settings, f"APEX_{p}_PROVIDER", None) if purpose != "default" else None) \
        or settings.LLM_DEFAULT_PROVIDER
    if provider not in PROVIDERS:
        raise ValueError(f"unknown LLM provider {provider!r}")
    model = model_override or (getattr(settings, f"APEX_{p}_MODEL", None) if purpose != "default" else None) \
        or getattr(settings, _DEFAULT_MODEL_SETTING[provider])
    return ModelRoute(purpose, provider, model, settings.LLM_MAX_OUTPUT_TOKENS,
                      float(settings.LLM_TIMEOUT_SECONDS), int(settings.LLM_MAX_RETRIES))


def api_key(provider: str, settings) -> Optional[str]:
    name = _KEY_SETTING[provider]
    return getattr(settings, name, None) or os.environ.get(name) or None


def price_table(settings) -> dict:
    raw = (settings.LLM_PRICES_JSON or "").strip()
    if not raw:
        return {}
    table = json.loads(raw)
    for key, p in table.items():
        if ":" not in key or not {"input_per_mtok", "output_per_mtok"} <= set(p):
            raise ValueError(f"LLM_PRICES_JSON entry {key!r} must be 'provider:model' with input/output_per_mtok")
    return table


def cost_usd(prices: dict, provider: str, model: str, input_tokens: int, output_tokens: int) -> Optional[float]:
    p = prices.get(f"{provider}:{model}")
    if not p:
        return None
    return round(input_tokens / 1e6 * float(p["input_per_mtok"]) + output_tokens / 1e6 * float(p["output_per_mtok"]), 8)
