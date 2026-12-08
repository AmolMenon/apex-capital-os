"""Financial analysis API (Postgres): fact analysis over an ingested synthetic MIS, versioned analyst models, stored
provenance, role policy, tenant isolation, append-only storage. Synthetic, fictional data only."""
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import TestingSessionLocal
from tests.test_ci_api import team  # noqa: F401  (fixture)
from tests.test_finance_ingest_store import blobs, ingest, upload  # noqa: F401  (fixture + helpers)

B = "/api/v2"
CAP = {"cap_table": {"classes": [{"name": "Common", "is_common": True}],
                     "holdings": [{"holder": "Founders", "share_class": "Common", "shares": 8_000_000}],
                     "pool_unallocated": 1_000_000},
       "round": {"pre_money": 9_000_000, "investments": {"Fund": 3_000_000},
                 "new_class": {"name": "Series A", "seniority": 1, "liq_pref_multiple": 1}}}


def _deal(client, h, **kw):
    body = {"company_name": "Tamarind Trail (synthetic)", "business_model": "d2c_brand", "currency": "INR"} | kw
    r = client.post(f"{B}/deals", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()["decision_id"]


def _tenant(client, h, did):
    s = TestingSessionLocal()
    from db import models as m
    d = s.get(m.Decision, did)
    out = SimpleNamespace(ws=d.workspace_id, decision=did,
                          user=SimpleNamespace(id=client.get("/api/v1/auth/me", headers=h).json()["id"]))
    s.close()
    return out


def test_fact_analysis_over_ingested_mis(client, team, blobs):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    assert client.get(f"{B}/decisions/{did}/financial-analysis", headers=H["Viewer"]).json() == {"run": None}
    t = _tenant(client, H["Analyst"], did)
    ingest(t, upload(t, "Tamarind_Trail_MIS_FY2026.xlsx"))

    assert client.post(f"{B}/decisions/{did}/financial-analysis/run", headers=H["Viewer"]).status_code == 403
    r = client.post(f"{B}/decisions/{did}/financial-analysis/run", headers=H["Analyst"])
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["kind"] == "fact_analysis" and run["summary"]["definition"]["id"] == "d2c_standard"
    assert run["summary"]["facts_used"] > 0 and run["summary"]["conflicts"] == []
    sep = {c["metric"]: c for c in run["sections"]["unit_economics"] if c["period"] == "2025-09"}
    # oracle P1, Sep-25 (ex GST): net revenue 8,700,000; COGS 3,480,000; CM2 costs 2,266,848; marketing 2,500,000
    assert sep["cm1"]["value"] == "5220000" and sep["cm2"]["value"] == "2953152" and sep["cm3"]["value"] == "453152"
    assert sep["cac"]["value"].startswith("277.77")              # 2,500,000 / 9,000 new customers
    # provenance: every input of a stored calculation cites the fact, document and cell it came from
    cogs = next(i for i in sep["cm1"]["inputs"] if i["name"] == "cogs")
    assert cogs["source"]["type"] == "fin_fact" and cogs["source"]["document"] == "Tamarind_Trail_MIS_FY2026.xlsx"
    assert "!" in cogs["source"]["location"]
    for key in ("formula", "formula_version", "engine_version", "assumptions", "period", "currency", "computed_at",
                "validation"):
        assert key in sep["cm1"]
    # the calculation is retrievable on its own; the latest run is served to readers
    one = client.get(f"{B}/financial-calculations/{sep['cm1']['id']}", headers=H["Viewer"])
    assert one.status_code == 200 and one.json()["run"] == run["id"]
    assert client.get(f"{B}/financial-calculations/{sep['cm1']['id']}", headers=H["Outsider"]).status_code == 404
    assert client.get(f"{B}/decisions/{did}/financial-analysis", headers=H["Viewer"]).json()["run"]["id"] == run["id"]
    gtn = next(c for c in run["sections"]["revenue_quality"]
               if c["metric"] == "gross_to_net_bridge" and c["period"] == "2025-09")
    assert gtn["value"]["top_line"] == "gmv" and gtn["validation"]["status"] == "valid"

    # an analysis setting changes the definition for the next run; the earlier run is kept
    cfg = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Analyst"],
                      json={"kind": "analysis_config", "inputs": {"cm_definition": "subscription"}})
    assert cfg.status_code == 201, cfg.text
    run2 = client.post(f"{B}/decisions/{did}/financial-analysis/run", headers=H["Analyst"]).json()
    assert run2["summary"]["definition"]["id"] == "subscription" and run2["id"] != run["id"]
    runs = client.get(f"{B}/decisions/{did}/financial-analysis/runs?kind=fact_analysis", headers=H["Viewer"]).json()
    assert [x["id"] for x in runs["items"]] == [run2["id"], run["id"]]


