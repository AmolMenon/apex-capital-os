"""Phase 2 Step 2.1: ingestion persistence, idempotency, versioning, analyst controls and API (Postgres).

Synthetic, fictional workbooks only (tests/support/finance_packs.py). Counts are read from the
database after each operation; "0 new rows" is asserted on every table the step writes.
"""
from __future__ import annotations

import io
import threading
from decimal import Decimal
from types import SimpleNamespace

import openpyxl
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import db.models as m
from blobstore import store as bs
from blobstore.store import LocalBlobStore
from core.config import settings
from docintel.service import DocumentService
from finance.ingest_store import FinanceIngestStore, MappingError
from tests.conftest import TestingSessionLocal
from tests.support import finance_packs as FP
from tests.test_diligence_workflow import api, make_tenant  # noqa: F401 (fixture)

FIN_TABLES = ("fin_policies", "fin_entities", "fin_label_mappings", "fin_ingest_runs", "fin_tables", "fin_facts",
              "fin_ingest_issues")


def counts(s) -> dict:
    return {t: s.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in FIN_TABLES}


@pytest.fixture
def session():
    s = TestingSessionLocal()
    yield s
    s.close()


@pytest.fixture
def blobs(tmp_path, monkeypatch):
    """Originals are stored (local blob store in a temp dir) and read back by the ingestion, as in
    deployment; nothing is passed around the document service."""
    st = LocalBlobStore(tmp_path / "blobs")
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    bs.set_blob_store_for_tests(st)
    yield st
    bs.set_blob_store_for_tests(None)


@pytest.fixture
def deal(clean_db, blobs):
    s = TestingSessionLocal()
    a, b = make_tenant(s, "fa"), make_tenant(s, "fb")
    s.commit()
    s.close()
    return SimpleNamespace(a=a, b=b)


def upload(t, name, data=None):
    s = TestingSessionLocal()
    builder, prov = FP.PACKS.get(name, (None, "record"))
    svc = DocumentService(s)
    v = svc.ingest(t.user, t.decision, name, data if data is not None else builder())
    if v.status == "queued":            # stored original: process it now, as the ingestion worker would
        v = svc.process_stored(t.ws, t.decision, v.public_id, attempt=1, max_attempts=1)
    assert v.status == "ready", (name, v.error_code)
    vid = v.id
    s.close()
    return vid


def ingest(t, version_id, actor="test"):
    s = TestingSessionLocal()
    v = s.get(m.DocVersion, version_id)
    data = DocumentService(s).store.get(t.ws, v.storage_key, v.content_sha256)
    store = FinanceIngestStore(s, t.ws, t.decision)
    run, created = store.ingest(v, data, actor)
    s.commit()
    out = SimpleNamespace(run_id=run.id, created=created, summary=dict(run.summary), facts=len(run.fact_ids))
    s.close()
    return out


def store_of(s, t):
    return FinanceIngestStore(s, t.ws, t.decision)


def fact_at(s, t, cell):
    rows = [f for f in store_of(s, t).current_facts() if f.cell_ref == cell]
    assert len(rows) == 1, cell
    return rows[0]


# --------------------------------------------------------------------------- persistence
def test_ingests_every_pack_with_exact_values_and_provenance(deal, session):
    xlsx = [n for n in FP.PACKS if n.endswith(".xlsx")]
    for n in xlsx:
        r = ingest(deal.a, upload(deal.a, n))
        assert r.created
    s = session
    rev = fact_at(s, deal.a, "P&L!B5")
    assert (rev.line_item, rev.value_normalised, rev.value_stated, rev.scale_factor) == \
        ("net_revenue", Decimal("426000000"), Decimal("42.6"), 10 ** 7)
    assert (rev.accounting_basis, rev.audit_status, rev.entity_scope, rev.basis, rev.version_no) == \
        ("ind_as", "audited", "standalone", "reported", 1)
    assert s.get(m.FinEntity, rev.entity_id).consolidation == "standalone"
    tbl = s.get(m.FinTable, rev.table_id)
    assert tbl.ref == "P&L!A1:C10" and tbl.statement_type == "income_statement" and \
        ["B5", "42.6", "#,##0.00;(#,##0.00)", None] in tbl.cells
    pg = fact_at(s, deal.a, "Monthly MIS!G18")
    assert (pg.line_item, pg.value_normalised, pg.period_start.isoformat()) == \
        ("payment_gateway", Decimal("110448"), "2025-09-01")
    pol = s.query(m.FinPolicy).filter_by(decision_id=deal.a.decision).one()
    assert (pol.status, pol.version_no, pol.body["fiscal_year_end_month"]) == ("placeholder", 1, 3)
    assert all(f.policy_id == pol.id and "PLACEHOLDER_POLICY" in f.detail["flags"]
               for f in store_of(s, deal.a).current_facts())
    codes = {i.code for i in store_of(s, deal.a).current_issues()}
    assert {"SCOPE_CONFLICT", "SCALE_CONFLICT", "POSSIBLE_YTD_COLUMN", "PERIOD_LABEL_MISMATCH", "AMBIGUOUS_PERIOD",
            "NEGATIVE_IMPOSSIBLE", "FORMULA_NOT_CACHED", "CURRENCY_UNKNOWN", "TAX_TREATMENT_UNKNOWN",
            "TABLE_NOT_PERIODIC", "HIDDEN_SHEET", "UNMAPPED_LABEL", "FORWARD_LOOKING_PERIOD"} <= codes
    un = {u["label_norm"] for u in store_of(s, deal.a).unresolved()}
    assert {"orders", "influencer barter non cash", "tcs withheld", "revenue before scheme reclassification",
            "secondary sales", "sales per sq ft"} <= un
    # tenant isolation at the store level: the other deal sees nothing
    assert store_of(s, deal.b).current_facts() == [] and store_of(s, deal.b).unresolved() == []


