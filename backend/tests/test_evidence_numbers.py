"""evidence.numbers: does a sentence state a number (used to keep corrected text and value consistent)."""
import pytest

from evidence.numbers import mentions


@pytest.mark.parametrize("text_,value", [
    ("Management says 42% of customers reorder within 90 days", "0.42"),
    ("repeat rate of 42 per cent", "0.42"),
    ("Net revenue was 8,700,000 in September", "8700000"),
    ("Net revenue was 87,00,000 in September", "8700000"),
    ("Net revenue was 8700000", "8700000"),
    ("Claimed TAM of INR 30,000 crore", "300000000000"),
    ("Claimed TAM of INR 300 bn", "300000000000"),
    ("Round of 6 crore", "60000000"),
    ("CAC of 277.78", "277.78"),
])
def test_recognised_forms(text_, value):
    assert mentions(text_, value)


@pytest.mark.parametrize("text_,value", [
    ("Management says 142% growth", "0.42"),            # part of a longer number
    ("Net revenue was 8,700,0001", "8700000"),
    ("CAC of 277.785", "277.78"),
    ("Customers reorder often", "0.42"),                 # qualitative text states no number
    ("Claimed TAM of INR 30,000 crore", "30"),
    ("", "1"),
    (None, "1"),
])
def test_not_stated(text_, value):
    assert not mentions(text_, value)
