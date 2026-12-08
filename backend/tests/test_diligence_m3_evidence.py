"""M3: evidence as the source of truth for diligence (synthetic data, scripted test model).

- A document tagged third-party at upload is its own source class in diligence: its market sizes are third-party,
  its figures do not outrank the company's records, and the evidence store classifies them as third-party claims.
- The analyst's market model reaches diligence (acceptance F9): a bottom-up estimate from non-management drivers
  satisfies "market size from a source other than management", the memo shows it as an analyst calculation whose
  driver sources were stated by the analyst, and the red team compares management's figure with it.
"""
from decimal import Decimal

import pytest

from core.config import settings
from diligence import financials as FX
from diligence.playbook import classify_source, load_playbook
from tests.support import synthetic_dataroom as DR
from tests.test_diligence_workflow import api, gateway, work  # noqa: F401  (fixture)

B = "/api/v2"
SIZING = {"currency": "USD", "year": 2026,
          "segments": [{"name": "Urban plant-milk households (synthetic)",
                        "units": {"value": 4000000, "source": "Synthetic category study 2025", "basis": "third_party"},
                        "addressable_share": {"value": "0.30", "source": "Synthetic survey", "basis": "third_party"},
                        "purchases_per_year": {"value": 24, "source": "Synthetic panel", "basis": "third_party"},
                        "average_price": {"value": "3.5", "source": "Data-room price list",
                                          "basis": "data_room_analysis"}}],
          "serviceable_filters": [{"name": "online channel", "share": {"value": "0.4", "source": "Synthetic channel study",
                                                                       "basis": "third_party"}}],
          "obtainable_share": {"value": "0.05", "basis": "analyst_assumption", "source": "Assumption"}}
PROV = {"pitch_deck": "presentation", "financials": "record", "founder_bios": "company_narrative"}


# ------------------------------------------------------------------ pure
def test_a_third_party_document_is_its_own_source_class():
    pb = load_playbook("consumer")
    assert classify_source(pb, "Northfield_study.pdf", "third_party") == "third_party"
    assert classify_source(pb, "ledger.xlsx", "record") == "data_room"
    assert classify_source(pb, "deck.pptx", "company_narrative") == "presentation"


def test_a_third_party_figure_does_not_outrank_a_company_record():
    fig = lambda i, v, sc: FX.Fig(id=i, metric="revenue", period="FY2025", value=Decimal(v), unit="currency",  # noqa: E731
                                  source_class=sc, document=i)
    record, study = fig("R", "3600000", "data_room"), fig("T", "9000000", "third_party")
    assert FX.select([record, study], "revenue", "FY2025") == (record, None)


# ------------------------------------------------------------------ workflow through the API
def _run(client, api, name, research_provenance, sizing):  # noqa: F811
    h, did = api(name)
    for fname, data in DR.files():
        prov = next((v for k, v in PROV.items() if k in fname), research_provenance)
        r = client.post(f"{B}/decisions/{did}/documents", headers=h, files={"file": (fname, data)},
                        data={"provenance": prov})
        assert r.status_code == 201, r.text
    if sizing:
        assert client.post(f"{B}/decisions/{did}/market-sizing", headers=h,
                           json={"inputs": sizing}).status_code == 201
    r = client.post(f"{B}/decisions/{did}/diligence-runs", headers=h, json={"playbook": "consumer"})
    run_id = r.json()["id"]
    gw, _ = gateway()
    work(gw)
    view = client.get(f"{B}/diligence-runs/{run_id}", headers=h).json()
    assert view["status"] == "succeeded", view
    stages = {s: client.get(f"{B}/diligence-runs/{run_id}/stages/{s}", headers=h).json()
              for s in ("market", "red_team", "memo")}
    memo = client.get(f"{B}/diligence-runs/{run_id}/memo?format=markdown", headers=h).text
    return h, did, stages, memo


@pytest.fixture
def auth(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)


def test_analyst_market_model_closes_the_independent_source_gap(client, api, auth):  # noqa: F811
    # Control: research tagged as company narrative and no market model -> the gap is reported (Stage 6 F9).
    _, _, base, _ = _run(client, api, "m3-base", "company_narrative", None)
    assert "GAP-market-independent_market_source" in {g["id"] for g in base["market"]["gaps"]}

    h, did, st, memo = _run(client, api, "m3-model", "company_narrative", SIZING)
    assert "GAP-market-independent_market_source" not in {g["id"] for g in st["market"]["gaps"]}
    assert "Analyst bottom-up model 'default' v1: TAM 100,800,000, SAM 40,320,000, SOM 2,016,000 USD" in memo
    assert "not verified against documents" in memo
    # the red team compares the deck's SAM (6.5B) with the bottom-up SAM instead of "no independent source"
    objections = [o["objection"]["text"] for o in st["red_team"]["objections"]]
    sam = [t for t in objections if "is a management estimate" in t and "SAM" in t]
    assert sam and all("bottom-up SAM" in t and "x the bottom-up estimate" in t for t in sam), sam
    assert any("161.2x" in t for t in sam)          # the deck's 6.5B against the bottom-up 40.3M
    assert not [t for t in objections if "SAM) is a management estimate with no independent source" in t]
    # the completeness engine agrees: no request for a market size from a source other than management
    cov = client.post(f"{B}/decisions/{did}/coverage/assess", headers=h).json()
    req = [c for c in cov["items"] if "other than management" in (c["question"] or "")]
    assert req and all(c["status"] != "missing" and not c["request"] for c in req), req


