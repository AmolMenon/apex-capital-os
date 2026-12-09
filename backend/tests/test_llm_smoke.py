"""Live provider smoke test: safety of the runner and of its manual workflow (no network)."""
import importlib.util
import shutil
from pathlib import Path

import pytest

from core.config import Settings
from llm_gateway.smoke import PROMPT, run
from tests.support.llm_fakes import FakeHTTP, FakeHTTPResponse

pytestmark = pytest.mark.unit
REPO = Path(__file__).resolve().parents[2]
KEY = "sk-test-SECRET-KEY-VALUE"

OK = {"anthropic": {"content": [{"type": "text", "text": '{"sum": 5}'}], "stop_reason": "end_turn",
                    "usage": {"input_tokens": 20, "output_tokens": 4}},
      "openai": {"choices": [{"message": {"content": '{"sum": 5}'}}], "usage": {"prompt_tokens": 20, "completion_tokens": 4}},
      "gemini": {"candidates": [{"content": {"parts": [{"text": '{"sum": 5}'}]}}],
                 "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 4}}}


def _run(provider, http, **keys):
    lines = []
    code = run(provider, Settings(_env_file=None, **keys), http=http, out=lines.append)
    return code, "\n".join(lines)


def _assert_no_secrets(output):
    assert KEY not in output and PROMPT not in output and "sum" not in output.replace("output_tokens", "")


@pytest.mark.parametrize("name, key_field", [("anthropic", "ANTHROPIC_API_KEY"), ("openai", "OPENAI_API_KEY"),
                                             ("gemini", "GEMINI_API_KEY")])
def test_single_provider_pass_reports_metadata_only(name, key_field):
    http = FakeHTTP(FakeHTTPResponse(200, OK[name]))
    code, out = _run(name, http, **{key_field: KEY})
    assert code == 0 and f"provider={name}" in out and "outcome=PASS" in out and "input_tokens=20" in out
    _assert_no_secrets(out)
    assert len(http.requests) == 1


def test_all_runs_each_configured_provider_and_skips_others():
    http = FakeHTTP(FakeHTTPResponse(200, OK["anthropic"]), FakeHTTPResponse(200, OK["gemini"]))
    code, out = _run("all", http, ANTHROPIC_API_KEY=KEY, GEMINI_API_KEY=KEY)
    assert code == 0 and "provider=openai outcome=SKIPPED_NOT_CONFIGURED" in out and out.count("PASS") == 2


def test_failure_reports_only_the_error_code():
    http = FakeHTTP(FakeHTTPResponse(401, {"error": {"message": f"invalid key {KEY} for prompt {PROMPT}"}}))
    code, out = _run("anthropic", http, ANTHROPIC_API_KEY=KEY)
    assert code == 1 and "outcome=FAIL code=LLM_AUTH_FAILED" in out
    _assert_no_secrets(out)


def test_wrong_answer_fails_without_printing_it():
    wrong = {"content": [{"type": "text", "text": '{"sum": 4242}'}], "stop_reason": "end_turn",
             "usage": {"input_tokens": 1, "output_tokens": 1}}
    code, out = _run("anthropic", FakeHTTP(FakeHTTPResponse(200, wrong)), ANTHROPIC_API_KEY=KEY)
    assert code == 1 and "WRONG_ANSWER" in out and "4242" not in out


def test_requested_but_unconfigured_provider_is_an_error():
    assert _run("openai", FakeHTTP())[0] == 2
    assert _run("all", FakeHTTP())[0] == 2


# --------------------------------------------------------------------------- workflow safety
def _lint():
    spec = importlib.util.spec_from_file_location("lint", REPO / "scripts" / "check_db_workflows.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("old, new, rule", [
    ("  workflow_dispatch:", "  push:\n  workflow_dispatch:", "P1"),
    ("  workflow_dispatch:", "  schedule:\n    - cron: '0 0 * * *'\n  workflow_dispatch:", "P1"),
    ("vars.APEX_LLM_SMOKE_ENABLED == 'true' && ", "", "P3"),
    ("    environment: llm-smoke", "    environment: staging", "P5"),
    ('run: python -m llm_gateway.smoke --provider "$SMOKE_PROVIDER"',
     "run: python -m llm_gateway.smoke --provider ${{ inputs.provider }}", "P7"),
    ("permissions: {}", "permissions: read-all", "P2"),
])
def test_smoke_workflow_lint_rejects_unsafe_changes(tmp_path, old, new, rule):
    d = tmp_path / "wf"
    shutil.copytree(REPO / ".github" / "workflows", d)
    p = d / "llm-smoke.yml"
    p.write_text(p.read_text().replace(old, new, 1))
    assert any(rule in x and "llm-smoke" in x for x in _lint().check(d))


def test_provider_keys_only_in_the_smoke_workflow(tmp_path):
    d = tmp_path / "wf"
    shutil.copytree(REPO / ".github" / "workflows", d)
    ci = d / "ci.yml"
    ci.write_text(ci.read_text().replace("run: python scripts/check_production_boundaries.py",
                                         "run: echo ${{ secrets.ANTHROPIC_API_KEY }}", 1))
    assert any("ci.yml: W2" in x for x in _lint().check(d))


def test_smoke_never_triggers_in_ci():
    import yaml

    doc = yaml.safe_load((REPO / ".github" / "workflows" / "llm-smoke.yml").read_text())
    assert set(doc.get("on", doc.get(True))) == {"workflow_dispatch"}
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    assert "llm_gateway.smoke" not in ci and "ANTHROPIC_API_KEY" not in ci


def test_smoke_output_cap_leaves_room_for_thinking():
    """Thinking tokens count as output on current Anthropic models: a 64-token cap made every smoke call end at
    max_tokens (now a typed failure). The cap must leave room for reasoning yet keep one call cheap."""
    from llm_gateway import smoke

    assert 512 <= smoke.SMOKE_MAX_OUTPUT_TOKENS <= 2048
