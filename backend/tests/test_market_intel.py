"""Market and competitive intelligence: bottom-up sizing reference cases (pure) and the competitor register,
diligence import and market-sizing API (Postgres). Synthetic, fictional data only."""
from datetime import datetime
from decimal import Decimal as Dd

import pytest

from finance.engine import market as MK
from finance.engine.core import EngineInputError
from tests.conftest import TestingSessionLocal
from tests.test_ci_api import team  # noqa: F401  (fixture)

B = "/api/v2"
SRC = {"source": "Synthetic census table 4 (fictional)", "basis": "public_record"}
SIZING = {
    "currency": "inr", "year": 2026, "geography": "India, urban",
    "segments": [
        {"name": "urban women 25-44", "units": {"value": 50_000_000, **SRC},
         "addressable_share": {"value": "0.4", "source": "Synthetic survey Q3 (fictional)", "basis": "third_party"},
         "purchases_per_year": {"value": 6, "source": "Synthetic survey Q5", "basis": "third_party"},
         "average_price": {"value": 500, "source": "price scan of 20 SKUs", "basis": "data_room_analysis"}},
        {"name": "urban men 25-44", "units": {"value": 40_000_000, **SRC},
         "addressable_share": {"value": "0.1", "source": "Synthetic survey Q3", "basis": "third_party"},
         "purchases_per_year": {"value": 4, "source": "Synthetic survey Q5", "basis": "third_party"},
         "average_price": {"value": 400, "source": "price scan", "basis": "data_room_analysis"}},
    ],
    "serviceable_filters": [{"name": "online channel", "share": {"value": "0.3", "source": "channel study", "basis": "third_party"}},
                            {"name": "top 50 cities", "share": {"value": "0.5", "source": "census", "basis": "public_record"}}],
    "obtainable_share": {"value": "0.05", "basis": "analyst_assumption", "source": "IC base case, 5 years"},
    "som_horizon_year": 2031,
    "top_down": {"category_spend": {"value": 200_000_000_000, "source": "Synthetic industry report", "basis": "third_party"},
                 "share": {"value": "0.3", "source": "same report, segment table", "basis": "third_party"}},
    "claims": [{"kind": "TAM", "value": 300_000_000_000, "source": "Company deck slide 6", "basis": "management_claim"}],
}


def _by(calcs):
    return {c.metric: c for c in calcs}


# --------------------------------------------------------------------------------------------- reference
def test_bottom_up_tam_sam_som_and_cross_checks():
    out = _by(MK.bottom_up(SIZING))
    # 50M x 0.4 x 6 x 500 = 60bn; 40M x 0.1 x 4 x 400 = 6.4bn
    assert out["tam_bottom_up"].value == Dd("66400000000") and out["tam_bottom_up"].status == "valid"
    assert out["tam_bottom_up"].currency == "INR" and out["tam_bottom_up"].period == "2026"
    assert out["sam"].value == Dd("9960000000")                     # x 0.3 x 0.5
    assert out["som"].value == Dd("498000000") and out["som"].period == "2031"
    assert out["tam_top_down"].value == Dd("60000000000")
    tdb = out["top_down_vs_bottom_up"]
    assert tdb.status == "valid" and round(tdb.value, 4) == Dd("0.9036")
    claim = out["claimed_tam_vs_bottom_up"]
    assert claim.status == "warning" and round(claim.value["ratio"], 2) == Dd("4.52")
    assert "unsupported" in claim.issues[0] and claim.value["claim_basis"] == "management_claim"
    units = next(i for i in out["tam_bottom_up"].inputs if i.name == "urban women 25-44: units")
    assert units.source["source"].startswith("Synthetic census") and units.source["type"] == "public_record"


def test_unsourced_drivers_are_flagged_not_hidden():
    raw = {"currency": "INR", "segments": [{"name": "all", "units": 1000, "purchases_per_year": 2, "average_price": 10}]}
    tam = _by(MK.bottom_up(raw))["tam_bottom_up"]
    assert tam.value == 20000 and tam.status == "warning"
    assert "all: units" in tam.issues[0] and "all: average_price" in tam.issues[0]