def test_a_model_resting_on_management_claims_is_not_independent(client, api, auth):  # noqa: F811
    managed = {**SIZING, "segments": [{**SIZING["segments"][0],
                                       "units": {"value": 4000000, "source": "Pitch deck", "basis": "management_claim"}}]}
    _, _, st, memo = _run(client, api, "m3-managed", "company_narrative", managed)
    assert "GAP-market-independent_market_source" in {g["id"] for g in st["market"]["gaps"]}
    assert "not counted as an independent estimate" in memo


def test_a_third_party_upload_is_a_third_party_claim_end_to_end(client, api, auth):  # noqa: F811
    h, did, st, _ = _run(client, api, "m3-third", "third_party", None)
    sources = st["market"]["sources"]
    third = [s for s in st["market"]["market_sizes"] if s["value"] == 5.1e9]
    assert third and all(s["source_type"] == "third_party" and s["basis"] == "evidence" for s in third)
    assert all(sources[str(s["evidence"]["segment_id"])]["source_class"] == "third_party" for s in third)
    stm = client.get(f"{B}/decisions/{did}/statements?limit=2000", headers=h).json()["items"]
    sam = [x for x in stm if x.get("kind") == "market_size" and "5,100,000,000" in (x.get("text") or "")]
    assert sam and {x["classification"] for x in sam} == {"third_party_claim"}
    assert "GAP-market-independent_market_source" not in {g["id"] for g in st["market"]["gaps"]}


def test_market_model_drivers_are_evidence_and_assumptions_are_their_own_class(client, api, auth):  # noqa: F811
    h, did, _, _ = _run(client, api, "m3-assume", "company_narrative", SIZING)
    items = client.get(f"{B}/decisions/{did}/statements?limit=2000", headers=h).json()["items"]
    model = [x for x in items if "Market model 'default' v1" in (x.get("text") or "")
             or "(market model 'default' v1)" in (x.get("text") or "")]
    by_class = {}
    for x in model:
        by_class.setdefault(x["classification"], []).append(x)
    assert [x["text"] for x in by_class["assumption"]] == [
        "Market model 'default' v1: obtainable_share = 0.05 (basis: analyst assumption; source as stated by the "
        "analyst: Assumption)"]
    assert by_class["assumption"][0]["value"] in (0.05, "0.05")
    assert len(by_class["third_party_claim"]) == 4 and all(x["verification"] == "unverified"
                                                           for x in by_class["third_party_claim"])
    tam = [x for x in by_class["analyst_calculation"] if x["text"].startswith("Bottom-up TAM")]
    assert tam and tam[0]["text"] == "Bottom-up TAM (market model 'default' v1): 100,800,000 USD"
    links = client.get(f"{B}/statements/{tam[0]['id']}", headers=h).json()
    derived = [ln for ln in links["links"] if ln["relation"] == "derived_from" and ln["direction"] == "outgoing"]
    assert len(derived) == 4       # the four segment drivers TAM is computed from; not the filters or the share
    sam = [x for x in by_class["analyst_calculation"] if x["text"].startswith("Bottom-up SAM")][0]
    som = [x for x in by_class["analyst_calculation"] if x["text"].startswith("Bottom-up SOM")][0]
    to = lambda sid: {ln["other"]["id"]  # noqa: E731
                      for ln in client.get(f"{B}/statements/{sid}", headers=h).json()["links"]
                      if ln["relation"] == "derived_from" and ln["direction"] == "outgoing"}
    assert len(to(sam["id"])) == 2 and tam[0]["id"] in to(sam["id"])          # TAM and the channel filter
    assert to(som["id"]) == {sam["id"], by_class["assumption"][0]["id"]}       # SAM and the obtainable share


def test_a_figure_rejected_by_the_analyst_is_not_used_by_the_next_run(client, api, auth):  # noqa: F811
    h, did, _, _ = _run(client, api, "m3-reject", "company_narrative", None)
    items = client.get(f"{B}/decisions/{did}/statements?limit=2000", headers=h).json()["items"]
    deck_rev = [x for x in items if x.get("kind") == "figure" and x.get("metric") == "revenue"
                and x.get("period") == "FY2025" and "pitch_deck" in (x.get("text") or "")]
    assert len(deck_rev) == 1, [x.get("text") for x in items if x.get("kind") == "figure"]
    r = client.post(f"{B}/statements/{deck_rev[0]['id']}/verification", headers=h,
                    json={"status": "rejected", "reason": "Synthetic: the deck figure is a projection, not actuals"})
    assert r.status_code in (200, 201), r.text

    r = client.post(f"{B}/decisions/{did}/diligence-runs", headers=h, json={"playbook": "consumer"})
    run_id = r.json()["id"]
    gw, _ = gateway()
    work(gw)
    assert client.get(f"{B}/diligence-runs/{run_id}", headers=h).json()["status"] == "succeeded"
    stages = [client.get(f"{B}/diligence-runs/{run_id}/stages/{s}", headers=h).json()
              for s in ("intake", "business_model", "commercial", "financial")]
    figs = [f for o in stages for f in o["figures"]]
    srcs = {k: v for o in stages for k, v in o["sources"].items()}
    assert not [f for f in figs if f["metric"] == "revenue" and f["period"] == "FY2025"
                and "pitch_deck" in srcs[str(f["evidence"]["segment_id"])]["filename"]]
    assert any(f["metric"] == "revenue" and f["period"] == "FY2025" for f in figs)   # the record is still used
    # the rejection is not undone by re-extraction
    cur = client.get(f"{B}/statements/{deck_rev[0]['id']}", headers=h).json()["statement"]
    assert cur["verification"] == "rejected"
