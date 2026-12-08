"""Financial engine reference cases (no database). Expected values are derived by hand in the comments, or are
published reference values (Excel's XIRR documentation example); none is produced by running the engine."""
from datetime import date
from decimal import Decimal as Dd

import pytest

from finance.engine import captable as CT
from finance.engine import cash as CASH
from finance.engine import exits as EX
from finance.engine import returns as R
from finance.engine import revenue_quality as RQ
from finance.engine import scenarios as SC
from finance.engine import unit_economics as UE
from finance.engine import waterfall as W
from finance.engine.core import ENGINE_VERSION, EngineInputError
from finance.engine.service import compute_model


def close(a, b, tol="0.01"):
    return abs(Dd(str(a)) - Dd(str(b))) <= Dd(tol)


# ------------------------------------------------------------------------------------------------ returns
def test_irr_single_root_and_multiple_roots_are_reported():
    assert R.irr([-100, 110]).value == pytest.approx(0.10, abs=1e-9)
    # -1000 + 300/(1+r) + 400/(1+r)^2 + 500/(1+r)^3 = 0 -> 8.8963% (also Excel IRR)
    assert R.irr([-1000, 300, 400, 500]).value == pytest.approx(0.0889633947, abs=1e-8)
    # -100 + 230/(1+r) - 132/(1+r)^2 = 0  <=>  (1+r)^2 - 2.3(1+r) + 1.32 = 0  ->  1+r in {1.1, 1.2}
    c = R.irr([-100, 230, -132])
    assert c.status == "warning" and sorted(c.value) == pytest.approx([0.1, 0.2], abs=1e-8)
    assert "ambiguous" in c.issues[0]
    with pytest.raises(EngineInputError):
        R.irr([100, 50])                              # no sign change: no IRR, refused rather than guessed


def test_xirr_matches_excel_reference_example():
    d = [date(2008, 1, 1), date(2008, 3, 1), date(2008, 10, 30), date(2009, 2, 15), date(2009, 4, 1)]
    c = R.xirr([-10000, 2750, 4250, 3250, 2750], d)
    assert c.value == pytest.approx(0.373362535, abs=1e-6) and c.method.startswith("actual/365")
    d2 = c.as_dict()
    assert d2["engine_version"] == ENGINE_VERSION and d2["formula"] and d2["inputs"][1]["name"] == "dates"


def test_moic_and_fx_require_explicit_inputs():
    assert R.moic(10, 25).value == Dd("2.5")
    with pytest.raises(EngineInputError):
        R.fx_convert(100, "83.1", "usd", "inr", date(2025, 9, 30), None)      # a rate needs a stated source
    c = R.fx_convert(100, "83.1", "usd", "inr", None, "analyst: RBI reference rate")
    assert c.value == Dd("8310.0") and c.currency == "INR" and c.status == "warning"   # undated rate flagged


# ---------------------------------------------------------------------------------------------- cap table
def _table(**kw):
    return CT.parse_cap_table({"classes": [{"name": "Common", "is_common": True}],
                               "holdings": [{"holder": "Founders", "share_class": "Common", "shares": 8_000_000}],
                               "pool_unallocated": 1_000_000} | kw)


def test_priced_round_without_pool_shuffle():
    # FD 9,000,000; pre-money 9,000,000 -> price 1.00; 3,000,000 new money -> 3,000,000 shares of 12,000,000 = 25%
    res = CT.priced_round(_table(), pre_money=9_000_000, investments={"Fund": 3_000_000},
                          new_class=CT.ShareClass("Series A", seniority=1, liq_pref_multiple=Dd(1)))
    assert res.price_per_share == 1 and res.post_money == 12_000_000
    assert res.table.ownership()["Fund"] == Dd("0.25")


