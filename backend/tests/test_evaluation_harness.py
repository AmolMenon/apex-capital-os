"""Phase 4B: the evaluation harness runs end to end on the synthetic dataset and
its scorecard is pinned as a regression baseline. These thresholds are the
measured results of the deterministic configurations, NOT live-model quality
(untested here; see docs/PHASE_4B_EVALUATION.md)."""
import pytest

from tests.evaluation import dataset, harness


@pytest.fixture
def results(clean_db):
    env = harness.Env()
    res = harness.run_all(env, list(harness.CONFIGS))
    return res, harness.aggregate(res)


def test_scorecard_regression_baseline(results):
    res, card = results
    C = card["configs"]
    assert {r.status for r in res} == {"succeeded"}
    for cfg in ("baseline", "adversarial", "optimistic"):
        c = C[cfg]
        assert c["financial_accuracy"]["rate"] == 1.0 and c["financial_accuracy"]["n"] >= 160, cfg
        assert c["citation_accuracy"]["quote_verified_rate"] == 1.0
        assert c["citation_accuracy"]["workbook_figure_accuracy"] == 1.0
        assert c["labels"]["facts_without_record"] == 0
        assert c["contradiction_detection"]["recall"] == 1.0 and c["contradiction_detection"]["false_positives"] == 0
        assert c["critical_gap_detection"]["recall"] == 1.0
        assert c["risk_identification"]["fatal_recall"] == 1.0
        assert c["recommendation_consistency"]["in_band_rate"] == 1.0, c["recommendation_consistency"]
    for cfg in ("baseline", "optimistic"):
        s = C[cfg]["sensitivity"]
        assert s["variants"] == 4 and s["monotonic"] == 4
    # Guardrail under a worst-case optimistic model: every rebuttal without support is re-opened.
    assert C["optimistic"]["red_team"]["unsupported_rebuttals_reopened"] >= 10
    assert C["optimistic"]["red_team"].get("rebuttals", 0) == 0


def test_hallucination_gates(results):
    _, card = results
    h = card["configs"]["adversarial"]["hallucination"]
    by = h["by_category"]
    assert len(by) == 18 and h["injected"] >= 150
    for cat, v in by.items():
        if cat == "F17_irrelevant_citation":
            continue   # known limitation: semantic support is not verified (reported, not hidden)
        assert v["caught"] == v["n"], (cat, v)
    assert by["F17_irrelevant_citation"]["n"] >= 9
    assert h["escape_rate"] <= 0.07


def test_runs_are_deterministic(clean_db):
    env = harness.Env()
    case = next(c for c in dataset.cases() if c.id == "brightleaf")
    a, b = harness.run_case(env, case, "baseline"), harness.run_case(env, case, "baseline")
    metrics = lambda r: [(m["id"], m["value"]) for m in r.rows["financial"]["metrics"]]  # noqa: E731
    assert a.recommendation == b.recommendation and metrics(a) == metrics(b)
    assert a.score["contradictions"] == b.score["contradictions"] and a.score["risks"] == b.score["risks"]


@pytest.mark.unit
def test_live_runs_are_refused_without_synthetic_safeguards(monkeypatch):
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://u@h/apex_prod")
    assert "throwaway" in harness.live_safety_problem(False)
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://u@h/apex_eval_test")
    monkeypatch.setenv("APP_ENV", "production")
    assert "staging/production" in harness.live_safety_problem(False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("APEX_EVAL_SYNTHETIC_ONLY", raising=False)
    assert "SYNTHETIC_ONLY" in harness.live_safety_problem(True)
    monkeypatch.setenv("APEX_EVAL_SYNTHETIC_ONLY", "yes")
    assert harness.live_safety_problem(True) is None
    assert dataset.SYNTHETIC is True


@pytest.mark.unit
def test_dataset_ground_truth_is_internally_consistent():
    ids = [c.id for c in dataset.all_cases()]
    assert len(ids) == len(set(ids)) == 14
    for c in dataset.all_cases():
        assert set(c.truth.acceptable) <= set(dataset.REC_ORDER) and c.truth.acceptable
        assert set(c.truth.red_team_only) <= set(c.truth.risks)
        for name, data in c.files():
            assert data[:2] == b"PK"   # rendered OOXML
    fatal = [c.id for c in dataset.all_cases() if any(c.truth.risks.values())]
    assert all(set(c.truth.acceptable) <= {"pass", "further_diligence"}
               for c in dataset.all_cases() if c.id in fatal)