@pytest.mark.parametrize("bad", [
    {"segments": []},
    {"segments": [{"units": 1, "purchases_per_year": 1, "average_price": 1, "addressable_share": "1.5"}]},
    {"segments": [{"units": -1, "purchases_per_year": 1, "average_price": 1}]},
    {"currency": "INR", "segments": [{"units": 1, "purchases_per_year": 1, "average_price": 1}],
     "claims": [{"kind": "TAM", "value": 5, "currency": "USD"}]},             # convert first, with a stated rate
    {"segments": [{"units": 1, "purchases_per_year": 1, "average_price": 1}], "claims": [{"kind": "SAM", "value": 5}]},
    {"segments": [{"units": {"value": 1, "basis": "rumour"}, "purchases_per_year": 1, "average_price": 1}]},
])
def test_invalid_sizing_inputs_are_refused(bad):
    with pytest.raises(EngineInputError):
        MK.bottom_up(bad)


# --------------------------------------------------------------------------------------------------- API
def _deal(client, h):
    r = client.post(f"{B}/deals", headers=h, json={"company_name": "Synthetic Glow Co", "business_model": "d2c_brand"})
    assert r.status_code == 201, r.text
    return r.json()["decision_id"]


def test_competitor_register(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    body = {"name": "Lumora Beauty Pvt Ltd", "category": "skincare", "price_tier": "premium", "currency": "inr",
            "total_funding": "250000000", "channels": ["D2C website", "Marketplaces", "Marketplaces"],
            "basis": "third_party", "is_direct": True,
            "sources": [{"type": "url", "url": "https://example.test/lumora-funding", "accessed_on": "2026-11-30"}]}
    assert client.post(f"{B}/decisions/{did}/competitors", headers=H["Viewer"], json=body).status_code == 403
    assert client.post(f"{B}/decisions/{did}/competitors", headers=H["Outsider"], json=body).status_code == 404
    r = client.post(f"{B}/decisions/{did}/competitors", headers=H["Analyst"], json=body)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["currency"] == "INR" and c["channels"] == ["D2C website", "Marketplaces"] and c["evidenced"]
    dup = client.post(f"{B}/decisions/{did}/competitors", headers=H["Analyst"], json={"name": "lumora beauty"})
    assert dup.status_code == 409 and dup.json()["code"] == "DUPLICATE_COMPETITOR"
    for bad, code in (({"name": "X", "basis": "gossip"}, "INVALID_BASIS"),
                      ({"name": "X", "revenue": "10"}, "CURRENCY_REQUIRED"),
                      ({"name": "X", "sources": [{"type": "url", "url": "ftp://x"}]}, "INVALID_SOURCES"),
                      ({"name": "X", "sources": [{"type": "document", "segment_id": 999999}]}, "SOURCE_NOT_IN_DEAL")):
        resp = client.post(f"{B}/decisions/{did}/competitors", headers=H["Analyst"], json=bad)
        assert resp.status_code == 422 and resp.json()["code"] == code, (bad, resp.text)
    client.post(f"{B}/decisions/{did}/competitors", headers=H["Analyst"],
                json={"name": "Generic Mass Brand", "price_tier": "mass", "is_direct": False})

    up = client.patch(f"{B}/competitors/{c['id']}", headers=H["Partner"],
                      json={"positioning": "Clinical premium serums", "expected_version": 1})
    assert up.status_code == 200 and up.json()["version_no"] == 2
    stale = client.patch(f"{B}/competitors/{c['id']}", headers=H["Analyst"], json={"stage": "B", "expected_version": 1})
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    assert client.post(f"{B}/competitors/{c['id']}/remove", headers=H["Analyst"], json={}).status_code == 422
    assert client.post(f"{B}/competitors/{c['id']}/remove", headers=H["Analyst"],
                       json={"reason": "pivoted to haircare"}).json()["active"] is False

    land = client.get(f"{B}/decisions/{did}/competitors", headers=H["Viewer"]).json()
    assert land["summary"]["active"] == 1 and land["summary"]["direct"] == 0
    assert "No direct competitor recorded" in land["gaps"] and any("no source" in g for g in land["gaps"])
    full = client.get(f"{B}/decisions/{did}/competitors?include_inactive=true", headers=H["Viewer"]).json()
    assert len(full["items"]) == 2
    kinds = [a["kind"] for a in client.get(f"{B}/decisions/{did}/activity", headers=H["Viewer"]).json()["items"]]
    assert {"competitor_added", "competitor_updated", "competitor_removed"} <= set(kinds)


def test_import_from_diligence_and_market_sizing(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    nope = client.post(f"{B}/decisions/{did}/competitors/import-from-diligence", headers=H["Analyst"])
    assert nope.status_code == 409 and nope.json()["code"] == "NO_DILIGENCE_RUN"
    from db import models as m
    s = TestingSessionLocal()
    d = s.get(m.Decision, did)
    now = datetime(2026, 12, 7, 12)
    run = m.DiligenceRun(public_id="11111111-2222-3333-4444-555555555555", workspace_id=d.workspace_id,
                         decision_id=did, playbook_id="consumer", playbook_version="1", status="succeeded",
                         created_at=now, updated_at=now, completed_at=now)
    s.add(run)
    s.flush()
    s.add(m.DiligenceStageResult(run_id=run.id, workspace_id=d.workspace_id, stage="competition", seq=1, created_at=now,
                                 output={"competitors": [
                                     {"id": "c1", "name": "Plumora", "positioning": {
                                         "text": "Mass-premium body care", "basis": "management_claim",
                                         "evidence": [{"segment_id": 7, "quote": "Plumora is our closest peer"}]}}],
                                     "market_sizes": [{"kind": "TAM", "value": 3e11, "currency": "INR",
                                                       "geography": "India", "year": 2026,
                                                       "source_type": "management_estimate",
                                                       "basis": "management_claim",
                                                       "evidence": {"segment_id": 7, "quote": "a Rs 30,000 Cr market"}}],
                                     "sources": {"7": {"segment_id": 7, "document_id": "doc-1", "filename": "deck.pdf"}}}))
    s.commit()
    s.close()
    imp = client.post(f"{B}/decisions/{did}/competitors/import-from-diligence", headers=H["Analyst"])
    assert imp.status_code == 200, imp.text
    assert len(imp.json()["created"]) == 1
    again = client.post(f"{B}/decisions/{did}/competitors/import-from-diligence", headers=H["Analyst"]).json()
    assert again["created"] == [] and again["sources_added_to"] == []             # idempotent
    comp = client.get(f"{B}/decisions/{did}/competitors", headers=H["Viewer"]).json()["items"][0]
    assert comp["name"] == "Plumora" and comp["basis"] == "management_claim"
    assert comp["sources"][0]["quote"] == "Plumora is our closest peer" and comp["sources"][0]["filename"] == "deck.pdf"

    empty = client.get(f"{B}/decisions/{did}/market-sizing", headers=H["Viewer"]).json()
    assert empty["model"] is None and empty["claims_on_record"][0]["quote"] == "a Rs 30,000 Cr market"
    assert client.post(f"{B}/decisions/{did}/market-sizing", headers=H["Viewer"], json={"inputs": SIZING}).status_code == 403
    r = client.post(f"{B}/decisions/{did}/market-sizing", headers=H["Analyst"], json={"inputs": SIZING})
    assert r.status_code == 201, r.text
    calcs = {c["metric"]: c for c in r.json()["run"]["sections"]["market"]}
    assert calcs["tam_bottom_up"]["value"] == "66400000000" and calcs["som"]["value"] == "498000000"
    assert calcs["claimed_tam_vs_bottom_up"]["validation"]["status"] == "warning"
    got = client.get(f"{B}/decisions/{did}/market-sizing", headers=H["Viewer"]).json()
    assert got["model"]["version_no"] == 1 and got["run"]["id"] == r.json()["run"]["id"]
    bad = client.post(f"{B}/decisions/{did}/market-sizing", headers=H["Analyst"], json={"inputs": {"segments": []}})
    assert bad.status_code == 422 and bad.json()["code"] == "INVALID_FINANCIAL_INPUT"
    assert client.get(f"{B}/decisions/{did}/market-sizing", headers=H["Outsider"]).status_code == 404