def test_priced_round_with_pre_money_pool_top_up():
    # Pool target 10% post. T = top-up; pre FD = 9M + T; price = 9M / (9M + T); new shares = (9M + T) / 3;
    # post FD = 4/3 (9M + T). Need 1M + T = 0.1 x 4/3 (9M + T)  ->  T (1 - 2/15) = 0.2M  ->  T = 230,769.23
    # price = 9M / 9,230,769.23 = 0.975; the investor still owns 25% (new money / post-money = 3M / 12M)
    res = CT.priced_round(_table(), pre_money=9_000_000, investments={"Fund": 3_000_000},
                          new_class=CT.ShareClass("Series A", seniority=1, liq_pref_multiple=Dd(1)),
                          pool_target_post_pct="0.10")
    assert close(res.pool_topup, "230769.23") and close(res.price_per_share, "0.975", "0.0000001")
    own = res.table.ownership()
    assert close(own["Fund"], "0.25", "0.0000001") and close(own["Unallocated pool"], "0.10", "0.0000001")
    # founders bear the top-up: 8M / 12,307,692.3 = 65.0%
    assert close(own["Founders"], "0.65", "0.0000001")


def test_post_money_safe_holds_its_cap_percentage():
    # Post-money SAFE 1M at a 10M cap = 10% of the company capitalisation before the new money: s = 0.1 (9M + s)
    # -> s = 1,000,000. Round price = 20M / 10M = 2.00 -> amount / price = 500,000 < 1,000,000: the cap applies.
    res = CT.priced_round(_table(), pre_money=20_000_000, investments={"Fund": 5_000_000},
                          new_class=CT.ShareClass("Series A", seniority=1, liq_pref_multiple=Dd(1)),
                          convertibles=(CT.Convertible("Angel", "safe_post_money", Dd(1_000_000),
                                                       valuation_cap=Dd(10_000_000)),))
    assert close(res.conversion_shares["Angel"], "1000000", "0.001") and close(res.price_per_share, "2", "1e-9")


def test_note_accrues_simple_interest_and_converts_at_the_better_price():
    # 1,000,000 note at 10% simple from 2024-01-01 to 2025-01-01 (366 days): 1,000,000 x (1 + 0.1 x 366/365)
    note = CT.Convertible("Bridge", "note", Dd(1_000_000), valuation_cap=Dd(8_000_000), discount=Dd("0.2"),
                          interest_rate=Dd("0.1"), issue_date=date(2024, 1, 1))
    res = CT.priced_round(_table(), pre_money=9_000_000, investments={"Fund": 3_000_000},
                          new_class=CT.ShareClass("Series A", seniority=1, liq_pref_multiple=Dd(1)),
                          convertibles=(note,), close_date=date(2025, 1, 1))
    conv = next(c for c in res.calcs if c.metric == "conversion:Bridge").value
    assert close(conv["amount_converted"], "1100273.97")
    # cap price = 8M / 9M = 0.8889; the discount price 0.8 x round price is lower, so it applies:
    assert close(conv["price"], Dd("0.8") * res.price_per_share, "1e-9") and conv["price"] < Dd(8) / Dd(9)
    with pytest.raises(EngineInputError):        # interest cannot accrue without dates
        CT.priced_round(_table(), pre_money=9_000_000, investments={"Fund": 1}, new_class=CT.ShareClass("A"),
                        convertibles=(note,))


def test_pro_rata_entitlement():
    t = _table(holdings=[{"holder": "Founders", "share_class": "Common", "shares": 6_000_000},
                         {"holder": "Fund", "share_class": "Common", "shares": 3_000_000}], pool_unallocated=0)
    assert close(CT.pro_rata_entitlement(t, "Fund", 6_000_000).value, "2000000")     # 1/3 of 6M


# ---------------------------------------------------------------------------------------------- waterfall
def _pref_table(participating=False, cap=None):
    return CT.parse_cap_table({
        "classes": [{"name": "Common", "is_common": True},
                    {"name": "A", "seniority": 1, "liq_pref_multiple": 1, "participating": participating,
                     "participation_cap": cap}],
        "holdings": [{"holder": "Founders", "share_class": "Common", "shares": 9_000_000},
                     {"holder": "Fund", "share_class": "A", "shares": 3_000_000, "invested": 3_000_000}]})


