"""A local stand-in for the Anthropic Messages API, for the offline rehearsal of the live model evaluation.

Test-only (never imported by application code). It listens on 127.0.0.1 and answers POST /v1/messages in the
Messages API's wire format, so the real adapter, gateway, budget, ledger, worker and validators run exactly as they
would against the real API, with no network call and no cost:

* diligence stages (system prompt names the STAGE) are answered by the rule-based analyst used by the acceptance
  cases (tests/support/diligence_fakes.py), including its deliberately faulty drafts;
* IC report sections are answered by the "faithful" scripted writer of tests/evaluation/ic_ai_eval.py;
* anything else gets HTTP 400, so an unexpected call surfaces instead of passing silently.

It also enforces the request rules of current Claude models that a live call would hit: no sampling parameters, no
forced tool_choice, no disabled thinking, a JSON schema in output_config.format whose objects all set
additionalProperties false and which uses no length or numeric bounds. A violation is answered with HTTP 400.

Every request is appended to a JSON-lines log (sizes and labels only, never content), which the rehearsal uses to
measure the call count and token volume of a full case. Usage is reported as characters / 4 (an estimate).

    python -m tests.support.mock_anthropic --port 8765 --log /path/outside/repo/mock_calls.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_FORBIDDEN_KEYS = ("minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                   "multipleOf", "pattern", "minItems", "maxItems")


def contract_problem(body: dict) -> str | None:
    """The first rule of the current Messages API this request breaks, or None."""
    for k in ("temperature", "top_p", "top_k"):
        if k in body:
            return f"{k} is not supported on this model"
    tc = body.get("tool_choice") or {}
    if tc.get("type") in ("any", "tool"):
        return 'tool_choice: type "tool" and "any" are not supported for this model.'
    th = body.get("thinking") or {}
    if th.get("type") == "disabled" or "budget_tokens" in th:
        return "thinking.type disabled / budget_tokens is not supported on this model"
    fmt = ((body.get("output_config") or {}).get("format") or {})
    if fmt:
        if fmt.get("type") != "json_schema" or not isinstance(fmt.get("schema"), dict):
            return "output_config.format must be {type: json_schema, schema: {...}}"
        problem = _schema_problem(fmt["schema"])
        if problem:
            return problem
    if not isinstance(body.get("max_tokens"), int) or body["max_tokens"] < 1:
        return "max_tokens is required"
    return None


def _schema_problem(node, path="$") -> str | None:
    if isinstance(node, list):
        for i, n in enumerate(node):
            p = _schema_problem(n, f"{path}[{i}]")
            if p:
                return p
        return None
    if not isinstance(node, dict):
        return None
    for k in _FORBIDDEN_KEYS:
        if k in node:
            return f"{path}: '{k}' is not supported in output_config.format schemas"
    if (node.get("type") == "object" or "properties" in node) and node.get("additionalProperties") is not False:
        return f"{path}: objects must set additionalProperties to false"
    for k, v in node.items():
        p = _schema_problem(v, f"{path}.{k}")
        if p:
            return p
    return None


class Responder:
    def __init__(self):
        from tests.support.diligence_fakes import RuleBasedAnalyst

        self.analyst = RuleBasedAnalyst()
        self.lock = threading.Lock()

    def answer(self, body: dict) -> tuple[str, dict]:
        """(kind, structured output) for a valid request."""
        from llm_gateway.providers.base import ProviderCall

        system = body.get("system") or ""
        prompt = body["messages"][-1]["content"]
        if re.search(r"STAGE: \w+", system):
            call = ProviderCall(system=system, prompt=prompt, model=body["model"], max_tokens=body["max_tokens"],
                                temperature=0.0, timeout_s=60, json_schema=None)
            with self.lock:   # the analyst keeps per-call state
                data = self.analyst.call(call).data
            return "stage:" + re.search(r"STAGE: (\w+)", system).group(1), data
        from tests.evaluation import ic_ai_eval as E

        try:
            payload = E._payload(prompt)
        except (ValueError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict) and "subsections" in payload and "section" in payload:
            return "ic_section", {"blocks": E.faithful_blocks(payload)}
        raise LookupError("the mock has no scripted answer for this request")


MOCK_WORKSPACE_ID = "wrkspc_localmock"     # what a real response's anthropic-workspace-id header would carry


def make_handler(responder: Responder, log_path: str | None, dump_dir: str | None = None):
    log_lock = threading.Lock()
    seq = [0]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):    # quiet
            pass

        def _send(self, status: int, obj: dict) -> None:
            data = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("anthropic-workspace-id", MOCK_WORKSPACE_ID)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _log(self, rec: dict) -> None:
            if log_path:
                with log_lock, open(log_path, "a") as f:
                    f.write(json.dumps(rec) + "\n")

        def do_POST(self):  # noqa: N802
            if self.path != "/v1/messages":
                return self._send(404, {"type": "error", "error": {"type": "not_found_error", "message": "not found"}})
            if not self.headers.get("x-api-key") or not self.headers.get("anthropic-version"):
                return self._send(401, {"type": "error", "error": {"type": "authentication_error",
                                                                   "message": "missing x-api-key"}})
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            if dump_dir:     # full request bodies, for auditing exactly what would leave the machine
                with log_lock:
                    seq[0] += 1
                    with open(f"{dump_dir}/request_{seq[0]:04d}.json", "w") as f:
                        json.dump(body, f)
            sys_chars = len(body.get("system") or "")
            prompt_chars = sum(len(m.get("content") or "") for m in body.get("messages") or [])
            schema_chars = len(json.dumps(((body.get("output_config") or {}).get("format") or {}).get("schema") or {}))
            rec = {"model": body.get("model"), "max_tokens": body.get("max_tokens"),
                   "effort": (body.get("output_config") or {}).get("effort"),
                   "system_chars": sys_chars, "prompt_chars": prompt_chars, "schema_chars": schema_chars}
            problem = contract_problem(body)
            if problem:
                self._log(rec | {"status": 400, "problem": problem})
                return self._send(400, {"type": "error", "error": {"type": "invalid_request_error",
                                                                   "message": problem}})
            try:
                kind, out = responder.answer(body)
            except LookupError as e:
                self._log(rec | {"status": 400, "problem": str(e)})
                return self._send(400, {"type": "error", "error": {"type": "invalid_request_error",
                                                                   "message": str(e)}})
            text = json.dumps(out)
            usage = {"input_tokens": max(1, (sys_chars + prompt_chars + schema_chars) // 4),
                     "output_tokens": max(1, len(text) // 4)}
            self._log(rec | {"status": 200, "kind": kind, "output_chars": len(text)} | usage)
            self._send(200, {"id": "msg_mock", "type": "message", "role": "assistant", "model": body["model"],
                             "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}],
                             "stop_reason": "end_turn", "usage": usage})

    return Handler


def serve(port: int, log_path: str | None, dump_dir: str | None = None) -> ThreadingHTTPServer:
    if dump_dir:
        os.makedirs(dump_dir, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(Responder(), log_path, dump_dir))
    return server


def main() -> int:  # pragma: no cover - long-running process
    ap = argparse.ArgumentParser(description="Local mock of the Anthropic Messages API (offline rehearsal only).")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--log", default=None, help="JSON-lines request log (sizes only); keep outside the repository")
    ap.add_argument("--dump-dir", default=None, help="write each full request body here (outside the repository)")
    a = ap.parse_args()
    server = serve(a.port, a.log, a.dump_dir)
    print(f"mock Anthropic Messages API on http://127.0.0.1:{a.port}/v1/messages", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
