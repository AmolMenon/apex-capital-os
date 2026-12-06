"""Phase 4B review: direct tests for every recommendation cap, every playbook
metric rule (including limited_runway, which no dataset case triggers) and the
full interim permission matrix. Unit tier: no database."""
import pytest

from diligence import policy
from diligence.engine import _Builder, cap_recommendation
from diligence.playbook import load_playbook
from diligence.schemas import Gap, Metric, Objection, QuoteRef, Risk, StageOutput, Statement
from diligence.state import RunState

pytestmark = pytest.mark.unit


def _state(**kw):
    return RunState([StageOutput(stage="risks", title="t", **kw)])


def _risk(sev, origin, evidence=False):
    st = Statement(text="x", basis="evidence" if evidence else "inference",
                   evidence=[QuoteRef(segment_id=1, quote="synthetic quote")] if evidence else [])
    return Risk(id="R", title="t", category="financial", severity=sev, likelihood="high", description=st,
                origin=origin)


@pytest.mark.parametrize("state_kw, expected", [
    ({"risks": [_risk("high", "deterministic")]}, "invest_with_conditions"),          # rule-based high risk
    ({"risks": [_risk("high", "analysis", evidence=True)]}, "invest_with_conditions"),  # evidence-backed
    ({"risks": [_risk("high", "analysis", evidence=False)]}, "invest"),               # unsupported: no cap
    ({"risks": [_risk("critical", "analysis")]}, "further_diligence"),
    ({"risks": [_risk("medium", "deterministic")]}, "invest"),
    ({"gaps": [Gap(id="G", item="revenue", why_it_matters="", request="", critical=True, origin="playbook",
                   blocking=True)]}, "further_diligence"),                            # blocking gap
    ({"gaps": [Gap(id="G", item="cash", why_it_matters="", request="", critical=True, origin="playbook")]},
     "invest_with_conditions"),
    ({"gaps": [Gap(id="G", item="x", why_it_matters="", request="", critical=False, origin="analysis")]}, "invest"),
])
def test_every_cap_rule(state_kw, expected):
    assert cap_recommendation("invest", _state(**state_kw), [])[0] == expected


def test_caps_combine_to_the_strictest_and_never_raise():
    st = _state(risks=[_risk("high", "deterministic")],
                gaps=[Gap(id="G", item="r", why_it_matters="", request="", critical=True, origin="playbook",
                          blocking=True)])
    rec, why = cap_recommendation("invest", st, [])
    assert rec == "further_diligence" and len(why) == 2
    assert cap_recommendation("pass", st, []) == ("pass", [])
    assert cap_recommendation("further_diligence", st, []) == ("further_diligence", [])


def _rule_risks(metrics):
    pb = load_playbook("consumer")
    state = RunState([StageOutput(stage="financial", title="t", metrics=metrics)])
    return {r.rule: r.severity for r in _Builder(pb.stage("risks"), pb, state, None)._rule_risks()}


def _m(name, value, period="FY2025"):
    return Metric(id=f"M-{name}-{period}", name=name, period=period, status="computed", value=value,
                  unit="ratio", formula="f")


@pytest.mark.parametrize("metric, value, period, rules", [
    ("runway_months", "9.0", "2025-12", {"limited_runway": "high"}),          # 6-12 months
    ("runway_months", "3.0", "2025-12", {"short_runway": "critical"}),        # most severe only
    ("runway_months", "18.0", "2025-12", {}),
    ("gross_margin", "-0.0100", "FY2025", {"negative_gross_margin": "critical"}),
    ("gross_margin", "0.0000", "FY2025", {}),                                 # boundary: not below 0
    ("revenue_growth", "-0.0500", "FY2025", {"revenue_decline": "critical"}),
    ("period_gp_per_customer_to_cac", "0.99", "FY2025", {"period_gp_below_cac": "high"}),
    ("period_gp_per_customer_to_cac", "1.00", "FY2025", {}),
    ("contribution_margin", "-0.0001", "FY2025", {"negative_contribution": "high"}),
])
def test_every_metric_rule(metric, value, period, rules):
    assert _rule_risks([_m(metric, value, period)]) == rules


def test_rules_use_the_latest_period():
    assert _rule_risks([_m("gross_margin", "-0.2", "FY2024"), _m("gross_margin", "0.4", "FY2025")]) == {}


ROLES = ["Admin", "Partner", "Principal", "Associate", "Analyst", "Viewer", "Founder", None, "Unknown"]


@pytest.mark.parametrize("role", ROLES)
def test_permission_matrix_is_exhaustive(role):
    u = type("U", (), {"role": role})()
    writer = role in ("Admin", "Partner", "Principal", "Associate", "Analyst")
    assert policy.allowed(u, "read") is (writer or role == "Viewer")
    for action in ("start", "resume", "cancel"):
        assert policy.allowed(u, action) is writer
