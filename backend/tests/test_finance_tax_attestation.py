"""Analyst attestation of the tax treatment of revenue (Postgres, synthetic data only).

A workbook that does not say whether revenue includes GST leaves revenue `incomplete` (TAX_TREATMENT_UNKNOWN), so
growth and contribution margins are unavailable. An Analyst can attest, per document and with a reason, that revenue
is stated net of GST; the attestation is a versioned policy change, applies at the next ingestion, flags the facts
TAX_ATTESTED, never overrides a stated treatment, and can be withdrawn. Only "excl_gst" can be attested."""
import pytest

from db import models as m
from finance.policy import DEFAULT, NormalisationPolicy
from tests.conftest import TestingSessionLocal
from tests.support import synthetic_dataroom as DR
from tests.test_ci_api import team  # noqa: F401  (fixture)
from tests.test_fin_engine_api import _tenant
from tests.test_finance_ingest_store import blobs, upload  # noqa: F401  (fixture + helper)

B = "/api/v2"
WORKBOOK = "Brightleaf_financials_FY2024_FY2025.xlsx"


# ------------------------------------------------------------------ policy (pure)
def test_policy_without_attestations_keeps_its_hash():
    assert "tax_attestations" not in DEFAULT.body()
    assert NormalisationPolicy.from_body(DEFAULT.body()) == DEFAULT
    attested = NormalisationPolicy.from_body({**DEFAULT.body(), "tax_attestations": {"doc-1": "excl_gst"}})
    assert attested.attested_tax("doc-1") == "excl_gst" and attested.attested_tax("doc-2") is None
    assert attested.body()["tax_attestations"] == {"doc-1": "excl_gst"} and attested.sha256() != DEFAULT.sha256()
    withdrawn = NormalisationPolicy.from_body({**attested.body(), "tax_attestations": {}})
    assert withdrawn.sha256() == DEFAULT.sha256()


@pytest.mark.parametrize("treatment", ["incl_gst", "unknown", "", None])
def test_only_net_of_gst_can_be_attested(treatment):
    with pytest.raises(ValueError):
        NormalisationPolicy(tax_attestations=(("doc-1", treatment),))


# ------------------------------------------------------------------ API
def _deal(client, h):
    r = client.post(f"{B}/deals", headers=h, json={"company_name": "Brightleaf Oat Co. (synthetic)"})
    assert r.status_code == 201, r.text
    return r.json()["decision_id"]


def _upload_workbook(client, h, did):
    """Stored original, processed as the ingestion worker would (helper shared with the finance tests)."""
    vid = upload(_tenant(client, h, did), WORKBOOK, dict(DR.files())[WORKBOOK])
    s = TestingSessionLocal()
    doc = s.get(m.DocDocument, s.get(m.DocVersion, vid).document_id).public_id
    s.close()
    return doc


def _revenue(client, h, did):
    items = client.get(f"{B}/decisions/{did}/finance/facts?limit=500", headers=h).json()["items"]
    return {f["period"]["label"]: f for f in items if f["line_item"] == "net_revenue"}


def _calc(run, metric, period=None):
    return next(c for sec in run["sections"].values() for c in sec
                if c["metric"] == metric and (period is None or c["period"] == period))


def _attest(client, h, did, doc, treatment="excl_gst", reason="Management accounts are stated net of GST"):
    return client.post(f"{B}/decisions/{did}/finance/policy", headers=h,
                       json={"tax_attestation": {"document_id": doc, "treatment": treatment}, "reason": reason})


