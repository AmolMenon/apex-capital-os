"""Phase 4B financial validation: the platform's deterministic engine
(diligence/financials.py) against an independent reference implementation
(tests/evaluation/reference.py, exact fractions, separate code), plus
hand-verified values and adversarial inputs (missing, contradictory, negative,
zero and badly formatted). Unit tier: no database."""
import random
from decimal import Decimal as D
from fractions import Fraction as Q

import pytest

from diligence import financials as FX
from diligence import numbers as N
from tests.evaluation.reference import close, expected_metrics

pytestmark = pytest.mark.unit

UNIT = {"gross_margin": "ratio", "contribution_margin": "ratio", "cac": "currency", "aov": "currency",
        "orders_per_customer": "count", "repeat_rate": "ratio", "period_gp_per_customer": "currency",
        "period_gp_per_customer_to_cac": "multiple", "revenue_growth": "percent_change", "runway_months": "months",
        "monthly_net_burn": "currency"}
COUNTS = {"new_customers", "orders", "active_customers", "repeat_customers"}


def figs_from(ledger):
    out = []
    for p, L in ledger.items():
        if p in ("cash", "burn"):
            metric = "cash_balance" if p == "cash" else "monthly_net_burn"
            out += [FX.Fig(f"{metric}{m}", metric, m, D(str(v)), "currency", "data_room", "d") for m, v in L.items()]
            continue
        out += [FX.Fig(f"{p}{k}", k, p, D(str(v)), "count" if k in COUNTS else "currency", "data_room", "d")
                for k, v in L.items()]
    return out


def platform(ledger):
    return {f"{r.name}@{r.period if r.name not in ('runway_months', 'monthly_net_burn') else 'LATEST'}": r
            for r in FX.compute_metrics(figs_from(ledger))}


def compare(ledger):
    got, exp = platform(ledger), expected_metrics(ledger)
    bad = []
    for key, e in exp.items():
        name = key.split("@")[0]
        r = got.get(key)
        a = str(r.value) if r is not None and r.status == "computed" else None
        if not close(a, e, UNIT[name]):
            bad.append((key, a, None if e is None else float(e)))
    return bad, len(exp)


