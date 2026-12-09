"""The LLM gateway: one validated, accounted path for every model call."""
from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Callable, Optional

from pydantic import BaseModel, ValidationError

from llm_gateway import config as cfg
from llm_gateway.errors import (LLMGatewayError, LLMInvalidOutput, LLMNotConfigured, LLMOutputTruncated,
                                 LLMRefused)
from llm_gateway.providers import PROVIDER_CLASSES, Provider, ProviderCall
from llm_gateway.types import LLMCallRecord, LLMRequest, LLMResult, Usage
from services.llm_provider import BaseLLMProvider

logger = logging.getLogger("apex.llm_gateway")

BACKOFF_BASE_S = 1.0
BACKOFF_CAP_S = 30.0
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

Recorder = Callable[[LLMCallRecord], None]


class LLMGateway:
    def __init__(self, providers: dict[str, Provider], settings, *, recorder: Optional[Recorder] = None,
                 sleep: Callable[[float], None] = time.sleep, rand: Callable[[], float] = random.random,
                 carries_deal_data: bool = True):
        """carries_deal_data=False only for gateways whose prompts are fixed and contain no deal data (the
        provider smoke check). Every other gateway is refused in live mode unless the deployment has set
        APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED."""
        self._carries_deal_data = carries_deal_data
        self._providers = providers
        self._settings = settings
        self._recorder = recorder
        self._sleep = sleep
        self._rand = rand
        self._prices = cfg.price_table(settings)

    # ------------------------------------------------------------------ public
    def generate(self, req: LLMRequest, *, recorder: Optional[Recorder] = None, budget=None) -> LLMResult:
        """`budget`: optional hook with reserve(tokens, cost_usd) / settle(r, tokens, cost) /
        release(r); a reservation is taken before every provider call."""
        route = cfg.resolve_route(req.purpose, self._settings, req.model)
        provider = self._providers.get(route.provider)
        if (getattr(self._settings, "APEX_LLM_MODE", None) == "live" and self._carries_deal_data
                and not getattr(self._settings, "APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED", False)):
            raise LLMNotConfigured("sending deal data to an external model provider is not authorised "
                                   "(APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED is off)", provider=route.provider)
        if provider is None or not provider.configured():
            raise LLMNotConfigured(f"provider {route.provider} is not configured", provider=route.provider)
        if getattr(self._settings, "APEX_LLM_MODE", None) == "live" and self._carries_deal_data:
            # Fail closed: a live call that carries deal data must be reserved against a workspace budget and
            # written to the llm_calls ledger. A caller that has neither is a wiring bug, not a reason to spend.
            if budget is None:
                raise LLMNotConfigured("live model call refused: no workspace budget is bound to this call",
                                       provider=route.provider)
            if (recorder or self._recorder) is None:
                raise LLMNotConfigured("live model call refused: no usage ledger is bound to this call",
                                       provider=route.provider)

        schema = req.json_schema
        if req.output_model is not None:
            schema = req.output_model.model_json_schema()
        call = ProviderCall(system=req.system, prompt=req.prompt, model=route.model,
                            max_tokens=req.max_tokens or route.max_tokens, temperature=req.temperature,
                            timeout_s=route.timeout_s, json_schema=schema)

        usage, started, attempts = Usage(), time.monotonic(), 0
        resp, attempts = self._call_with_retries(provider, route, call, req, usage, attempts, recorder, budget)
        if schema is None:
            return self._result(route, req, resp.text or "", None, usage, started, attempts)

        try:
            data, output = self._parse(resp, req)
            repaired = False
        except LLMInvalidOutput as first:
            # One repair round, then a typed failure. Invalid output is never returned.
            repair = ProviderCall(**{**call.__dict__, "prompt": (
                f"{req.prompt}\n\nYour previous answer was rejected: {first}. "
                "Return only a JSON object that satisfies the required schema.")})
            resp, attempts = self._call_with_retries(provider, route, repair, req, usage, attempts, recorder, budget)
            data, output = self._parse(resp, req)
            repaired = True
        result = self._result(route, req, data, output, usage, started, attempts)
        result.repaired = repaired
        return result

    # ------------------------------------------------------------------ internals
    # Fixed allowance for message framing and any system tokens the API adds (tool or format instructions).
    INPUT_OVERHEAD_TOKENS = 2048

    def _estimate(self, route, call) -> tuple[int, Optional[float]]:
        """Upper bound for one call: input at one token per UTF-8 byte of everything sent (a byte-level tokenizer
        never emits more tokens than bytes) plus a fixed framing allowance, and the full output allowance (thinking
        counts as output and is capped by max_tokens). A call whose billing is unknown is charged at this bound."""
        sent = call.system + call.prompt + (json.dumps(call.json_schema) if call.json_schema else "")
        input_est, output_est = len(sent.encode("utf-8")) + self.INPUT_OVERHEAD_TOKENS, call.max_tokens
        return input_est + output_est, cfg.cost_usd(self._prices, route.provider, route.model, input_est, output_est)

    def _call_with_retries(self, provider, route, call, req, usage, attempts, recorder, budget=None):
        for retry in range(route.max_retries + 1):
            attempts += 1
            estimate = self._estimate(route, call)
            reservation = budget.reserve(*estimate) if budget is not None else None
            t0 = time.monotonic()
            try:
                resp = provider.call(call)
            except LLMGatewayError as exc:
                possible = getattr(exc, "billing_unknown", False)
                if reservation is not None:
                    if possible:   # may have been billed: keep the whole reservation as spent (upper bound)
                        budget.settle(reservation, estimate[0], estimate[1])
                    else:
                        budget.release(reservation)
                self._record(recorder, route, req, attempts, exc.code, Usage(), t0,
                             cost_override=estimate[1] if possible else None)
                logger.warning("llm call failed provider=%s model=%s purpose=%s attempt=%d code=%s",
                               route.provider, route.model, req.purpose, attempts, exc.code)
                if not exc.retryable or retry == route.max_retries:
                    raise
                delay = min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** retry)) * (0.5 + self._rand())
                self._sleep(max(delay, exc.retry_after or 0.0))
                continue
            except BaseException as exc:
                # not a typed provider outcome (worker shutdown, an unwrapped library error): the request may have
                # reached the provider, so it is charged as a possible cost at the reserved upper bound
                if reservation is not None:
                    try:
                        budget.settle(reservation, estimate[0], estimate[1])
                    except Exception:                      # never mask the original exception
                        logger.exception("could not settle an interrupted llm call; its reservation stays held")
                try:
                    self._record(recorder, route, req, attempts, "LLM_INTERRUPTED", Usage(), t0,
                                 cost_override=estimate[1])
                except Exception:
                    logger.exception("could not record an interrupted llm call")
                logger.warning("llm call interrupted provider=%s model=%s purpose=%s attempt=%d error=%s",
                               route.provider, route.model, req.purpose, attempts, type(exc).__name__)
                raise
            call_usage = Usage(resp.input_tokens, resp.output_tokens)
            usage.add(call_usage)
            if reservation is not None:
                budget.settle(reservation, resp.input_tokens + resp.output_tokens,
                              cfg.cost_usd(self._prices, route.provider, route.model,
                                           resp.input_tokens, resp.output_tokens))
            stop = getattr(resp, "stop_reason", None)
            if stop in ("refusal", "max_tokens"):
                err = LLMRefused if stop == "refusal" else LLMOutputTruncated
                self._record(recorder, route, req, attempts, err.code, call_usage, t0)
                logger.warning("llm call stopped provider=%s model=%s purpose=%s attempt=%d stop=%s",
                               route.provider, route.model, req.purpose, attempts, stop)
                raise err(f"{route.provider} stopped with {stop}", provider=route.provider)
            self._record(recorder, route, req, attempts, "succeeded", call_usage, t0)
            logger.info("llm call ok provider=%s model=%s purpose=%s attempt=%d in=%d out=%d",
                        route.provider, route.model, req.purpose, attempts, resp.input_tokens, resp.output_tokens)
            return resp, attempts
        raise AssertionError("unreachable")

    @staticmethod
    def _parse(resp, req: LLMRequest):
        data = resp.data
        if data is None:
            text = _FENCE.sub("", (resp.text or "").strip())
            try:
                data = json.loads(text)
            except ValueError:
                raise LLMInvalidOutput("output was not valid JSON") from None
        if not isinstance(data, dict):
            raise LLMInvalidOutput("output was not a JSON object")
        if req.output_model is None:
            return data, None
        try:
            output = req.output_model.model_validate(data)
        except ValidationError as exc:
            fields = sorted({".".join(map(str, e["loc"])) or "<root>" for e in exc.errors()})[:10]
            raise LLMInvalidOutput(f"output failed schema validation at {fields}") from None
        return output.model_dump(mode="json"), output

    def _result(self, route, req, data, output, usage, started, attempts) -> LLMResult:
        return LLMResult(provider=route.provider, model=route.model, purpose=req.purpose, data=data, output=output,
                         usage=usage, cost_usd=cfg.cost_usd(self._prices, route.provider, route.model,
                                                            usage.input_tokens, usage.output_tokens),
                         latency_ms=int((time.monotonic() - started) * 1000), attempts=attempts)

    def _record(self, recorder, route, req, attempt, status, usage: Usage, t0, cost_override=None) -> None:
        """cost_override: for a failed call that may have been billed, the reserved upper bound is recorded as
        its cost (a possible charge), so the ledger never under-states spend."""
        sink = recorder or self._recorder
        if sink is None:
            return
        cost = cost_override if cost_override is not None else cfg.cost_usd(
            self._prices, route.provider, route.model, usage.input_tokens, usage.output_tokens)
        sink(LLMCallRecord(provider=route.provider, model=route.model, purpose=req.purpose, attempt=attempt,
                           status=status, usage=usage, cost_usd=cost,
                           latency_ms=int((time.monotonic() - t0) * 1000), metadata=dict(req.metadata)))


