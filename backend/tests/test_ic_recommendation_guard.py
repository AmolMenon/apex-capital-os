"""The IC section validator removes prose that states a recommendation other than the rule-based one. The detector
must catch the usual phrasings and must not fire on negations or on 'investment' used as a noun."""
import pytest

from reports.ic.compose import _stated_recommendation, stated_recommendations


@pytest.mark.parametrize("text, expected", [
    ("Recommendation: invest.", ["invest"]),
    ("We recommend INVEST: the opportunity is compelling.", ["invest"]),
    ("Our recommendation is to invest.", ["invest"]),
    ("We recommend investing in Brightleaf.", ["invest"]),
    ("We recommend that the committee invest.", ["invest"]),
    ("The committee should invest now.", ["invest"]),
    ("We recommend proceeding with the investment.", ["invest"]),
    ("The recommendation would be to pass.", ["pass"]),
    ("We recommend passing on this opportunity.", ["pass"]),
    ("Investors should pass.", ["pass"]),
    ("We recommend an investment subject to conditions.", ["invest_with_conditions"]),
    ("We recommend further diligence.", ["further_diligence"]),
    ("We recommend further diligence before any decision to invest.", ["further_diligence"]),
    ("We would not recommend investing yet; we recommend further diligence.", ["further_diligence"]),
    ("We do not recommend investing.", []),
    ("We recommend against investing at this stage.", []),
    ("We recommend strengthening the investment case.", []),
    ("The investment committee should review the data room.", []),
    ("Margins passed 40% in FY2025.", []),
])
def test_stated_recommendations(text, expected):
    assert stated_recommendations(text) == expected
    assert _stated_recommendation(text) == (expected[0] if expected else None)