def random_ledger(rng):
    ledger = {}
    for p in ("FY2024", "FY2025"):
        rev = rng.choice([0, rng.randint(1, 10**7)]) if rng.random() < 0.05 else rng.randint(10**4, 10**8)
        L = {"revenue": rev, "cogs": rng.randint(0, int(rev * 1.3) + 1), "marketing_spend": rng.randint(0, rev + 1),
             "fulfillment_cost": rng.randint(0, rev // 3 + 1),
             "new_customers": 0 if rng.random() < 0.1 else rng.randint(1, 10**5),
             "orders": rng.randint(1, 10**6), "active_customers": rng.randint(1, 10**5)}
        L["repeat_customers"] = rng.randint(0, L["active_customers"])
        for k in list(L):
            if rng.random() < 0.1:
                del L[k]          # missing inputs
        ledger[p] = L
    if rng.random() < 0.5:
        ledger["cash"] = {"2025-06": rng.randint(10**5, 10**7), "2025-12": rng.randint(0, 10**7)}
    if rng.random() < 0.3:
        ledger["burn"] = {"2025-12": rng.choice([-50000, 0, rng.randint(1, 10**6)])}
    return ledger


def test_engine_matches_independent_reference_on_500_seeded_ledgers():
    rng = random.Random(20261205)
    failures, total = [], 0
    for _ in range(500):
        bad, n = compare(random_ledger(rng))
        failures += bad
        total += n
    assert total > 5000 and failures == []


# Hand-verified (pen-and-paper) values for the Brightleaf synthetic company.
BRIGHTLEAF = {"FY2024": {"revenue": 1500000, "cogs": 870000, "marketing_spend": 520000, "fulfillment_cost": 210000,
                         "new_customers": 21000, "orders": 61000, "active_customers": 30000, "repeat_customers": 8400},
              "FY2025": {"revenue": 3600000, "cogs": 1980000, "marketing_spend": 1260000, "fulfillment_cost": 468000,
                         "new_customers": 42000, "orders": 120000, "active_customers": 58000,
                         "repeat_customers": 17980}}


@pytest.mark.parametrize("key, value", [
    ("revenue_growth@FY2025", "1.4000"),          # 3.6M / 1.5M - 1
    ("gross_margin@FY2025", "0.4500"),            # 1.62M / 3.6M
    ("contribution_margin@FY2025", "-0.0300"),    # (3.6 - 1.98 - 0.468 - 1.26) / 3.6 = -0.108 / 3.6
    ("cac@FY2025", "30.00"),                      # 1.26M / 42,000
    ("aov@FY2025", "30.00"),                      # 3.6M / 120,000
    ("repeat_rate@FY2025", "0.3100"),             # 17,980 / 58,000
    ("period_gp_per_customer_to_cac@FY2025", "0.93"),                # 30 x (120,000/58,000) x 0.45 / 30 = 0.931
    ("gross_margin@FY2024", "0.4200"),            # 630k / 1.5M
    ("contribution_margin@FY2024", "-0.0667"),    # (1.5 - 0.87 - 0.21 - 0.52) / 1.5 = -0.1 / 1.5
])
def test_hand_verified_values(key, value):
    assert str(platform(BRIGHTLEAF)[key].value) == value


def test_zero_and_negative_inputs():
    m = platform({"FY2024": {"revenue": 100000}, "FY2025": {"revenue": 80000, "cogs": 96000, "orders": 0,
                                                            "new_customers": 0, "marketing_spend": 5000}})
    assert m["revenue_growth@FY2025"].value == D("-0.2000")             # decline
    assert m["gross_margin@FY2025"].value == D("-0.2000")               # selling below cost
    assert m["cac@FY2025"].status == "unavailable" and m["cac@FY2025"].note == "division by zero"
    assert m["aov@FY2025"].status == "unavailable"
    zero_rev = platform({"FY2025": {"revenue": 0, "cogs": 10}})
    assert zero_rev["gross_margin@FY2025"].status == "unavailable"


def test_burn_and_runway():
    m = platform({"cash": {"2025-06": 2400000, "2025-12": 1500000}})
    assert m["monthly_net_burn@LATEST"].value == D("150000.00")         # (2.4M - 1.5M) / 6
    assert m["runway_months@LATEST"].value == D("10.0")                 # 1.5M / 150k
    reported = platform({"cash": {"2025-12": 1500000}, "burn": {"2025-12": 250000}})
    assert reported["runway_months@LATEST"].value == D("6.0")           # reported burn wins
    profitable = platform({"cash": {"2025-12": 1500000}, "burn": {"2025-12": -20000}})
    assert profitable["runway_months@LATEST"].status == "unavailable"
    assert profitable["runway_months@LATEST"].note == "not burning cash"
    assert platform({"cash": {"2025-12": 1}})["runway_months@LATEST"].missing == ["monthly_net_burn (missing)"]
    # Net income is not cash burn: it is never used to derive runway.
    assert "runway_months@LATEST" not in platform({"FY2025": {"revenue": 1, "net_income": -900000}})


def test_contradictory_inputs_block_metrics_instead_of_guessing():
    figs = figs_from(BRIGHTLEAF) + [FX.Fig("dup", "revenue", "FY2025", D("3900000"), "currency", "data_room", "d2")]
    r = {x.name + "@" + x.period: x for x in FX.compute_metrics(figs)}
    assert r["gross_margin@FY2025"].status == "unavailable"
    assert "revenue (conflicting)" in r["gross_margin@FY2025"].missing
    assert [c[:2] for c in FX.figure_conflicts(figs)] == [("revenue", "FY2025")]
    within_rounding = figs_from(BRIGHTLEAF) + [FX.Fig("r", "revenue", "FY2025", D("3612000"), "currency",
                                                      "data_room", "d2")]
    assert FX.figure_conflicts(within_rounding) == []        # 0.3% apart: presentation rounding, not a conflict


@pytest.mark.parametrize("quote, value, ok", [
    ("Net income (USD) | -640000 | -910000", -910000, True),
    ("Net income (450,000)", -450000, True),
    ("Net income (450,000)", 450000, False),        # sign error caught
    ("Net loss of 910,000 in FY2025", -910000, True),
    ("Revenue of 910,000 in FY2025", -910000, False),
    ("$1.2M", 1200000, True), ("1.2 million", 1200000, True), ("USD 3.6m", 3600000, True),
    ("€2.4m", 2400000, True), ("2.4MM", 2400000, True), ("1.2bn", 1.2e9, True), ("$950k", 950000, True),
    ("12.5%", 12.5, True), ("62,000 active customers", 62000, True),
    ("FY2025 revenue of $4.2M", 900000, False),
])
def test_formatted_inputs(quote, value, ok):
    assert N.value_in_quote(value, quote) is ok


@pytest.mark.parametrize("quote, value, misread", [("1 200 000", 1200000, 1200), ("1.200.000", 1200000, 1.2),
                                                   ("3,6 Mio", 3600000, 3.6), ("₹1.2 Cr", 12000000, 1200000),
                                                   ("1,20,000", 120000, 120)])
def test_space_european_and_indian_formats(quote, value, misread):
    """Phase 4B limitation #12, fixed in the pilot sprint: these formats now parse to the
    right value, and are never misread as a different one."""
    assert N.value_in_quote(value, quote)
    assert not N.value_in_quote(misread, quote)


@pytest.mark.parametrize("value, quote, fraction", [(0.8, "repeat rate 0.8%", "0.008"), (31, "31% repeat", "0.31"),
                                                    (0.31, "share 0.31", "0.31"), (45, "45 percent", "0.45")])
def test_percent_scale_is_resolved_from_the_quote(value, quote, fraction):
    assert N.percent_fraction(value, quote) == D(fraction)


def test_reference_itself_on_known_fractions():
    e = expected_metrics(BRIGHTLEAF)
    assert e["gross_margin@FY2025"] == Q(9, 20) and e["revenue_growth@FY2025"] == Q(7, 5)
    assert e["contribution_margin@FY2025"] == Q(-3, 100) and e["repeat_rate@FY2025"] == Q(31, 100)