@pytest.mark.parametrize("exit_value,fund,converted", [
    (8_000_000, 3_000_000, False),     # preference 3M beats 25% x 8M = 2M
    (12_000_000, 3_000_000, False),    # indifferent at 12M: 25% x 12M = 3M
    (20_000_000, 5_000_000, True),     # converts: 25% x 20M = 5M > 3M
])
def test_non_participating_preference(exit_value, fund, converted):
    w = W.waterfall(_pref_table(), exit_value).value
    assert close(w["by_holder"]["Fund"], fund) and ("A" in w["converted_classes"]) == converted
    assert close(w["by_holder"]["Founders"], exit_value - fund)


@pytest.mark.parametrize("exit_value,fund", [
    (8_000_000, 4_250_000),            # 3M + 25% x 5M
    (20_000_000, 6_000_000),           # 3M + 25% x 17M = 7.25M, capped at 2x = 6M (converting gives 5M)
    (40_000_000, 10_000_000),          # capped 6M < 25% x 40M = 10M: converts
])
def test_participating_preference_with_cap(exit_value, fund):
    w = W.waterfall(_pref_table(True, 2), exit_value).value
    assert close(w["by_holder"]["Fund"], fund)
    assert close(sum(w["by_holder"].values()), exit_value)           # every rupee is distributed


def test_waterfall_nets_debt_and_costs():
    w = W.waterfall(_pref_table(), 10_000_000, debt=1_000_000, transaction_costs=500_000).value
    assert close(w["net_proceeds"], "8500000") and close(w["by_holder"]["Fund"], "3000000")


# ------------------------------------------------------------------------------------- unit economics
def L(**kw):
    return {k: (Dd(v), {"type": "fin_fact", "id": k}) for k, v in kw.items()}


CM2_LINES = dict(packaging=10, outbound_shipping=50, rto_shipping=1, return_shipping=1, fulfilment=20,
                 payment_gateway=10, cod_charges=5, marketplace_commission=0, marketplace_fees=0, returns_writeoff=1)


def test_contribution_margins_d2c_definition():
    d = UE.DEFINITIONS["d2c_standard"]
    cms = {c.metric: c for c in UE.contribution_margins(
        L(net_revenue=1000, cogs=400, performance_marketing=100, brand_marketing=50, **CM2_LINES), d, "FY25", "INR")}
    # CM1 = 1000 - 400 = 600; CM2 = 600 - 98 = 502; CM3 = 502 - 150 = 352
    assert (cms["cm1"].value, cms["cm2"].value, cms["cm3"].value) == (600, 502, 352)
    assert cms["cm3"].status == "valid" and cms["cm1_pct"].value == Dd("0.6")
    assert cms["cm3"].formula_version == "d2c_standard@1"
    assert {i.name for i in cms["cm3"].inputs} >= {"net_revenue", "cogs", "performance_marketing"}


def test_marketing_total_and_components_are_never_both_deducted():
    d = UE.DEFINITIONS["d2c_standard"]
    cms = {c.metric: c for c in UE.contribution_margins(
        L(net_revenue=1000, cogs=400, marketing=150, performance_marketing=100, **CM2_LINES), d, "FY25", "INR")}
    assert cms["cm3"].value == 352 and "included in it" in " ".join(cms["cm3"].assumptions)


def test_missing_cost_lines_are_disclosed_not_zero_filled():
    d = UE.DEFINITIONS["d2c_standard"]
    cms = {c.metric: c for c in UE.contribution_margins(L(net_revenue=1000, cogs=400, packaging=10), d, "M", "INR")}
    assert cms["cm2"].status == "warning" and "outbound_shipping" in cms["cm2"].issues[0]
    assert cms["cm3"].status == "unavailable"
    none = UE.contribution_margins(L(cogs=1), d, "M", "INR")
    assert all(c.status == "unavailable" for c in none)