def build_gateway(settings=None, *, http=None, recorder: Optional[Recorder] = None, **kw) -> LLMGateway:
    """Gateway with every provider adapter, keyed by central configuration."""
    if settings is None:
        from core.config import settings as settings  # noqa: PLW0127
    providers = {}
    for name, cls in PROVIDER_CLASSES.items():
        if name == "anthropic":
            providers[name] = cls(cfg.api_key(name, settings), http=http,
                                  base_url=getattr(settings, "ANTHROPIC_BASE_URL", None),
                                  effort=getattr(settings, "LLM_EFFORT", None),
                                  expected_workspace=getattr(settings, "ANTHROPIC_EXPECTED_WORKSPACE_ID", None))
        else:
            providers[name] = cls(cfg.api_key(name, settings), http=http)
    return LLMGateway(providers, settings, recorder=recorder, **kw)


def workspace_recorder(session_factory, workspace_id: int, *, job_id: Optional[int] = None, clock=None) -> Recorder:
    """A ledger sink writing one llm_calls row per provider call (no prompt, output or key), in its own session."""
    from datetime import datetime, timezone

    now = clock or (lambda: datetime.now(timezone.utc))

    def record(rec: LLMCallRecord) -> None:
        from db.models import LLMCall

        db = session_factory()
        try:
            db.add(LLMCall(workspace_id=workspace_id, job_id=job_id, provider=rec.provider, model=rec.model,
                           purpose=rec.purpose, attempt=rec.attempt, status=rec.status,
                           input_tokens=rec.usage.input_tokens, output_tokens=rec.usage.output_tokens,
                           cost_usd=rec.cost_usd, latency_ms=rec.latency_ms, created_at=now()))
            db.commit()
        finally:
            db.close()

    return record