def test_attestation_unblocks_revenue_metrics_and_can_be_withdrawn(client, team, blobs):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    doc = _upload_workbook(client, H["Analyst"], did)
    ingest = lambda: client.post(f"{B}/decisions/{did}/finance/ingest", headers=H["Analyst"],  # noqa: E731
                                 json={"document_id": doc})
    assert ingest().status_code in (200, 201)

    # Before: the workbook does not state GST treatment, so revenue is incomplete and the metrics are unavailable.
    rev = _revenue(client, H["Analyst"], did)
    assert {f["status"] for f in rev.values()} == {"incomplete"} and "tax_treatment" in rev["FY2025"]["missing"]
    run = client.post(f"{B}/decisions/{did}/financial-analysis/run", headers=H["Analyst"]).json()
    assert _calc(run, "net_revenue_growth")["value"] is None
    assert _calc(run, "cm1", "FY2025")["value"] is None

    # Role policy and scoping: a Viewer cannot attest; a document of another deal, or an unknown one, is not found.
    assert _attest(client, H["Viewer"], did, doc).status_code == 403
    other = _deal(client, H["Analyst"])
    assert _attest(client, H["Analyst"], other, doc).status_code == 404
    assert _attest(client, H["Analyst"], did, "00000000-0000-0000-0000-000000000000").status_code == 404
    assert _attest(client, H["Analyst"], did, doc, treatment="incl_gst").status_code == 422
    assert _attest(client, H["Analyst"], did, doc, reason="").status_code == 422

    # Attest: a new policy version with the reason; the deal settings are not thereby confirmed.
    r = _attest(client, H["Analyst"], did, doc)
    assert r.status_code == 201, r.text
    assert r.json()["body"]["tax_attestations"] == {doc: "excl_gst"} and r.json()["status"] == "placeholder"
    pol = client.get(f"{B}/decisions/{did}/finance/policy", headers=H["Viewer"]).json()
    assert pol["body"]["tax_attestations"] == {doc: "excl_gst"}
    assert _revenue(client, H["Analyst"], did)["FY2025"]["status"] == "incomplete"   # applies at the next ingestion

    # Re-ingest: revenue is normalised and flagged as attested; growth and CM1 are computed from the workbook.
    assert ingest().status_code in (200, 201)
    rev = _revenue(client, H["Analyst"], did)
    assert {f["status"] for f in rev.values()} == {"normalised"}
    assert all(f["tax_treatment"] == "excl_gst" and "TAX_ATTESTED" in f["flags"] for f in rev.values())
    assert rev["FY2025"]["value"] == "3600000" and rev["FY2025"]["source"]["cell"] == "P&L!C2"
    run = client.post(f"{B}/decisions/{did}/financial-analysis/run", headers=H["Analyst"]).json()
    assert _calc(run, "net_revenue_growth")["value"]["FY2025"].startswith("1.4")   # 3,600,000 / 1,500,000 - 1
    assert _calc(run, "cm1", "FY2025")["value"] == "1620000"               # 3,600,000 - 1,980,000
    assert _calc(run, "runway_months")["value"] is None                     # still no cash data: never invented

    # Withdraw: the next ingestion makes revenue incomplete again.
    r = _attest(client, H["Analyst"], did, doc, treatment=None, reason="Withdrawn pending GST confirmation")
    assert r.status_code == 201 and "tax_attestations" not in r.json()["body"]
    assert ingest().status_code in (200, 201)
    assert {f["status"] for f in _revenue(client, H["Analyst"], did).values()} == {"incomplete"}


# ------------------------------------------------------------------ net revenue stated including GST (pure)
def _workbook(revenue_label):
    import io

    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "P&L"
    for row in (["USD", "FY2024", "FY2025"], [revenue_label, 1500000, 3600000], ["Gross sales (incl. GST)", 1800000, 4300000],
                ["COGS", 900000, 1980000]):
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("label, status, missing", [
    ("Net revenue (incl. GST)", "incomplete", "net_of_gst"),     # net revenue cannot include GST: held back
    ("Net revenue (excl. GST)", "normalised", None),
])
def test_net_revenue_stated_including_gst_is_not_used_as_net_revenue(label, status, missing):
    from finance import ingest
    from finance import normalise as NZ

    r = ingest.run(_workbook(label), "xlsx", NZ.DocContext("wb", "wb.xlsx", "record"), policy_status="placeholder")
    rev = [f for f in r.facts if f.line_item == "net_revenue"]
    assert rev and {f.status for f in rev} == {status}
    if missing:
        assert all(missing in f.missing for f in rev)
        assert "NET_REVENUE_INCLUDES_GST" in {i.code for i in r.issues}
    gross = [f for f in r.facts if f.line_item == "gross_sales"]
    assert gross and all(f.tax_treatment == "incl_gst" and "net_of_gst" not in f.missing for f in gross)
