"""Phase 2 Step 2.1: ingestion and normalisation, pure layer (no database).

Expected values are written here from the fictional pack parameters (tests/support/finance_packs.py,
which follow the Phase 2 test oracle's anchors), never computed by the engine under test.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date, datetime
from decimal import Decimal

import pytest

from finance import hints as H
from finance import ingest
from finance import normalise as NZ
from finance import numbers as N
from finance import periods as PER
from finance import taxonomy as T
from finance.policy import NormalisationPolicy
from tests.support import finance_packs as FP

pytestmark = pytest.mark.unit
BACKEND = pathlib.Path(__file__).resolve().parents[1]
MARCH = PER.Calendar(3)


def run(name, policy=None, status="placeholder", analyst=None):
    builder, prov = FP.PACKS[name]
    fmt = "csv" if name.endswith(".csv") else "xlsx"
    kwargs = {"policy": policy} if policy else {}
    return ingest.run(builder(), fmt, NZ.DocContext(name, name, prov), policy_status=status, analyst=analyst, **kwargs)


def fact(result, cell):
    found = [f for f in result.facts if f.cell_ref == cell]
    assert len(found) == 1, (cell, [f.cell_ref for f in result.facts][:20])
    return found[0]


def codes(result):
    return [i.code for i in result.issues]


# --------------------------------------------------------------------------- numbers
@pytest.mark.parametrize("text,value,places,style", [
    ("1,23,45,678", "12345678", 0, None),            # Indian grouping
    ("12,345,678.50", "12345678.50", 2, None),       # western grouping
    ("(2,000,000)", "-2000000", 0, "parentheses"),
    ("-5.60", "-5.60", 2, "leading_minus"),
    ("5.60-", "-5.60", 2, "trailing_minus"),
    ("₹ 42.6", "42.6", 1, None),
    ("12.5%", "0.125", 3, None),
    ("Nil", "0", 0, None),
])
def test_parse_text_is_exact(text, value, places, style):
    p = N.parse_text(text)
    assert p.value == Decimal(value) and p.places == places and p.negative_style == style


def test_parse_text_inline_currency_and_scale():
    p = N.parse_text("₹42.6 Cr")
    assert (p.value, p.currency, p.inline_scale, p.places) == (Decimal("42.6"), "INR", 10 ** 7, 1)


@pytest.mark.parametrize("text,reason", [("-", "DASH"), ("—", "DASH"), ("12,34", "TEXT"), ("1,2,3", "TEXT"),
                                          ("(-5)", "TEXT"), ("abc", "TEXT"), ("1.234,56", "TEXT")])
def test_parse_text_refuses_ambiguous_or_non_numbers(text, reason):
    with pytest.raises(N.NotANumber) as e:
        N.parse_text(text)
    assert e.value.args[0] == reason


@pytest.mark.parametrize("text", ["", "n/a", "NA", "--"])
def test_blank_markers_are_not_values(text):
    assert N.parse_text(text) is None


def test_float_cells_are_converted_through_repr_not_arithmetic():
    p = N.parse_cell(0.1 + 0.2)                       # the stored binary value, stated exactly
    assert p.value == Decimal("0.30000000000000004") and p.source_type == "float_cell"
    assert N.parse_cell(42.6, "#,##0.00").places == 2
    assert N.parse_cell(0.125, "0.0%").percent is True and N.parse_cell(0.125, "0.0%").places == 3
    assert N.format_scales_display("#,##0,,") and not N.format_scales_display("#,##0") \
        and not N.format_scales_display("#,##0.00;(#,##0.00)")


# --------------------------------------------------------------------------- periods
@pytest.mark.parametrize("label,typ,start,end,fy", [
    ("FY2025", "FY", date(2024, 4, 1), date(2025, 3, 31), 2025),
    ("FY25", "FY", date(2024, 4, 1), date(2025, 3, 31), 2025),
    ("FY 2024-25", "FY", date(2024, 4, 1), date(2025, 3, 31), 2025),
    ("2024-25", "FY", date(2024, 4, 1), date(2025, 3, 31), 2025),
    ("Q1 FY26", "FQ", date(2025, 4, 1), date(2025, 6, 30), 2026),
    ("Q4FY2025", "FQ", date(2025, 1, 1), date(2025, 3, 31), 2025),
    ("H2 FY26", "FH", date(2025, 10, 1), date(2026, 3, 31), 2026),
    ("9M FY26", "YTD", date(2025, 4, 1), date(2025, 12, 31), 2026),
    ("YTD Sep-25", "YTD", date(2025, 4, 1), date(2025, 9, 30), 2026),
    ("LTM Sep 2025", "LTM", date(2024, 10, 1), date(2025, 9, 30), None),
    ("Sep-25", "FM", date(2025, 9, 1), date(2025, 9, 30), 2026),
    ("Feb'24", "FM", date(2024, 2, 1), date(2024, 2, 29), 2024),
    ("As at 31 Mar 2025", "POINT", date(2025, 3, 31), date(2025, 3, 31), None),
    ("31.03.2024", "POINT", date(2024, 3, 31), date(2024, 3, 31), None),
    ("Q1 CY25", "FQ", date(2025, 1, 1), date(2025, 3, 31), None),
])
def test_period_labels_with_march_year_end(label, typ, start, end, fy):
    p = PER.parse(label, MARCH).period
    assert (p.type, p.start, p.end, p.fiscal_year) == (typ, start, end, fy)


@pytest.mark.parametrize("label,issue", [("2025", "AMBIGUOUS_PERIOD"), ("Q1 2025", "AMBIGUOUS_PERIOD"),
                                          ("2024-26", "AMBIGUOUS_PERIOD"), ("YTD", "AMBIGUOUS_PERIOD"),
                                          ("31-Feb-25", "INVALID_DATE"),
                                          ("Q2 FY26 (Apr–Sep)", "PERIOD_LABEL_MISMATCH"),
                                          ("FY27 (Budget)", "FORWARD_LOOKING_PERIOD")])
def test_ambiguous_or_inconsistent_period_labels_raise_issues(label, issue):
    assert PER.parse(label, MARCH).issue == issue


def test_december_year_end_changes_fy_and_bare_years():
    dec = PER.Calendar(12)
    assert PER.parse("FY2025", dec).period.start == date(2025, 1, 1)
    assert PER.parse("2025", dec).period.type == "FY"
    assert PER.parse("Q1 2025", dec).period.end == date(2025, 3, 31)
    assert PER.parse("FY 2024-25", dec).issue == "FY_RANGE_WITH_DECEMBER_YEAR_END"
    assert PER.parse("2025", PER.Calendar(3, "fiscal_end_year")).period.end == date(2025, 3, 31)


def test_restated_and_audit_flags_are_read_from_column_labels():
    r = PER.parse("FY 2023-24 (Restated)", MARCH)
    assert r.flags == {"restated": True} and r.period.fiscal_year == 2024


# --------------------------------------------------------------------------- hints and taxonomy
def test_scale_currency_tax_scope_hints():
    assert H.scales("(₹ in Crore)") == {10 ** 7} and H.scales("Rs. in Lakhs") == {10 ** 5}
    assert H.scales("₹ '000") == {10 ** 3} and H.scales("USD mn") == {10 ** 6} and H.scales("Credit note") == set()
    assert H.currencies("Amounts in ₹") == {"INR"} and H.currencies("US$ thousands") == {"USD"}
    assert H.tax("excl. GST") == {"excl_gst"} and H.tax("inclusive of GST") == {"incl_gst"}
    assert H.tax("revenue net of GST") == {"excl_gst"}
    assert H.scope("Standalone ... consolidated") == {"standalone", "consolidated"}
    assert H.audit("Unaudited") == {"unaudited"} and H.audit("(Audited, Ind AS)") == {"audited"}
    assert H.basis("(Audited, Ind AS)") == {"ind_as"} and H.basis("Management MIS") == {"management"}
    assert H.states_units("Amounts in ₹, excluding GST") and H.states_units("Channel P&L (₹)")


def test_taxonomy_aliases_are_unique_and_conservative():
    seen = {}
    for li in T.LINE_ITEMS:
        for a in li.aliases:
            assert a not in seen, (a, seen.get(a), li.id)
            seen[a] = li.id
    for ambiguous in ("orders", "sales", "units", "commission", "interest", "tax"):
        assert T.map_label(ambiguous).line_item is None, ambiguous


@pytest.mark.parametrize("label,section,item,dim,ctype", [
    ("Revenue from operations", None, "net_revenue", None, None),
    ("Less: Discounts", None, "discounts", None, None),
    ("(a) Cost of materials consumed", None, "cogs", None, None),
    ("Revenue (₹ lakh)", None, "net_revenue", None, None),
    ("D2C revenue", None, "net_revenue", "D2C", "d2c"),
    ("Net revenue - Marketplace M1", None, "net_revenue", "Marketplace M1", "marketplace"),
    ("Marketplace M2", "net_revenue", "net_revenue", "Marketplace M2", "marketplace"),
    ("Quick commerce", "net_revenue", "net_revenue", "Quick commerce", "quick_commerce"),
    ("Revenue (before scheme reclassification)", None, None, None, None),     # qualifier is kept: unmapped
    ("Influencer barter (non-cash)", None, None, None, None),
])
def test_label_mapping(label, section, item, dim, ctype):
    m = T.map_label(label, section)
    assert (m.line_item, m.dimension_value, m.channel_type) == (item, dim, ctype)


# --------------------------------------------------------------------------- P1 D2C monthly MIS
def test_p1_monthly_mis_anchor_month():
    r = run("Tamarind_Trail_MIS_FY2026.xlsx")
    nr = fact(r, "Monthly MIS!G10")
    assert (nr.line_item, nr.value_normalised, nr.currency, nr.tax_treatment, nr.scale_factor, nr.scale_source) == \
        ("net_revenue", "8700000", "INR", "excl_gst", 1, "units_stated")
    assert (nr.period_type, nr.period_start, nr.period_end, nr.fiscal_year) == ("FM", "2025-09-01", "2025-09-30", 2026)
    assert (nr.entity_scope, nr.audit_status, nr.source_tier, nr.status) == \
        ("standalone", "management_final", "record", "normalised")
    disc = fact(r, "Monthly MIS!G6")       # shown as (2,000,000)
    assert (disc.line_item, disc.value_stated, disc.value_normalised, disc.sign_convention, disc.negative_style) == \
        ("discounts", "-2000000", "2000000", "expense_shown_negative", "leading_minus")
    pg = fact(r, "Monthly MIS!G18")
    assert (pg.line_item, pg.value_normalised) == ("payment_gateway", "110448")
    apr = fact(r, "Monthly MIS!B10")
    assert (apr.value_normalised, apr.period_start) == ("6960000", "2025-04-01")     # 80% of 8,700,000
    orders = fact(r, "Monthly MIS!G29")
    assert (orders.line_item, orders.unit_kind, orders.value_normalised, orders.currency) == \
        ("orders_delivered", "count", "17760", None)
    assert "PLACEHOLDER_POLICY" in nr.flags


def test_p1_stated_thousands_sheet_and_unstated_summary():
    r = run("Tamarind_Trail_MIS_FY2026.xlsx")
    k = fact(r, "Sep-25 snapshot!B3")
    assert (k.value_stated, k.value_normalised, k.scale_factor, k.scale_source) == ("8700", "8700000", 1000, "table")
    s = fact(r, "Summary!B3")      # no scale, currency or GST stated: kept as stated, incomplete, never guessed
    assert (s.value_normalised, s.scale_source, s.currency, s.tax_treatment, s.status) == \
        ("8700", "not_stated", None, "unknown", "incomplete")
    assert set(s.missing) == {"currency", "tax_treatment"}
    assert {"SCALE_NOT_STATED", "CURRENCY_UNKNOWN", "TAX_TREATMENT_UNKNOWN"} <= set(codes(r))
    assert "HIDDEN_SHEET" in codes(r) and "FORMULA_NOT_CACHED" in codes(r)


def test_p1_unresolved_labels_are_listed_not_guessed():
    r = run("Tamarind_Trail_MIS_FY2026.xlsx")
    un = {u["label_norm"]: u for u in r.unresolved()}
    assert set(un) == {"influencer barter non cash", "orders"}
    assert un["orders"]["value_cells"] == 6 and un["orders"]["locations"] == ["Monthly MIS!row 32"]
    assert all(f.line_item is None for f in r.facts if f.label_norm in un)


def test_p1_order_export_csv_is_classified_and_deferred():
    r = run("Tamarind_Trail_orders_Sep25.csv")
    assert [(t.kind, t.ref) for t in r.tables] == [("order_export", "Tamarind_Trail_orders_Sep25.csv!A1:F5")]
    assert r.facts == [] and codes(r) == ["TABLE_NOT_PERIODIC"]


# --------------------------------------------------------------------------- P2 marketplace channel P&L
def test_p2_channel_rows_under_a_section_keep_their_channel():
    r = run("Kesar_Glow_Channel_PnL_Q2FY26.xlsx")
    exp = {"Channel P&L!B5": ("Marketplace M1", "marketplace", "13800000"),
           "Channel P&L!B6": ("Marketplace M2", "marketplace", "4930000"),
           "Channel P&L!B7": ("D2C", "d2c", "3000000")}
    for cell, (dim, ctype, value) in exp.items():
        f = fact(r, cell)
        assert (f.line_item, f.dimension_value, f.channel_type, f.value_normalised) == ("net_revenue", dim, ctype, value)
        assert (f.period_type, f.period_start, f.period_end, f.accounting_basis) == \
            ("FQ", "2025-07-01", "2025-09-30", "management")
    tot = fact(r, "Channel P&L!B8")
    assert (tot.line_item, tot.is_total, tot.dimension_value, tot.value_normalised) == \
        ("net_revenue", True, None, "21730000")
    fee = fact(r, "Channel P&L!B12")
    assert (fee.line_item, fee.dimension_value) == ("marketplace_fees", "Marketplace M1")


def test_p2_settlement_report_and_planted_period_defects():
    r = run("Kesar_Glow_Channel_PnL_Q2FY26.xlsx")
    s = fact(r, "Settlement M1!D3")
    assert (s.accounting_basis, s.tax_treatment, s.status) == ("platform_report", "unknown", "incomplete")
    assert "PERIOD_LABEL_MISMATCH" in codes(r) and "AMBIGUOUS_PERIOD" in codes(r)
    cal = fact(r, "Calendar view!B3")
    assert (cal.period_type, cal.value_normalised, cal.status) == (None, None, "incomplete")
    un = {u["label_norm"] for u in r.unresolved()}
    assert {"tcs withheld", "tds u s 194 o", "commission", "amount settled",
            "freight to platform warehouses marketplace m2"} == un


# --------------------------------------------------------------------------- P3 audited and MIS
def test_p3_audited_statements_in_crore():
    r = run("Banyan_Brew_Audited_FS_FY25.xlsx")
    rev = fact(r, "P&L!B5")
    assert (rev.line_item, rev.value_stated, rev.value_normalised, rev.scale_factor, rev.precision) == \
        ("net_revenue", "42.6", "426000000", 10 ** 7, "100000")
    assert (rev.accounting_basis, rev.audit_status, rev.entity_scope, rev.tax_treatment, rev.precision_source) == \
        ("ind_as", "audited", "standalone", "excl_gst", "number_format")
    prior = fact(r, "P&L!C5")
    assert (prior.value_normalised, prior.labelled_restated, prior.fiscal_year) == ("279000000", True, 2024)
    loss = fact(r, "P&L!B10")
    assert (loss.line_item, loss.value_normalised, loss.sign_convention) == ("net_income", "-21500000", "as_reported")
    inv = fact(r, "Balance Sheet!B4")
    assert (inv.line_item, inv.period_type, inv.period_end, inv.value_normalised) == \
        ("inventory", "POINT", "2025-03-31", "44000000")
    assert codes(r) == []
    assert {t.statement_type for t in r.tables} == {"income_statement", "balance_sheet"}


def test_p3_mis_planted_scope_scale_and_ytd_defects():
    r = run("Banyan_Brew_MIS_FY25.xlsx")
    c = codes(r)
    assert "SCOPE_CONFLICT" in c and "SCALE_CONFLICT" in c and "POSSIBLE_YTD_COLUMN" in c
    ch = fact(r, "Channel split!B5")
    assert (ch.line_item, ch.dimension_value, ch.entity_scope, ch.status) == \
        ("net_revenue", "D2C", "conflict", "incomplete")
    gt = fact(r, "GT summary!B4")
    assert (gt.value_normalised, gt.scale_factor, gt.status) == (None, None, "incomplete") and "scale" in gt.missing
    q3 = fact(r, "Quarterly!D3")
    assert "POSSIBLE_YTD_COLUMN" in q3.issue_codes and q3.value_normalised == "295000000"   # unchanged, flagged
    assert fact(r, "MIS!B4").line_item == "trade_schemes"
    assert {"revenue before scheme reclassification", "intercompany sales", "secondary sales"} == \
        {u["label_norm"] for u in r.unresolved()}


# --------------------------------------------------------------------------- P4 inventory-heavy apparel
def test_p4_balance_sheet_date_headers_cash_flow_and_monthly_lakh():
    r = run("Indigo_Loom_FY25_Financials.xlsx")
    inv = fact(r, "Balance Sheet!B3")
    assert (inv.period_type, inv.period_end, inv.value_normalised, inv.audit_status) == \
        ("POINT", "2025-03-31", "84000000", "audited")
    assert fact(r, "Balance Sheet!C3").precision == "1000000"        # General format: table precision (0.1 Cr)
    cfo = fact(r, "Cash Flow!B3")
    assert (cfo.line_item, cfo.value_normalised, cfo.period_type) == ("cfo", "-56000000", "FY")
    opening = fact(r, "Cash Flow!B7")
    assert (opening.line_item, opening.period_type, opening.period_end) == ("opening_cash", "POINT", "2024-03-31")
    closing = fact(r, "Cash Flow!B8")
    assert (closing.line_item, closing.period_end) == ("cash", "2025-03-31")
    gs = fact(r, "Monthly FY26!J3")
    assert (gs.line_item, gs.value_normalised, gs.tax_treatment, gs.period_end, gs.audit_status) == \
        ("gross_sales", "19000000", "incl_gst", "2025-12-31", "management_final")
    neg = fact(r, "Monthly FY26!J4")
    assert neg.value_normalised == "-500000" and "NEGATIVE_IMPOSSIBLE" in neg.issue_codes
    stores = fact(r, "Store metrics!B3")
    assert (stores.status, stores.period_type) == ("incomplete", None) and "AMBIGUOUS_PERIOD" in codes(r)
    bud = fact(r, "Budget!B3")
    assert bud.forward_looking is True and "FORWARD_LOOKING_PERIOD" in codes(r)


def test_p4_nine_months_are_nine_monthly_facts_and_no_fiscal_year_total():
    r = run("Indigo_Loom_FY25_Financials.xlsx")
    sales = [f for f in r.facts if f.line_item == "gross_sales"]
    assert len(sales) == 9 and {f.period_type for f in sales} == {"FM"}
    assert not any(f.period_type == "FY" and f.fiscal_year == 2026 for f in r.facts)


def test_p5_cap_table_is_classified_and_deferred():
    r = run("Orbit_Pet_Cap_Table.xlsx")
    assert [t.kind for t in r.tables] == ["cap_table"] and r.facts == []


# --------------------------------------------------------------------------- policy and analyst mappings
def test_bare_year_policy_resolves_the_ambiguous_header():
    r = run("Indigo_Loom_FY25_Financials.xlsx", NormalisationPolicy(bare_year="fiscal_end_year"), "deal_setting")
    stores = fact(r, "Store metrics!B3")
    assert (stores.status, stores.period_type, stores.period_end) == ("normalised", "POINT", "2025-03-31")
    assert "PLACEHOLDER_POLICY" not in stores.flags


def test_default_currency_policy_is_recorded_as_its_source():
    r = run("Tamarind_Trail_MIS_FY2026.xlsx", NormalisationPolicy(default_currency="INR"), "deal_setting")
    s = fact(r, "Summary!B3")
    assert (s.currency, s.currency_source) == ("INR", "policy") and "CURRENCY_FROM_POLICY" in s.flags
    assert s.tax_treatment == "unknown"            # the policy cannot fill GST treatment


def test_analyst_mapping_and_ignore_apply_and_change_content():
    base = run("Tamarind_Trail_MIS_FY2026.xlsx")
    mapped = run("Tamarind_Trail_MIS_FY2026.xlsx", analyst={
        "orders": T.Mapping("orders_placed", method="analyst"),
        "influencer barter non cash": T.Mapping(None, method="ignored")})
    o = fact(mapped, "Monthly MIS!G32")
    assert (o.line_item, o.mapping_method, o.status) == ("orders_placed", "analyst", "normalised")
    assert mapped.unresolved() == [] and len(mapped.ignored) == 1
    assert o.fact_key == fact(base, "Monthly MIS!G32").fact_key            # same identity, new content
    assert o.content_sha256 != fact(base, "Monthly MIS!G32").content_sha256


def test_pipeline_is_deterministic():
    a, b = run("Banyan_Brew_MIS_FY25.xlsx"), run("Banyan_Brew_MIS_FY25.xlsx")
    assert a.result_sha256 == b.result_sha256 and [f.content_sha256 for f in a.facts] == \
        [f.content_sha256 for f in b.facts]


# --------------------------------------------------------------------------- static guards
def _finance_sources():
    return sorted((BACKEND / "finance").glob("*.py"))


def test_no_float_arithmetic_or_literals_in_finance():
    for path in _finance_sources():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                pytest.fail(f"float literal in {path.name}:{node.lineno}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float":
                pytest.fail(f"float() call in {path.name}:{node.lineno}")


def test_production_code_never_imports_the_test_oracle():
    """docs/phase2/reference_expected.py is a test oracle: no backend module may import or load it."""
    for path in BACKEND.rglob("*.py"):
        if "tests" in path.parts or ".venv" in path.parts or "site-packages" in path.parts:
            continue
        tree = ast.parse(path.read_text(errors="ignore"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any("reference_expected" in a.name for a in node.names), path
            elif isinstance(node, ast.ImportFrom):
                assert "reference_expected" not in (node.module or "") and \
                    not any("reference_expected" in a.name for a in node.names), path
            elif isinstance(node, ast.Call):
                fn = ast.unparse(node.func)
                if any(k in fn for k in ("import_module", "spec_from_file_location", "run_path", "__import__")):
                    assert "reference_expected" not in ast.unparse(node), path


def test_finance_pure_modules_do_not_touch_the_database_or_network():
    pure = [p for p in _finance_sources() if p.name != "ingest_store.py"]
    for path in pure:
        src = path.read_text()
        for banned in ("sqlalchemy", "db.models", "requests", "httpx", "urllib", "socket", "datetime.now", "utcnow",
                       "llm_gateway", "random"):
            assert banned not in src, (path.name, banned)


def test_date_header_cells_become_points_or_months():
    p = PER.parse(datetime(2025, 3, 31), MARCH)
    assert p.date_cell and p.period.type == "POINT" and p.period.end == date(2025, 3, 31)