class BoundGateway:
    """A gateway bound to one workspace: every call is reserved against the workspace budget before it is sent and
    written to the llm_calls ledger. Callers outside the agent runtime (e.g. IC report sections) use this."""

    def __init__(self, gateway: LLMGateway, *, budget, recorder: Recorder):
        self._gateway, self._budget, self._recorder = gateway, budget, recorder

    def generate(self, req: LLMRequest) -> LLMResult:
        return self._gateway.generate(req, recorder=self._recorder, budget=self._budget)


def bind_to_workspace(gateway: LLMGateway, session_factory, workspace_id: int, *, job_id: Optional[int] = None,
                      clock=None) -> BoundGateway:
    from agent_runtime.budget import WorkspaceBudgetGuard

    kw = {"clock": clock} if clock else {}
    return BoundGateway(gateway, budget=WorkspaceBudgetGuard(session_factory, workspace_id, **kw),
                        recorder=workspace_recorder(session_factory, workspace_id, job_id=job_id, clock=clock))


class GatewayLLMProvider(BaseLLMProvider):
    """The v1 `BaseLLMProvider` interface on top of the gateway, so existing
    services (extraction, reasoning, investor review) use the gateway unchanged."""

    def __init__(self, gateway: LLMGateway, purpose: str = "default"):
        self._gateway = gateway
        self._purpose = purpose
        self._budget = None
        self._recorder = None

    def bind_workspace(self, workspace_id: int, session_factory, clock=None) -> "GatewayLLMProvider":
        """M9: every v1 call is reserved against the workspace's monthly budget before it is sent and recorded in
        the llm_calls ledger (job_id empty), exactly as v2 agent calls are."""
        from agent_runtime.budget import WorkspaceBudgetGuard

        self._budget = WorkspaceBudgetGuard(session_factory, workspace_id)
        self._recorder = workspace_recorder(session_factory, workspace_id, clock=clock)
        return self

    def _generate(self, req: LLMRequest):
        return self._gateway.generate(req, recorder=self._recorder, budget=self._budget)

    def generate_structured(self, system_prompt, user_prompt, schema, model_name=None, **kwargs):
        r = self._generate(LLMRequest(system=system_prompt, prompt=user_prompt, json_schema=schema or {},
                                      purpose=self._purpose, model=model_name))
        return r.data, {"input": r.usage.input_tokens, "output": r.usage.output_tokens, "latency_ms": r.latency_ms,
                        "provider": r.provider, "model": r.model, "cost_usd": r.cost_usd}

    def generate_text(self, system_prompt, user_prompt, model_name=None):
        r = self._generate(LLMRequest(system=system_prompt, prompt=user_prompt, purpose=self._purpose,
                                      model=model_name))
        return r.data, {"input": r.usage.input_tokens, "output": r.usage.output_tokens, "latency_ms": r.latency_ms}
