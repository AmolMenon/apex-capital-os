"""Rule-based consumer analysis (v1): each rule, including the failure modes it is
documented NOT to handle (sarcasm), so nobody mistakes it for a model."""
import pytest

from consumer_intel.analysis import analyse_text
from consumer_intel.pipeline import normalize
from db.models import CITerm

pytestmark = pytest.mark.unit
T = [CITerm(kind=k, value=v, normalized=normalize(v), active=True) for k, v in [
    ("brand", "Brightleaf"), ("product", "Brightleaf Barista"), ("competitor", "Avenly"),
    ("campaign", "Morning Ritual"), ("hashtag", "#BrightleafMornings")]]


@pytest.mark.parametrize("text,sentiment", [
    ("Brightleaf is amazing, love it", "positive"),
    ("Brightleaf is terrible, worst purchase", "negative"),
    ("Brightleaf is not good", "negative"),
    ("Brightleaf is not bad", "positive"),
    ("Brightleaf tastes great but the packaging leaks", "mixed"),
    ("Brightleaf bahut accha hai", "positive"),
    ("Brightleaf bakwas hai, paisa barbaad", "negative"),
    ("Saw Brightleaf at the store", "neutral"),
])
def test_sentiment(text, sentiment):
    assert analyse_text(text, T)["sentiment"] == sentiment


def test_sarcasm_is_a_known_limitation():
    # "Great, another leaking carton" is sarcastic and negative; v1 sees both cues and calls it mixed.
    assert analyse_text("Great, another leaking Brightleaf carton", T)["sentiment"] == "mixed"


def test_aspects_and_products():
    a = analyse_text("Brightleaf Barista carton leaked and gave me a rash", T)
    assert {"packaging", "health"} <= set(a["aspects"]) and a["products"] == ["Brightleaf Barista"]


@pytest.mark.parametrize("text,favours", [
    ("Brightleaf is better than Avenly", "company"),
    ("Avenly is better than Brightleaf", "competitor"),
    ("Switched to Avenly, Brightleaf leaked", "competitor"),
    ("Brightleaf vs Avenly?", "unclear"),
])
def test_competitor_comparison_direction(text, favours):
    assert analyse_text(text, T)["signals"]["competitor_comparison"]["favours"] == favours


def test_intent_repurchase_switching_campaign():
    assert "purchase_intent" in analyse_text("Want to try Brightleaf", T)["signals"]
    assert "repurchase" in analyse_text("Ordered again, Brightleaf is my go-to", T)["signals"]
    sw = analyse_text("Never again Brightleaf, switching to Avenly", T)["signals"]["switching"]
    assert sw["competitors"] == ["Avenly"]
    assert analyse_text("Love the Morning Ritual ad #BrightleafMornings", T)["signals"]["campaign"] == \
        ["#BrightleafMornings", "Morning Ritual"]


def test_cues_are_recorded_for_explainability():
    a = analyse_text("Brightleaf is not good and too expensive", T)
    assert "not good" in a["cues"] and "expensive" in a["cues"]