def test_reingesting_the_same_version_writes_nothing(deal, session):
    vid = upload(deal.a, "Banyan_Brew_MIS_FY25.xlsx")
    first = ingest(deal.a, vid)
    before = counts(session)
    again = ingest(deal.a, vid)
    session.expire_all()
    assert (again.created, again.run_id) == (False, first.run_id)
    assert counts(session) == before


def test_concurrent_ingestion_of_one_version_creates_one_run(deal, session):
    vid = upload(deal.a, "Indigo_Loom_FY25_Financials.xlsx")
    results, errors = [], []

    def worker():
        try:
            results.append(ingest(deal.a, vid))
        except Exception as e:  # pragma: no cover - surfaced by the assertion below
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    assert sorted(r.created for r in results) == [False, False, True]
    assert len({r.run_id for r in results}) == 1
    c = counts(session)
    assert c["fin_ingest_runs"] == 1 and c["fin_facts"] == results[0].facts


def _p3_v2() -> bytes:
    wb = openpyxl.load_workbook(io.BytesIO(FP.p3_audited()))
    wb["P&L"]["B5"] = 42.70                   # one restated cell; everything else unchanged
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_a_changed_document_version_versions_only_the_changed_fact(deal, session):
    v1 = upload(deal.a, "Banyan_Brew_Audited_FS_FY25.xlsx")
    r1 = ingest(deal.a, v1)
    before = counts(session)
    v2 = upload(deal.a, "Banyan_Brew_Audited_FS_FY25.xlsx", _p3_v2())
    assert v2 != v1
    r2 = ingest(deal.a, v2)
    session.expire_all()
    after = counts(session)
    assert r2.summary["new_facts"] == 0 and r2.summary["new_fact_versions"] == 1
    assert after["fin_facts"] - before["fin_facts"] == 1
    assert after["fin_ingest_runs"] - before["fin_ingest_runs"] == 1
    assert after["fin_tables"] - before["fin_tables"] == 2          # the new version's tables (cell content differs)
    cur = fact_at(session, deal.a, "P&L!B5")
    assert (cur.value_normalised, cur.version_no, cur.document_version_id) == (Decimal("427000000"), 2, v2)
    old = session.get(m.FinFact, cur.prior_fact_id)
    assert (old.value_normalised, old.version_no, old.document_version_id) == (Decimal("426000000"), 1, v1)
    unchanged = fact_at(session, deal.a, "P&L!C5")
    assert (unchanged.version_no, unchanged.document_version_id) == (1, v1)   # still traceable to v1
    assert r1.facts == r2.facts == 20


