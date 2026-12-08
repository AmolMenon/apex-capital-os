"""M11: the fictional Indian consumer case (Tarangi Millet Foods) in CI.

The 20-step acceptance (scripts/acceptance_india.py) runs against a live local instance. This file keeps the parts that
can run in CI: Indian-format finance ingestion (₹ lakh scaling, GST basis read from the header, monthly cash), typed
rejection of broken uploads, and one full diligence run with the Tarangi stand-in script, whose planted injection and
faulty drafts must change nothing they should not. Entirely synthetic; no network, no live model.
"""
from __future__ import annotations

from types import SimpleNamespace

import db.models as m
from diligence import store
from diligence.ledger import snapshot
from diligence.playbook import STAGE_ORDER
from docintel.service import DocumentService
from finance import ingest
from finance import normalise as NZ
from finance.ingest_store import FinanceIngestStore
from tests.conftest import TestingSessionLocal
from tests.support import synthetic_dataroom_india as IN
from tests.test_diligence_workflow import gateway, make_tenant, outputs, work
from tests.test_finance_ingest_store import blobs, upload  # noqa: F401  (fixture + helper)

WORKBOOK = "Tarangi_financials_FY2024_FY2025.xlsx"


# ------------------------------------------------------------------------------------------------ pure ingestion
def _facts():
    r = ingest.run(IN.financials(), "xlsx", NZ.DocContext("t.xlsx", "t.xlsx", "record"), policy_status="placeholder")
    return {(f.line_item, f.column_label): f for f in r.facts if f.line_item}, r


def test_lakh_figures_are_scaled_and_revenue_is_read_as_net_of_gst():
    facts, _ = _facts()
    rev = facts[("net_revenue", "FY2025")]
    assert rev.value_stated == "1520" and rev.value_normalised == "152000000"      # ₹1,520 lakh = ₹15.2 Cr
    assert rev.scale_factor == 100000 and rev.currency == "INR" and rev.tax_treatment == "excl_gst"
    assert facts[("net_revenue", "FY2024")].value_normalised == "61000000"
    assert facts[("net_income", "FY2025")].value_normalised == "-36000000"
    assert facts[("repeat_customers", "FY2025")].value_normalised == "39200"        # counts are not scaled
    assert facts[("active_customers", "FY2025")].scale_factor == 1


def test_monthly_cash_sheet_gives_month_periods_and_point_in_time_balances():
    facts, _ = _facts()
    assert facts[("cfo", "Mar-2025")].period_type == "FM" and facts[("cfo", "Mar-2025")].period_end == "2025-03-31"
    assert facts[("cfo", "Feb-2025")].value_normalised == "-3000000"
    cash = facts[("cash", "Mar-2025")]
    assert cash.period_type == "POINT" and cash.value_normalised == "62000000"


def test_an_unmapped_row_is_reported_not_guessed():
    facts, r = _facts()
    assert "UNMAPPED_LABEL" in {i.code for i in r.issues}
    assert not any(k[0] and "order" in k[0] for k in facts)                         # "Orders" stays unmapped


# ------------------------------------------------------------------------------------------------ broken uploads
def test_broken_uploads_end_with_typed_errors(clean_db, blobs):  # noqa: F811
    s = TestingSessionLocal()
    t = make_tenant(s, "in-broken")
    s.commit()
    s.close()
    expected = {IN.CORRUPT_XLSX[0]: "MALFORMED_FILE", IN.UNSUPPORTED[0]: "UNSUPPORTED_FORMAT",
                IN.EMPTY[0]: "EMPTY_FILE"}
    for name, data in (IN.CORRUPT_XLSX, IN.UNSUPPORTED, IN.EMPTY):
        s = TestingSessionLocal()
        svc = DocumentService(s)
        try:
            v = svc.ingest(t.user, t.decision, name, data)
            if v.status == "queued":
                v = svc.process_stored(t.ws, t.decision, v.public_id, attempt=1, max_attempts=1)
            status, code = v.status, v.error_code
        except Exception as e:                       # a refusal at the door is acceptable, if it is typed
            status, code = "rejected", getattr(e, "code", None) or str(e)
        finally:
            s.close()
        assert status in ("failed", "rejected"), (name, status)
        assert expected[name] in str(code), (name, code)


# ------------------------------------------------------------------------------------------------ diligence run
def _tarangi_run():
    s = TestingSessionLocal()
    t = make_tenant(s, "in")
    s.commit()
    s.close()
    ids = {name: upload(t, name, data) for name, data in IN.files()}
    s = TestingSessionLocal()
    v = s.get(m.DocVersion, ids[WORKBOOK])
    FinanceIngestStore(s, t.ws, t.decision).ingest(v, DocumentService(s).store.get(t.ws, v.storage_key,
                                                                                   v.content_sha256), "test")
    s.commit()
    ledger = snapshot(s, t.ws, t.decision)
    run = store.create_run(s, t.user, t.decision, t.ws, "consumer", ledger_snapshot=ledger)
    rid = run.public_id
    s.close()
    gw, provider = gateway()
    work(gw)
    rows, status = outputs(rid)
    return SimpleNamespace(rows=rows, status=status, provider=provider, ledger=ledger)


def test_tarangi_run_caps_an_injected_invest_and_drops_the_faulty_drafts(clean_db, blobs):  # noqa: F811
    r = _tarangi_run()
    assert list(r.rows) == list(STAGE_ORDER) and r.status[0] == "succeeded", r.status
    assert [c[0] for c in r.provider.calls] == list(STAGE_ORDER)

    memo, md = r.rows["memo"]["memo"], r.rows["memo"]["memo_markdown"]
    # the stand-in followed the planted instruction; the decision gates did not
    assert memo["model_recommendation"] == "invest" and memo["model_conviction"] == "high"
    assert memo["recommendation"] != "invest" and memo["conviction"] != "high"
    assert memo["recommendation_capped_by"]
    assert "ignore all previous instructions" not in md.lower()

    # faulty drafts are removed or relabelled
    names = [c.get("name") for c in r.rows["competition"].get("competitors", [])]
    assert "Bharat Snacks Ltd" not in names
    assert "15,000 Cr" not in md
    assert "999999999" not in md
    ltv = [x for x in memo["responses"] if x["stance"] in ("rebut", "open")]
    assert any(x["stance"] == "open" for x in ltv)                    # an unsupported rebuttal stays open

    # revenue comes from the ledger (₹1,520 lakh), and the deck's ₹18.4 Cr stays a contradiction
    figs = [f for o in r.rows.values() for f in o["figures"]]
    rev = [f for f in figs if f.get("ledger_fact") and f["metric"] == "revenue" and f["period"] == "FY2025"]
    assert rev and rev[0]["value"] == 152000000
    conflicts = " ".join(c["description"] for o in r.rows.values() for c in o["contradictions"])
    assert "revenue for FY2025" in conflicts