def test_margins_under_different_definitions_are_not_compared():
    lines = L(net_revenue=1000, cogs=400, payment_gateway=10, **{k: v for k, v in CM2_LINES.items()
                                                                  if k != "payment_gateway"})
    a = next(c for c in UE.contribution_margins(lines, UE.DEFINITIONS["d2c_standard"], "M", "INR") if c.metric == "cm2")
    b = next(c for c in UE.contribution_margins(lines, UE.DEFINITIONS["marketplace_take_rate"], "M", "INR")
             if c.metric == "cm2")
    assert UE.compare(a, a).status == "valid"
    with pytest.raises(EngineInputError, match="cannot be compared"):
        UE.compare(a, b)


def test_cohort_ltv_payback_and_projection():
    # 100 customers; revenue 10,000 / 5,000 / 3,000 at 50% CM -> per customer 50, 75, 90 cumulative
    out = {c.metric: c for c in UE.cohort_ltv({"label": "Jan-25", "customers": 100,
                                               "revenue_by_month": [10000, 5000, 3000]},
                                              cac=70, contribution_margin_pct="0.5", horizon_months=5,
                                              monthly_retention_decay="0.5")}
    assert out["ltv_observed"].value == 90 and out["cumulative_contribution_curve"].value == [50, 75, 90]
    assert out["cac_payback_months"].value == 2                     # 75 >= 70 in month 2
    # tail: 1,500 then 750 at 50% CM / 100 customers = 7.5 + 3.75
    assert out["ltv_projected"].value == Dd("101.25") and out["ltv_projected"].status == "warning"
    no_proj = {c.metric: c for c in UE.cohort_ltv({"customers": 100, "revenue_by_month": [10000]}, cac=500,
                                                  contribution_margin_pct="0.5")}
    assert no_proj["ltv_projected"].status == "unavailable"
    assert no_proj["cac_payback_months"].status == "unavailable"


def test_retention_matrix_weights_by_cohort_size():
    c = UE.retention_matrix([{"label": "A", "customers": 100, "active_by_month": [100, 40, 30]},
                             {"label": "B", "customers": 300, "active_by_month": [300, 60]}])
    avg = c.value["weighted_average"]
    assert avg[1]["retention"] == Dd(100) / Dd(400)                # (40 + 60) / (100 + 300)
    assert avg[2]["retention"] == Dd("0.3") and c.status == "warning"     # thin tail


# ------------------------------------------------------------------------------------------------- cash
def test_cash_bridge_flags_unexplained_difference():
    ok = CASH.cash_bridge("FY25", opening=100, cfo=-30, cfi=-10, cff=50, closing_reported=110)
    assert ok.status == "valid" and ok.value["unexplained_difference"] == 0
    bad = CASH.cash_bridge("FY25", opening=100, cfo=-30, cfi=-10, cff=50, closing_reported=200)
    assert bad.status == "warning" and bad.value["unexplained_difference"] == 90
    assert CASH.cash_bridge("FY25", opening=None, cfo=1, cfi=1, cff=1, closing_reported=1).status == "unavailable"


def test_burn_and_runway_uses_last_three_months_and_never_profit():
    burn, run = CASH.burn_and_runway(cash_balance=1200, monthly_net_cash_flows=[-500, -100, -100, -100], as_of="Sep-25")
    assert burn.value == 100 and run.value == 12
    _, gen = CASH.burn_and_runway(cash_balance=1200, monthly_net_cash_flows=[10, 20, 30], as_of="Sep-25")
    assert gen.value is None and "not burning" in gen.issues[0]


