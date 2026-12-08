"""Stage 4: AI-quality evaluation of the IC report generator through the real LLM gateway with a scripted mock
model (no network, no live model, no cost). See tests/evaluation/ic_ai_eval.py for what is real and what is scripted.

IC_EVAL_OUT=<dir> writes ic_ai_eval.json and ic_ai_eval.md. IC_EVAL_ALLOW_FAIL=1 records results without failing
(used to capture the before-fix baseline)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from reports.ic import service as S
from tests.evaluation import ic_ai_eval as E
from tests.test_ic_reports import _close, _consumer, _s, ready  # noqa: F401 (fixtures)
from tests.test_diligence_workflow import api, completed, deal, gateway, start, work  # noqa: F401 (fixtures)


def test_ic_report_ai_evaluation(ready):  # noqa: F811
    s = _s()
    sc = E.evaluate(s, lambda gen: S.create(s, ready.ws, ready.decision, ready.user.id, gen))
    out = os.environ.get("IC_EVAL_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        Path(out, "ic_ai_eval.json").write_text(json.dumps(sc, indent=1, default=str))
        Path(out, "ic_ai_eval.md").write_text(E.render(sc))
    if os.environ.get("IC_EVAL_ALLOW_FAIL") != "1":
        failed = [(c["id"], c["observed"]) for c in sc["cases"] if not c["passed"] and not c["known_limitation"]]
        assert not failed, failed
