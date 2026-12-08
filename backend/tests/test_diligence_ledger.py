"""M2: one calculation path. The diligence workflow takes revenue, costs and customers from the deal's normalised
finance facts (diligence/ledger.py), frozen when the run starts, so the memo and the financial-analysis engine report
the same values; an analyst correction to the ledger changes both. Synthetic data, scripted test model."""
from decimal import Decimal
from types import SimpleNamespace

import db.models as m
from diligence import financials as FX
from diligence import store
from finance.engine.analysis import analyse
from finance.ingest_store import FinanceIngestStore
from diligence.ledger import snapshot
from tests.conftest import TestingSessionLocal
from tests.support import synthetic_dataroom as DR
from tests.test_diligence_workflow import gateway, make_tenant, outputs, work
from tests.test_finance_ingest_store import blobs, upload  # noqa: F401  (fixture + helper)

WORKBOOK = "Brightleaf_financials_FY2024_FY2025.xlsx"
# diligence metric -> finance-engine metric with the same definition
SHARED = {"revenue_growth": "net_revenue_growth", "repeat_rate": "repeat_customer_rate", "aov": "aov"}


# ------------------------------------------------------------------ selection (pure)
def _fig(i, value, source_class="data_room", ledger=False, document="d1"):
    return FX.Fig(id=i, metric="revenue", period="FY2025", value=Decimal(value), unit="currency",
                  source_class=source_class, document=document, ledger=ledger)


def test_a_ledger_figure_is_preferred_over_extracted_and_presented_figures():
    figs = [_fig("A", "4200000", "presentation", document="deck"), _fig("B", "3500000", document="other"),
            _fig("L", "3600000", ledger=True)]
    assert FX.select(figs, "revenue", "FY2025") == (figs[2], None)
    # without the ledger, two records that disagree make the input unusable (unchanged behaviour)
    assert FX.select(figs[:2] + [_fig("C", "3600000", document="x")], "revenue", "FY2025") == (None, "conflicting")
    # two ledger facts that disagree stay a conflict, as in the engine
    assert FX.select([figs[2], _fig("M", "3700000", ledger=True)], "revenue", "FY2025") == (None, "conflicting")


# ------------------------------------------------------------------ workflow
def _ledger_deal():
    s = TestingSessionLocal()
    t = make_tenant(s, "ledger")
    s.commit()
    s.close()
    ids = {name: upload(t, name, data) for name, data in DR.files()}
    s = TestingSessionLocal()
    wb = s.get(m.DocVersion, ids[WORKBOOK])
    doc = s.get(m.DocDocument, wb.document_id).public_id
    s.close()
    return SimpleNamespace(t=t, version_id=ids[WORKBOOK], doc=doc)


def _ingest(d):
    from docintel.service import DocumentService

    s = TestingSessionLocal()
    v = s.get(m.DocVersion, d.version_id)
    FinanceIngestStore(s, d.t.ws, d.t.decision).ingest(v, DocumentService(s).store.get(d.t.ws, v.storage_key,
                                                                                      v.content_sha256), "test")
    s.commit()
    s.close()


def _engine(d) -> dict:
    s = TestingSessionLocal()
    facts = FinanceIngestStore(s, d.t.ws, d.t.decision).current_facts()
    out = {(c["metric"], c["period"]): c for sec in analyse(facts)["sections"].values() for c in
           [x if isinstance(x, dict) else x.as_dict() for x in sec]}
    s.close()
    return out


def _run(d):
    s = TestingSessionLocal()
    ledger = snapshot(s, d.t.ws, d.t.decision)
    run = store.create_run(s, d.t.user, d.t.decision, d.t.ws, "consumer", ledger_snapshot=ledger)
    rid = run.public_id
    s.close()
    gw, _ = gateway()
    work(gw)
    rows, status = outputs(rid)
    assert status[0] == "succeeded", status
    return rows, ledger


def _engine_value(c):
    v = c["value"]
    return Decimal(str(v["FY2025"] if isinstance(v, dict) else v))