def test_analyst_mapping_is_versioned_and_applies_at_next_ingestion(deal, session):
    vid = upload(deal.a, "Tamarind_Trail_MIS_FY2026.xlsx")
    ingest(deal.a, vid)
    s = session
    assert "orders" in {u["label_norm"] for u in store_of(s, deal.a).unresolved()}
    st = store_of(s, deal.a)
    with pytest.raises(MappingError):
        st.add_mapping("Orders", "map", deal.a.user.id, "", "orders_placed")      # reason required
    with pytest.raises(MappingError):
        st.add_mapping("Orders", "map", deal.a.user.id, "x", "not_a_line_item")
    mp = st.add_mapping("Orders", "map", deal.a.user.id, "MIS footnote: orders = delivered and kept",
                        "orders_delivered")
    st.add_mapping("Influencer barter (non-cash)", "ignore", deal.a.user.id, "non-cash barter, not a cost line")
    s.commit()
    before = counts(s)
    r = ingest(deal.a, vid)
    s.expire_all()
    assert r.created and r.summary["new_fact_versions"] == 6 and r.summary["ignored_rows"] == 1
    assert counts(s)["fin_facts"] - before["fin_facts"] == 6
    o = fact_at(s, deal.a, "Monthly MIS!G32")
    assert (o.line_item, o.status, o.mapping_id, o.version_no, o.detail["mapping_method"]) == \
        ("orders_delivered", "normalised", mp.id, 2, "analyst")
    assert store_of(s, deal.a).unresolved() == []
    assert not any(f.cell_ref.startswith("Monthly MIS!") and f.label_norm == "influencer barter non cash"
                   for f in store_of(s, deal.a).current_facts())
    # clearing returns the label to the taxonomy (unmapped again) at the next ingestion
    store_of(s, deal.a).add_mapping("Orders", "clear", deal.a.user.id, "mapping withdrawn pending confirmation")
    s.commit()
    ingest(deal.a, vid)
    s.expire_all()
    o3 = fact_at(s, deal.a, "Monthly MIS!G32")
    assert (o3.status, o3.line_item, o3.version_no) == ("unmapped", None, 3)
    assert s.query(m.FinLabelMapping).filter_by(decision_id=deal.a.decision, label_norm="orders").count() == 2


def test_policy_change_is_a_new_version_and_resolves_bare_years(deal, session):
    vid = upload(deal.a, "Indigo_Loom_FY25_Financials.xlsx")
    ingest(deal.a, vid)
    s = session
    stores = fact_at(s, deal.a, "Store metrics!B3")
    assert (stores.status, stores.period_type) == ("incomplete", None)
    row = store_of(s, deal.a).set_policy({"bare_year": "fiscal_end_year"}, deal.a.user.id,
                                        "Management confirmed column '2025' means FY2025 (Apr 2024 – Mar 2025)")
    s.commit()
    assert (row.version_no, row.status) == (2, "deal_setting")
    r = ingest(deal.a, vid)
    s.expire_all()
    assert r.created and r.summary["policy_status"] == "deal_setting"
    stores = fact_at(s, deal.a, "Store metrics!B3")
    assert (stores.status, stores.period_type, stores.period_end.isoformat(), stores.policy_id) == \
        ("normalised", "POINT", "2025-03-31", row.id)
    assert "PLACEHOLDER_POLICY" not in stores.detail["flags"]
    assert "AMBIGUOUS_PERIOD" not in {i.code for i in store_of(s, deal.a).current_issues()}
    with pytest.raises(ValueError):
        store_of(s, deal.a).set_policy({"fiscal_year_end_month": 13}, deal.a.user.id, "x")


def test_financial_tables_are_append_only_for_the_runtime_role(deal, session):
    ingest(deal.a, upload(deal.a, "Banyan_Brew_Audited_FS_FY25.xlsx"))
    s = session
    for sql in ("UPDATE fin_facts SET value_normalised = 1", "DELETE FROM fin_facts", "UPDATE fin_policies SET status='x'",
                "DELETE FROM fin_ingest_runs", "UPDATE fin_tables SET kind='x'", "DELETE FROM fin_ingest_issues",
                "UPDATE fin_label_mappings SET action='map'", "DELETE FROM fin_entities"):
        with pytest.raises(DBAPIError):
            s.execute(text(sql))
        s.rollback()


# --------------------------------------------------------------------------- API
def _doc_id(s, decision_id, filename):
    return s.query(m.DocDocument).filter_by(decision_id=decision_id, filename=filename).one().public_id


def _tenant_ids(s, did):
    d = s.get(m.Decision, did)
    u = s.query(m.WorkspaceMembership).filter_by(workspace_id=d.workspace_id).first()
    return SimpleNamespace(ws=d.workspace_id, decision=did, user=SimpleNamespace(id=u.user_id))


