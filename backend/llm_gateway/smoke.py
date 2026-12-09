"""Live provider smoke test (manual, protected workflow only: llm-smoke.yml).

Sends ONE fixed, synthetic, non-confidential request per selected provider through
the gateway and checks the structured answer. Prints only provider, model,
outcome, latency and token counts: never API keys, prompts or response content.

Usage: python -m llm_gateway.smoke --provider {all,anthropic,openai,gemini}
Exit: 0 all requested providers passed; 1 a provider failed; 2 usage / a
requested provider is not configured.
"""
from __future__ import annotations

import argparse
import sys

from pydantic import BaseModel

from llm_gateway.config import PROVIDERS, api_key
from llm_gateway.gateway import build_gateway
from llm_gateway.types import LLMRequest

SYSTEM = "You are a calculator used for an automated connectivity check."
PROMPT = "Compute 2 + 3. Respond with the result as the integer field `sum`."  # synthetic, no customer data


SMOKE_MAX_OUTPUT_TOKENS = 1024


class SmokeAnswer(BaseModel):
    sum: int


def run(provider_arg: str, settings, http=None, out=print) -> int:
    targets = list(PROVIDERS) if provider_arg == "all" else [provider_arg]
    configured = [p for p in targets if api_key(p, settings)]
    if provider_arg != "all" and not configured:
        out(f"provider={provider_arg} outcome=NOT_CONFIGURED")
        return 2
    if not configured:
        out("outcome=NO_PROVIDER_CONFIGURED")
        return 2
    failures = 0
    for name in targets:
        if name not in configured:
            out(f"provider={name} outcome=SKIPPED_NOT_CONFIGURED")
            continue
        # thinking models count their reasoning as output, so a tiny cap ends every call at max_tokens;
        # 1,024 tokens bounds the cost of one smoke call to a few cents at current prices
        overrides = settings.model_copy(update={"LLM_DEFAULT_PROVIDER": name, "LLM_MAX_RETRIES": 1,
                                                "LLM_MAX_OUTPUT_TOKENS": SMOKE_MAX_OUTPUT_TOKENS})
        gateway = build_gateway(overrides, http=http, carries_deal_data=False)   # fixed prompt, no deal data
        try:
            r = gateway.generate(LLMRequest(system=SYSTEM, prompt=PROMPT, output_model=SmokeAnswer))
            ok = r.output.sum == 5
            out(f"provider={name} model={r.model} outcome={'PASS' if ok else 'WRONG_ANSWER'} "
                f"latency_ms={r.latency_ms} input_tokens={r.usage.input_tokens} output_tokens={r.usage.output_tokens}")
            failures += 0 if ok else 1
        except Exception as exc:  # report only the typed code, never the message body
            out(f"provider={name} outcome=FAIL code={getattr(exc, 'code', type(exc).__name__)}")
            failures += 1
    return 1 if failures else 0


def main(argv=None) -> int:
    from core.config import settings

    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", choices=["all", *PROVIDERS], required=True)
    return run(ap.parse_args(argv).provider, settings)


if __name__ == "__main__":
    sys.exit(main())