def test_working_capital_days():
    out = {c.metric: c for c in CASH.working_capital(revenue=3650, cogs=1825, receivables=100, inventory=200,
                                                     payables=50, period="FY25")}
    # DSO = 100/3650 x 365 = 10; DIO = 200/1825 x 365 = 40; DPO = 50/1825 x 365 = 10; CCC = 40
    assert (out["dso"].value, out["dio"].value, out["dpo"].value) == (10, 40, 10)
    assert out["cash_conversion_cycle"].value == 40


# -------------------------------------------------------------------------------------- revenue quality
def test_gross_to_net_and_concentration():
    lines = L(gross_sales=1000, discounts=100, returns=50, net_revenue=850)
    bridge = RQ.gross_to_net(lines, "FY25", "INR")[0]
    assert bridge.status == "valid" and bridge.value["unexplained"] == 0
    off = RQ.gross_to_net(L(gross_sales=1000, discounts=100, net_revenue=700), "FY25", "INR")[0]
    assert off.status == "warning" and off.value["unexplained"] == -200
    conc = RQ.concentration({"Amazon": 600, "Website": 300, "Retail": 100}, "channel", "FY25")[0]
    assert conc.status == "warning" and conc.value["hhi"] == Dd("0.46")       # .36 + .09 + .01


def test_growth_and_cagr():
    g = {c.metric: c for c in RQ.growth([("FY23", 100), ("FY24", 150), ("FY25", 225)])}
    assert g["net_revenue_growth"].value == {"FY24": Dd("0.5"), "FY25": Dd("0.5")}
    assert g["net_revenue_cagr"].value == pytest.approx(Dd("0.5"), abs=Dd("1e-9"))


# -------------------------------------------------------------------------------------- scenarios, exits
BASE = {"start_monthly_revenue": 100_000, "monthly_growth": "0.1", "gross_margin": "0.6", "variable_cost_pct": "0.1",
        "marketing_pct": "0.2", "fixed_costs_monthly": 50_000, "opening_cash": 200_000, "months": 24}


def test_scenario_breakeven_and_funding_requirement():
    out = {c.metric: c for c in SC.run_scenarios({"base": BASE}, buffer_months=6)}
    # contribution = 30% of revenue; break-even when 100,000 x 1.1^(m-1) x 0.3 >= 50,000 -> 1.1^(m-1) >= 1.667
    # -> m - 1 >= 5.36 -> month 7
    assert out["breakeven_month:base"].value == 7
    rows = out["projection:base"].value
    trough = min(r["cash"] for r in rows)
    # funding (v2) = max(0, 6 months of fixed costs - minimum cash): cash stays positive but dips below the buffer
    assert trough > 0 and out["funding_requirement:base"].value == 50_000 * 6 - trough
    assert out["funding_requirement:base"].formula_version == "2" and out["funding_requirement:base"].status == "valid"
    rich = {c.metric: c for c in SC.run_scenarios({"base": BASE | {"opening_cash": 2_000_000}}, buffer_months=6)}
    assert rich["funding_requirement:base"].value == 0                           # minimum cash stays above the buffer
    # a scenario that never breaks even has no funding requirement, only a labelled lower bound
    bear = BASE | {"monthly_growth": "0", "months": 24}                         # EBITDA -20,000 every month
    out = {c.metric: c for c in SC.run_scenarios({"base": BASE, "bear": bear}, buffer_months=6)}
    assert out["breakeven_month:bear"].value is None
    fr = out["funding_requirement:bear"]
    assert fr.value is None and fr.status == "unavailable" and "no EBITDA break-even within 24 months" in fr.issues[0]
    lb = out["funding_shortfall_within_horizon:bear"]
    assert lb.status == "warning" and "LOWER BOUND" in lb.issues[0]
    assert lb.value == 50_000 * 6 - (200_000 - 24 * 20_000)                    # buffer - (cash after 24 months)
    with pytest.raises(EngineInputError):
        SC.run_scenarios({"bull": BASE})                          # a base case is required
    with pytest.raises(EngineInputError):
        SC.run_scenarios({"base": BASE | {"magic_uplift": 1}})     # unknown assumptions are refused