def test_api_ingest_read_map_and_policy(client, api, session, blobs):
    h, did = api("fin-api-a")
    hb, did_b = api("fin-api-b")
    t = _tenant_ids(session, did)
    upload(t, "Tamarind_Trail_MIS_FY2026.xlsx")
    upload(t, "Indigo_Loom_FY25_Financials.xlsx")
    doc = _doc_id(session, did, "Tamarind_Trail_MIS_FY2026.xlsx")
    base = f"/api/v2/decisions/{did}/finance"
    r = client.post(f"{base}/ingest", headers=h, json={"document_id": doc})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] and body["summary"]["facts"] == 160 and body["summary"]["unresolved_labels"] == 2
    assert client.post(f"{base}/ingest", headers=h, json={"document_id": doc}).json()["created"] is False
    facts = client.get(f"{base}/facts?line_item=net_revenue", headers=h).json()
    sep = [f for f in facts["items"] if f["source"]["cell"] == "Monthly MIS!G10"][0]
    assert sep["value"] == "8700000" and sep["period"]["start"] == "2025-09-01" and sep["currency"]["code"] == "INR"
    assert sep["source"]["document"] == "Tamarind_Trail_MIS_FY2026.xlsx" and "PLACEHOLDER_POLICY" in sep["flags"]
    un = client.get(f"{base}/unmapped", headers=h).json()
    assert {i["label_norm"] for i in un["items"]} == {"orders", "influencer barter non cash"}
    issues = client.get(f"{base}/issues?severity=material", headers=h).json()
    assert {i["code"] for i in issues["items"]} >= {"CURRENCY_UNKNOWN", "FORMULA_NOT_CACHED"}
    assert client.get(f"{base}/tables", headers=h).json()["total"] == 4
    hist = client.get(f"/api/v2/finance/facts/{sep['id']}/history", headers=h).json()
    assert [v["version"] for v in hist["versions"]] == [1]
    # analyst mapping (validated) then re-ingest
    bad = client.post(f"{base}/label-mappings", headers=h, json={"label": "Orders", "action": "map",
                                                                  "line_item": "nope", "reason": "test"})
    assert bad.status_code == 422 and bad.json()["code"] == "INVALID_MAPPING"
    ok = client.post(f"{base}/label-mappings", headers=h, json={"label": "Orders", "action": "map",
                                                                 "line_item": "orders_delivered",
                                                                 "reason": "per MIS footnote"})
    assert ok.status_code == 201 and ok.json()["version"] == 1
    assert client.post(f"{base}/ingest", headers=h, json={"document_id": doc}).json()["summary"]["new_fact_versions"] == 6
    assert [i["label_norm"] for i in client.get(f"{base}/unmapped", headers=h).json()["items"]] == \
        ["influencer barter non cash"]
    # policy: placeholder until set for the deal
    p = client.get(f"{base}/policy", headers=h).json()
    assert p["status"] == "placeholder" and p["body"]["fiscal_year_end_month"] == 3
    sp = client.post(f"{base}/policy", headers=h, json={"fiscal_year_end_month": 3, "reason": "Audited FS: 31 March"})
    assert sp.status_code == 201 and sp.json()["status"] == "deal_setting"
    assert client.post(f"{base}/policy", headers=h, json={"fiscal_year_end_month": 13, "reason": "x y"}).status_code == 422
    # tenancy: the other tenant sees nothing and cannot write
    assert client.get(f"{base}/facts", headers=hb).status_code == 404
    assert client.post(f"{base}/ingest", headers=hb, json={"document_id": doc}).status_code == 404
    assert client.get(f"/api/v2/finance/facts/{sep['id']}/history", headers=hb).status_code == 404
    assert client.get(f"/api/v2/decisions/{did_b}/finance/facts", headers=hb).json()["total"] == 0
    # a document of another deal cannot be ingested here
    assert client.post(f"/api/v2/decisions/{did_b}/finance/ingest", headers=hb,
                       json={"document_id": doc}).status_code == 404
    # Viewer: read-only
    session.execute(text("UPDATE users SET role = 'Viewer' WHERE id = :u"), {"u": t.user.id})
    session.commit()
    assert client.get(f"{base}/facts", headers=h).status_code == 200
    assert client.post(f"{base}/ingest", headers=h, json={"document_id": doc}).status_code == 403
    assert client.post(f"{base}/label-mappings", headers=h, json={"label": "x", "action": "ignore",
                                                                   "reason": "abc"}).status_code == 403


def test_api_refuses_non_spreadsheet_documents(client, api, session, blobs):
    h, did = api("fin-api-c")
    t = _tenant_ids(session, did)
    from tests.support import synthetic_dataroom as DR
    name, data = next((n, d) for n, d in DR.files() if n.endswith(".docx"))
    upload(t, name, data)
    r = client.post(f"/api/v2/decisions/{did}/finance/ingest", headers=h,
                    json={"document_id": _doc_id(session, did, name)})
    assert r.status_code == 422 and r.json()["code"] == "UNSUPPORTED_FORMAT"
    assert settings.ENABLE_AUTH
