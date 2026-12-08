"""validation/memo_compare: the real-deal comparison logic, on a constructed (fictional) pack and memo.
Pure: no database, no network."""
from __future__ import annotations

from decimal import Decimal

from validation.memo_compare import _period_key, compare, render


def _calc(i, metric, period, value, **kw):
    return {"id": f"K{i}", "kind": "metric", "origin": "calculation", "metric": metric, "period": period,
            "value": value, "text": f"{metric} {period} computed = {value}", "classification": "analyst_calculation",
            "verification": "unverified", "attributes": {"status": kw.get("status", "valid")}}


PACK = {"sha256": "ab" * 32, "items": [
    _calc(1, "net_revenue", "2025-09", "8700000"),
    _calc(2, "runway_months", "as at 2025-09-30", "15.2244"),
    _calc(3, "gross_margin_pct", "2025-09", "0.62"),
    _calc(4, "tam_bottom_up", "2026", "66400000000"),
    {**_calc(5, "claimed_tam_vs_bottom_up", "2026", {"ratio": "4.5"}, status="warning"),
     "text": "the claimed TAM is 4.5x the bottom-up estimate"},
    {"id": "X1", "kind": "risk", "origin": "risk_register", "text": "Runway of 5.2 months at the recent burn",
     "classification": "analyst_interpretation", "attributes": {"title": "Runway of 5.2 months"}},
    {"id": "T1", "kind": "objection", "origin": "red_team_rules",
     "text": "CAC is measured but lifetime value is not", "classification": "hypothesis"},
    {"id": "P1", "kind": "top_question", "text": "Explain cm2: marketplace fees not reported",
     "classification": "unavailable"},
    {"id": "R1", "kind": "competitor", "subject": "Lumora Beauty (synthetic)", "text": "Lumora Beauty (synthetic)"},
    {"id": "R2", "kind": "competitor", "subject": "Vayu Organics", "text": "Vayu Organics"},
    {"id": "F1", "kind": "figure", "origin": "deal_record", "text": "Claimed TAM 300000000000",
     "classification": "management_claim", "verification": "unverified"},
    {"id": "U1", "kind": "gap", "text": "Founders not evidenced", "classification": "unavailable"},
    {"id": "C1", "kind": "consumer_praise_theme", "text": "Customers praise visible results and repurchase"},
]}

MEMO = {
    "deal": {"name": "Fictional Co", "authorisation_ref": "test", "sanitised": True},
    "recommendation": "invest",
    "financial_metrics": [
        {"metric": "revenue", "period": "2025-09", "value": "87", "scale_to_apex": 100000},   # lakh -> units
        {"metric": "runway", "period": "as at 2025-09-30", "value": "18"},
        {"metric": "gross_margin", "period": "2025-09", "value": "62", "scale_to_apex": "0.01"},
        {"metric": "ebitda", "period": "FY2025", "value": "-5"},
        {"metric": "cac", "period": "2025-09", "value": "300"},
    ],
    "risks": [{"text": "Short runway", "keywords": ["runway"]},
              {"text": "Founder key-person risk", "keywords": ["founder|key-person"]}],
    "counter_thesis": [{"text": "LTV unproven", "keywords": ["lifetime|ltv"]}],
    "diligence_questions": [{"text": "Marketplace fees", "keywords": ["marketplace"]}],
    "market": {"tam": {"value": "300000000000", "basis": "third-party report"}},
    "competitors": ["Lumora Beauty", "Kama Ayurveda"],
    "consumer_insights": [{"text": "Repeat for results", "keywords": ["repurchase|repeat"]}],
}


def test_period_normalisation():
    assert _period_key("as at 2025-09-30") == "2025-09"
    assert _period_key("FY25") == _period_key("FY2025") == "FY2025"
    assert _period_key("2025-09") == "2025-09"


def test_compare_dimensions():
    c = compare(PACK, "further_diligence", MEMO, Decimal("0.02"))
    fm = {r["metric"]: r for r in c["financial_metrics"]["rows"]}
    assert fm["revenue"]["status"] == "agrees" and fm["revenue"]["apex_item"] == "K1"      # 87 lakh = 8.7m
    assert fm["runway"]["status"] == "differs" and fm["runway"]["relative_difference"] == "-0.1542"
    assert fm["gross_margin"]["status"] == "agrees"                                         # 62% = 0.62
    assert fm["ebitda"]["status"] == "not_computed_by_apex"
    assert fm["cac"]["status"] == "not_computed_by_apex"
    assert c["financial_metrics"]["agreement_rate"] == 0.4

    assert c["recommendation"] == {"memo": "invest", "apex": "further_diligence", "status": "differs",
                                   "memo_rationale": None, "analyst_judgement": None}
    risks = {r["memo"]: r for r in c["risks"]["rows"]}
    assert risks["Short runway"]["status"] == "raised_by_apex" and risks["Short runway"]["apex_items"] == ["X1"]
    assert risks["Founder key-person risk"]["status"] == "missed_by_apex"
    assert [a["id"] for a in c["risks"]["apex_only"]] == ["T1"]                # Apex-only finding, for judgement
    assert c["counter_thesis"]["coverage"] == 1.0
    assert c["diligence_questions"]["rows"][0]["apex_items"] == ["P1"]
    assert c["consumer_insights"]["coverage"] == 1.0

    mk = c["market"]["rows"][0]
    assert mk["status"] == "differs" and mk["ratio_memo_to_apex"] == "4.52"
    assert c["market"]["apex_claim_check"]["item"] == "K5"
    comps = {r["competitor"]: r["status"] for r in c["competitors"]["rows"]}
    assert comps == {"Lumora Beauty": "in_apex_register", "Kama Ayurveda": "missing_from_apex"}
    assert [a["id"] for a in c["competitors"]["apex_only"]] == ["R2"]

    assert [u["id"] for u in c["unsupported_claims_in_apex"]] == ["F1"]
    assert [u["id"] for u in c["information_apex_could_not_establish"]] == ["U1"]   # top questions excluded
    md = render(c)
    assert "| revenue | 2025-09 | 87 | 8700000 | 0.0000 | agrees | K1 |" in md
    assert "Founder key-person risk | missed_by_apex" in md


def test_empty_memo_gives_no_false_coverage():
    c = compare(PACK, "pass", {"deal": {}}, Decimal("0.02"))
    assert c["summary"]["risk_coverage"] is None and c["summary"]["financial_agreement_rate"] is None
    assert c["recommendation"]["status"] is None