def test_diligence_and_engine_report_the_same_values_and_corrections_change_both(clean_db, blobs):  # noqa: F811
    d = _ledger_deal()
    s = TestingSessionLocal()
    st = FinanceIngestStore(s, d.t.ws, d.t.decision)
    st.set_policy({"tax_attestations": {d.doc: "excl_gst"}}, d.t.user.id, "Synthetic: P&L confirmed net of GST")
    s.commit()
    s.close()
    _ingest(d)

    rows, ledger = _run(d)
    assert ledger["facts"] and {f["metric"] for f in ledger["facts"]} >= {"revenue", "cogs", "active_customers"}
    figs = {f["id"]: f for o in rows.values() for f in o["figures"]}
    ledger_figs = [f for f in figs.values() if f.get("ledger_fact")]
    rev = next(f for f in ledger_figs if f["metric"] == "revenue" and f["period"] == "FY2025")
    assert rev["value"] == 3600000 and "3600000" in rev["evidence"]["quote"]   # cited to the workbook row
    # no model-extracted figure duplicates a ledger cell
    assert not [f for f in figs.values() if not f.get("ledger_fact") and f["metric"] == "revenue"
                and f["period"] == "FY2025" and f["source_class"] == "data_room"]

    metrics = {(mt["name"], mt["period"]): mt for mt in rows["financial"]["metrics"]}
    engine = _engine(d)
    for dm, em in (("revenue_growth", "net_revenue_growth"), ("repeat_rate", "repeat_customer_rate")):
        mine, theirs = metrics[(dm, "FY2025")], engine.get((em, "FY2025")) or engine[(em, None)]
        assert mine["status"] == "computed", dm
        assert Decimal(mine["value"]) == FX.quantize(_engine_value(theirs), mine["unit"]), (dm, mine, theirs)
        assert all(figs[i].get("ledger_fact") for i in mine["inputs"]), dm      # computed from the ledger
    # gross margin x revenue = the engine's CM1 (same facts)
    gm = Decimal(metrics[("gross_margin", "FY2025")]["value"])
    assert gm * 3600000 == _engine_value(engine[("cm1", "FY2025")])
    # the deck's revenue (4.2M) still conflicts with the ledger: the contradiction is not lost
    conflicts = [c["description"] for o in rows.values() for c in o["contradictions"]]
    assert any("revenue for FY2025" in c for c in conflicts)
    assert "aov" not in {k[0] for k, v in metrics.items() if v["status"] == "computed"
                         and all(figs[i].get("ledger_fact") for i in v["inputs"])}

    # Correction: the analyst maps the workbook's "Orders" row. After re-ingestion, a new run's AOV is computed
    # from the ledger and equals the engine's AOV.
    s = TestingSessionLocal()
    FinanceIngestStore(s, d.t.ws, d.t.decision).add_mapping("Orders", "map", d.t.user.id,
                                                             "Synthetic: orders placed", line_item="orders_placed")
    s.commit()
    s.close()
    _ingest(d)
    rows2, _ = _run(d)
    figs2 = {f["id"]: f for o in rows2.values() for f in o["figures"]}
    aov = {(mt["name"], mt["period"]): mt for mt in rows2["financial"]["metrics"]}[("aov", "FY2025")]
    engine2 = _engine(d)
    assert aov["status"] == "computed" and all(figs2[i].get("ledger_fact") for i in aov["inputs"])
    assert Decimal(aov["value"]) == FX.quantize(_engine_value(engine2[("aov", "FY2025")]), "currency")


def test_without_ingested_workbooks_the_run_has_no_ledger(clean_db, blobs):  # noqa: F811
    d = _ledger_deal()
    s = TestingSessionLocal()
    assert snapshot(s, d.t.ws, d.t.decision) is None
    s.close()


def test_unattested_revenue_stays_out_of_diligence_as_it_stays_out_of_the_engine(clean_db, blobs):  # noqa: F811
    d = _ledger_deal()
    _ingest(d)                       # GST treatment not stated: revenue is incomplete in the ledger
    s = TestingSessionLocal()
    ledger = snapshot(s, d.t.ws, d.t.decision)
    s.close()
    assert "revenue" not in {f["metric"] for f in ledger["facts"]}
    assert {"cogs", "active_customers"} <= {f["metric"] for f in ledger["facts"]}
    assert ledger["excluded"]["not_normalised"] >= 2
    assert {(w["metric"], w["period"]) for w in ledger["withheld"]} >= {("revenue", "FY2024"), ("revenue", "FY2025")}
    assert all("tax_treatment" in w["missing"] for w in ledger["withheld"] if w["metric"] == "revenue")


def test_withheld_revenue_is_not_taken_from_the_workbook_by_the_model(clean_db, blobs):  # noqa: F811
    """Same rule in both paths: the engine reports growth unavailable, so diligence does not compute it from a
    model-extracted copy of the same cells, and says why in a gap."""
    d = _ledger_deal()
    _ingest(d)
    rows, _ = _run(d)
    figs = [f for o in rows.values() for f in o["figures"]]
    assert not [f for f in figs if f["metric"] == "revenue" and f["source_class"] == "data_room"]
    metrics = {(mt["name"], mt["period"]): mt for mt in rows["financial"]["metrics"]}
    assert metrics.get(("revenue_growth", "FY2025"), {"status": "unavailable"})["status"] != "computed"
    gap = {g["id"]: g for g in rows["financial"]["gaps"]}["GAP-ledger-revenue"]
    assert "tax_treatment" in gap["why_it_matters"] and gap["critical"]
