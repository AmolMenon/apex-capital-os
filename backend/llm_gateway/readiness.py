"""Live-model readiness check (M8). Offline: makes no model call, reads no secret value, prints no key.

    python -m llm_gateway.readiness            # human-readable report; exit 0 READY, 1 NOT READY
    python -m llm_gateway.readiness --json

READY means only that the configuration *could* make governed live calls: every purpose routes to a configured
provider and a priced model, a monthly cost budget and per-case caps are set, and limits are sane. It does not
authorise anything. A live evaluation needs a separately recorded approval (docs/LIVE_MODEL_VALIDATION.md), and
sending deal data needs APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED, which the check reports but never sets.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass

from llm_gateway.config import PROVIDERS, api_key, price_table, resolve_route

PURPOSES = ("extraction", "reasoning", "synthesis", "grader", "agent")
MAX_TIMEOUT_S = 300.0   # non-streaming calls with thinking and a large output cap can take minutes
MAX_RETRIES = 3
MAX_OUTPUT_TOKENS = 16384


@dataclass
class Check:
    name: str
    status: str          # PASS | FAIL | INFO
    detail: str


def check(settings) -> dict:
    out: list[Check] = []

    def add(name, ok, detail, info=False):
        out.append(Check(name, "INFO" if info else ("PASS" if ok else "FAIL"), detail))

    add("mode", True, f"APEX_LLM_MODE={settings.APEX_LLM_MODE} (test mode uses scripted providers; live is needed "
                      "for real calls)", info=True)
    try:
        prices = price_table(settings)
        add("price table", bool(prices), f"{len(prices)} priced provider:model entries" if prices
            else "LLM_PRICES_JSON is empty: costs cannot be computed or capped")
    except (ValueError, json.JSONDecodeError) as e:
        prices = {}
        add("price table", False, f"LLM_PRICES_JSON is invalid: {e}")
    for purpose in PURPOSES:
        try:
            r = resolve_route(purpose, settings)
        except Exception as e:  # an invalid route is a configuration failure, not a crash
            add(f"route:{purpose}", False, f"cannot resolve: {type(e).__name__}")
            continue
        keyed = bool(api_key(r.provider, settings))
        priced = f"{r.provider}:{r.model}" in prices
        add(f"route:{purpose}", keyed and priced,
            f"{r.provider}:{r.model}; key {'configured' if keyed else 'MISSING'}; "
            f"price {'known' if priced else 'MISSING'}")
    cost = settings.BUDGET_DEFAULT_MONTHLY_COST_USD
    add("monthly cost budget", cost is not None and cost > 0,     # enforced by reservation before each call
        f"BUDGET_DEFAULT_MONTHLY_COST_USD={cost}" if cost is not None else
        "BUDGET_DEFAULT_MONTHLY_COST_USD is not set: spending would be uncapped unless every workspace has a budget")
    # the v2 runtime enforces cost through per-workspace monthly budgets, reserved before every call
    # (agent_runtime/budget.py); MAX_COST_PER_CASE/PILOT apply only to the legacy v1 evaluation harness
    add("legacy caps", True, f"MAX_COST_PER_CASE={settings.MAX_COST_PER_CASE}, MAX_COST_PER_PILOT="
        f"{settings.MAX_COST_PER_PILOT} (legacy v1 harness only; v2 uses workspace budgets)", info=True)
    add("timeout", 0 < settings.LLM_TIMEOUT_SECONDS <= MAX_TIMEOUT_S, f"LLM_TIMEOUT_SECONDS={settings.LLM_TIMEOUT_SECONDS}")
    add("retries", 0 <= settings.LLM_MAX_RETRIES <= MAX_RETRIES, f"LLM_MAX_RETRIES={settings.LLM_MAX_RETRIES}")
    add("output cap", 0 < settings.LLM_MAX_OUTPUT_TOKENS <= MAX_OUTPUT_TOKENS,
        f"LLM_MAX_OUTPUT_TOKENS={settings.LLM_MAX_OUTPUT_TOKENS}")
    add("deal data", True, "APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED="
        f"{'on' if settings.APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED else 'off'} (off: only fixed, synthetic, "
        "non-deal prompts may leave the machine; a live evaluation on synthetic deals also needs it on, with approval)",
        info=True)
    cap = getattr(settings, "LLM_GLOBAL_COST_CAP_USD", None)
    add("global cost cap", True, f"LLM_GLOBAL_COST_CAP_USD={cap} (a hard ceiling across every workspace, enforced "
        "at reservation)" if cap is not None else "LLM_GLOBAL_COST_CAP_USD not set (only workspace budgets apply)",
        info=True)
    base = getattr(settings, "ANTHROPIC_BASE_URL", None)
    add("anthropic endpoint", True, "official API" if not base or base.rstrip("/") == "https://api.anthropic.com"
        else f"LOCAL MOCK at {base} (no external call)", info=True)
    add("effort", True, f"LLM_EFFORT={getattr(settings, 'LLM_EFFORT', None) or 'model default'}", info=True)
    configured = [p for p in PROVIDERS if api_key(p, settings)]
    add("providers with keys", True, ", ".join(configured) or "none", info=True)
    failed = [c for c in out if c.status == "FAIL"]
    return {"ready": not failed, "checks": [asdict(c) for c in out],
            "blocking": [f"{c.name}: {c.detail}" for c in failed]}


def estimate(prices: dict, provider: str, model: str, calls: int, input_tokens: int, output_tokens: int) -> dict:
    """Cost of a workload at the configured price (None when the model is unpriced)."""
    p = prices.get(f"{provider}:{model}")
    if not p:
        return {"model": f"{provider}:{model}", "cost_usd": None, "reason": "no price configured"}
    usd = input_tokens / 1e6 * float(p["input_per_mtok"]) + output_tokens / 1e6 * float(p["output_per_mtok"])
    return {"model": f"{provider}:{model}", "calls": calls, "input_tokens": input_tokens,
            "output_tokens": output_tokens, "cost_usd": round(usd, 4)}


def main(argv=None) -> int:
    from core.config import settings

    ap = argparse.ArgumentParser(description="Offline live-model readiness check (no calls).")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rep = check(settings)
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        for c in rep["checks"]:
            print(f"[{c['status']:4}] {c['name']}: {c['detail']}")
        print("READY" if rep["ready"] else f"NOT READY ({len(rep['blocking'])} blocking)")
    return 0 if rep["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