def test_sensitivity_grid():
    s = SC.sensitivity(BASE, row_var="monthly_growth", row_values=["0.05", "0.1"], col_var="gross_margin",
                       col_values=["0.5", "0.6"], output="breakeven_month")
    grid = s.value["grid"]
    assert len(grid) == 2 and len(grid[0]) == 2 and grid[1][1] == 7
    assert grid[0][0] is None or grid[0][0] > grid[1][1]           # slower growth, lower margin: later or never


def test_exit_returns_with_dilution_and_probabilities():
    path = EX.ownership_after_dilution("0.2", [{"name": "B", "dilution": "0.2"}, {"name": "C", "dilution": "0.2"}])
    assert path.value[-1]["ownership"] == Dd("0.128")                 # 0.2 x 0.8 x 0.8
    calcs = EX.scenario_returns(
        investments=[{"date": date(2020, 1, 1), "amount": 10_000_000}],
        exit_scenarios=[{"name": "base", "exit_value": 100_000_000, "exit_date": date(2025, 1, 1), "probability": "0.5"},
                        {"name": "loss", "exit_value": 0, "exit_date": date(2025, 1, 1), "probability": "0.5"}],
        ownership_at_exit="0.128")
    rows = {r["scenario"]: r for r in calcs[0].value}
    assert rows["base"]["proceeds"] == 12_800_000 and rows["base"]["moic"] == Dd("1.28")
    assert rows["loss"]["irr"] == -1
    assert calcs[1].metric == "expected_moic" and calcs[1].value == Dd("0.64")
    assert "gross" in calcs[0].assumptions[0]


# ------------------------------------------------------------------------------------- service model kinds
def test_model_kinds_compute_and_reject_malformed_inputs():
    cap = {"cap_table": {"classes": [{"name": "Common", "is_common": True}],
                         "holdings": [{"holder": "Founders", "share_class": "Common", "shares": 8_000_000}],
                         "pool_unallocated": 1_000_000},
           "round": {"pre_money": 9_000_000, "investments": {"Fund": 3_000_000},
                     "new_class": {"name": "Series A", "seniority": 1, "liq_pref_multiple": 1},
                     "pool_target_post_pct": "0.10"},
           "pro_rata_holders": ["Founders"], "waterfall_exit_values": [6_000_000, 60_000_000]}
    out = compute_model("cap_table_round", cap)
    metrics = [c.metric for _, c in out]
    assert "price_per_share" in metrics and metrics.count("exit_waterfall") == 2
    ex = compute_model("exit_returns", {"investments": [{"date": "2025-01-01", "amount": 3_000_000}],
                                        "exit_scenarios": [{"name": "base", "exit_value": 60_000_000,
                                                            "exit_date": "2030-01-01"}],
                                        "cap_table_model": "default", "fund_holder": "Fund"},
                       resolve_model=lambda k, n: cap if (k, n) == ("cap_table_round", "default") else None)
    row = ex[0][1].value[0]
    # the unallocated pool takes nothing at exit: the fund's 3M / 0.975 = 3,076,923.08 shares of 11,076,923.08
    # issued = 5/18 of 60M (above the 3M preference, so it converts)
    assert close(row["proceeds"], "16666666.67") and row["basis"] == "waterfall"
    for kind, bad in (("cap_table_round", {"cap_table": {"holdings": [{"holder": "X"}]}}),
                      ("scenarios", {"scenarios": {"base": {"start_monthly_revenue": "abc"}}}),
                      ("cohorts", {"cohorts": [{"customers": 10, "revenue_by_month": [1]}]}),
                      ("exit_returns", {"investments": [], "exit_scenarios": []}),
                      ("analysis_config", {"cm_definition": "made_up"}),
                      ("nonsense", {})):
        with pytest.raises(EngineInputError):
            compute_model(kind, bad)