def test_models_are_versioned_computed_and_validated(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    r = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Analyst"],
                    json={"kind": "cap_table_round", "inputs": CAP, "notes": "term sheet draft 1"})
    assert r.status_code == 201, r.text
    v1 = r.json()
    assert v1["model"]["version_no"] == 1 and v1["run"]["summary"]["model_kind"] == "cap_table_round"
    price = next(c for c in v1["run"]["sections"]["round"] if c["metric"] == "price_per_share")
    assert price["value"] == "1" and price["inputs"][0]["name"] == "pre_money_valuation"

    v2 = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Partner"],
                     json={"kind": "cap_table_round", "inputs": CAP | {"waterfall_exit_values": [8_000_000]}}).json()
    assert v2["model"]["version_no"] == 2 and v2["model"]["id"] != v1["model"]["id"]
    wf = v2["run"]["sections"]["waterfall"][0]["value"]
    assert wf["by_holder"]["Fund"] == "3000000"                       # 1x preference beats 25% of 8M
    latest = client.get(f"{B}/decisions/{did}/fin-models", headers=H["Viewer"]).json()["items"]
    assert [(x["kind"], x["version_no"]) for x in latest] == [("cap_table_round", 2)]
    allv = client.get(f"{B}/decisions/{did}/fin-models?all_versions=true", headers=H["Viewer"]).json()["items"]
    assert [x["version_no"] for x in allv] == [2, 1]
    got = client.get(f"{B}/fin-models/{v1['model']['id']}", headers=H["Viewer"]).json()
    assert got["model"]["notes"] == "term sheet draft 1" and got["run"]["model"]["version_no"] == 1

    # exit returns resolve the saved cap table by name
    ex = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Analyst"], json={
        "kind": "exit_returns", "inputs": {"investments": [{"date": "2025-01-01", "amount": 3_000_000}],
                                           "cap_table_model": "default", "fund_holder": "Fund",
                                           "exit_scenarios": [{"name": "base", "exit_value": 8_000_000,
                                                               "exit_date": "2030-01-01"}]}})
    assert ex.status_code == 201, ex.text
    assert ex.json()["run"]["sections"]["returns"][0]["value"][0]["moic"] == "1"

    # nothing is stored when the engine cannot compute
    n_before = len(client.get(f"{B}/decisions/{did}/fin-models?all_versions=true", headers=H["Viewer"]).json()["items"])
    for body in ({"kind": "scenarios", "inputs": {"scenarios": {"bull": {}}}},
                 {"kind": "cap_table_round", "inputs": {"cap_table": {"holdings": [{"holder": "X"}]}}},
                 {"kind": "made_up", "inputs": {}},
                 {"kind": "cohorts", "inputs": {"cohorts": [{"customers": 1, "revenue_by_month": [1]}],
                                                "source": {"type": "fin_fact", "id": "not-a-fact"}}}):
        bad = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Analyst"], json=body)
        assert bad.status_code == 422 and bad.json()["code"] == "INVALID_FINANCIAL_INPUT", bad.text
    assert len(client.get(f"{B}/decisions/{did}/fin-models?all_versions=true",
                          headers=H["Viewer"]).json()["items"]) == n_before

    # preview computes without storing
    pv = client.post(f"{B}/decisions/{did}/fin-models/preview", headers=H["Analyst"],
                     json={"kind": "cap_table_round", "inputs": CAP})
    assert pv.status_code == 200 and pv.json()["stored"] is False
    info = client.get(f"{B}/financial-engine", headers=H["Viewer"]).json()
    assert "d2c_standard" in info["cm_definitions"] and info["returns_basis"].startswith("gross")

    # inputs come back in the order they were entered (JSONB alone would reorder keys by length)
    base = {"start_monthly_revenue": 100000, "monthly_growth": "0.05", "gross_margin": "0.6",
            "variable_cost_pct": "0.1", "marketing_pct": "0.2", "fixed_costs_monthly": 50000,
            "opening_cash": 2000000, "months": 24}
    order = {"currency": "INR", "scenarios": {"base": base, "bear": base | {"monthly_growth": "0"}}, "buffer_months": 6}
    sv = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Analyst"],
                     json={"kind": "scenarios", "inputs": order, "notes": "order test"})
    assert sv.status_code == 201, sv.text
    got = client.get(f"{B}/fin-models/{sv.json()['model']['id']}", headers=H["Viewer"]).json()["model"]["inputs"]
    assert list(got) == ["currency", "scenarios", "buffer_months"]
    assert list(got["scenarios"]) == ["base", "bear"] and list(got["scenarios"]["base"]) == list(base)


def test_roles_tenancy_and_append_only(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    body = {"kind": "cap_table_round", "inputs": CAP}
    for role in ("Viewer", "Founder"):
        assert client.post(f"{B}/decisions/{did}/fin-models", headers=H[role], json=body).status_code == 403
        assert client.post(f"{B}/decisions/{did}/fin-models/preview", headers=H[role], json=body).status_code == 403
    assert client.get(f"{B}/decisions/{did}/fin-models", headers=H["Founder"]).status_code == 403
    for path in (f"/decisions/{did}/fin-models", f"/decisions/{did}/financial-analysis",
                 f"/decisions/{did}/financial-analysis/runs"):
        assert client.get(f"{B}{path}", headers=H["Outsider"]).status_code == 404
    assert client.post(f"{B}/decisions/{did}/fin-models", headers=H["Outsider"], json=body).status_code == 404
    saved = client.post(f"{B}/decisions/{did}/fin-models", headers=H["Analyst"], json=body).json()
    assert client.get(f"{B}/fin-models/{saved['model']['id']}", headers=H["Outsider"]).status_code == 404
    assert client.get(f"{B}/financial-runs/{saved['run']['id']}", headers=H["Outsider"]).status_code == 404
    assert client.get(f"{B}/financial-runs/{saved['run']['id']}", headers=H["Viewer"]).status_code == 200

    s = TestingSessionLocal()
    try:
        for table in ("fin_models", "fin_calc_runs", "fin_calculations"):
            for stmt in (f"UPDATE {table} SET created_at = created_at", f"DELETE FROM {table}"):
                with pytest.raises(DBAPIError):
                    s.execute(text(stmt))
                    s.flush()
                s.rollback()
    finally:
        s.close()
