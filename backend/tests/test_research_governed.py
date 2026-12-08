"""M5: governed research tools. Offline connector and synthetic data only; the live web connector is exercised against
a loopback server and against an external host (which it must refuse). No external network access, no cost.

- Every collected source is registered with provenance, quality (and why), retrieval time, content hash, staleness and
  data status; collection is logged page by page; duplicates and unreadable items are recorded as such.
- A third-party source never becomes a verified company fact: research claims are management claims (the company's
  own website), third-party claims (everything else) or hypotheses (quote not found in the source).
- A research figure that contradicts a company record is linked as a contradiction and disputed.
- Rejecting a source excludes its document from search, finance and later diligence runs, and rejects its claims;
  reopening restores both.
- Budgets and the deal's research cap are enforced before anything is collected; connectors that are not implemented
  are refused, never simulated.
"""
from datetime import datetime

import pytest

import db.models as m
from core.config import settings
from research import connectors as K
from research import quality as Q
from tests.conftest import TestingSessionLocal
from tests.support import synthetic_dataroom as DR
from tests import test_finance_ingest_store as FI
from tests.support.ci_mock import MockServer, socket_guard
from tests.test_finance_ingest_store import blobs, session  # noqa: F401  (fixtures)
from tests.test_diligence_m3_evidence import PROV
from tests.test_diligence_workflow import api, gateway, work  # noqa: F401  (fixtures)

B = "/api/v2"
FIX = {"fixture": "brightleaf_synthetic"}


@pytest.fixture
def auth(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)


def _research(client, h, did, **body):
    r = client.post(f"{B}/decisions/{did}/research-runs", headers=h,
                    json={"connector": "offline_fixture", "query": FIX, "max_items": 20, **body})
    assert r.status_code == 201, r.text
    return r.json()


def _sources(client, h, did):
    return client.get(f"{B}/decisions/{did}/research-sources", headers=h).json()["items"]


def _statements(did):
    s = TestingSessionLocal()
    try:
        out = []
        for st in s.query(m.EvStatement).filter_by(decision_id=did).all():
            v = (s.query(m.EvStatementVersion).filter_by(statement_id=st.id)
                 .order_by(m.EvStatementVersion.version_no.desc()).first())
            if v is not None and (v.attributes or {}).get("research_source"):
                out.append((st, v))
        return out
    finally:
        s.close()


def _upload_dataroom(client, h, did):
    for fname, data in DR.files():
        prov = next((v for k, v in PROV.items() if k in fname), "company_narrative")
        r = client.post(f"{B}/decisions/{did}/documents", headers=h, files={"file": (fname, data)},
                        data={"provenance": prov})
        assert r.status_code == 201, r.text


def _diligence(client, h, did):
    r = client.post(f"{B}/decisions/{did}/diligence-runs", headers=h, json={"playbook": "consumer"})
    assert r.status_code == 202, r.text
    gw, _ = gateway()
    work(gw)
    run_id = r.json()["id"]
    assert client.get(f"{B}/diligence-runs/{run_id}", headers=h).json()["status"] == "succeeded"
    return run_id


# ------------------------------------------------------------------ pure rules
@pytest.mark.unit
def test_canonical_url_strips_tracking_fragment_and_www():
    assert K.canonical_url("HTTPS://www.Brightleaf-Oat.example/about/?utm_source=x&b=2&a=1#team") == \
        "https://brightleaf-oat.example/about?a=1&b=2"
    assert K.canonical_url("not a url") is None and K.canonical_url(None) is None


@pytest.mark.unit
def test_provenance_quality_and_staleness_rules():
    assert Q.provenance("company_website") == Q.provenance("product_catalogue") == "company_narrative"
    for t in ("news", "industry_report", "regulatory", "competitor_website", "founder_profile", "reddit"):
        assert Q.provenance(t) == "third_party"
    d = datetime(2026, 1, 1)
    assert Q.quality("regulatory", publisher="Registry", published_at=d, url="https://r.example")[0] == "high"
    q, basis = Q.quality("regulatory", publisher=None, published_at=None, url="https://r.example")
    assert q == "low" and "publisher unknown" in basis and "date unknown" in basis
    assert Q.quality("company_website", publisher="Co", published_at=d, url="https://c.example")[0] == "low"
    now = datetime(2026, 12, 8)
    assert Q.is_stale(datetime(2019, 4, 2), 365, now) and not Q.is_stale(datetime(2026, 3, 12), 365, now)
    assert Q.is_stale(None, 365, now)       # an undated source cannot show it is current


@pytest.mark.unit
def test_the_catalogue_is_honest_about_what_runs():
    st = {c["key"]: c["status"] for c in K.CATALOG}
    assert st["offline_fixture"] == st["web_page"] == "implemented"
    assert st["consumer_intel"] == "delegated"
    assert {st[k] for k in ("news_api", "industry_reports", "regulatory_registry", "founder_registry")} == \
        {"not_implemented"}
    for key in ("news_api", "consumer_intel"):
        with pytest.raises(K.ConnectorError):
            K.connector(key)


@pytest.mark.unit
def test_synthetic_packs_are_refused_outside_development(monkeypatch):
    assert isinstance(K.connector("offline_fixture"), K.OfflineFixtureConnector)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(K.ConnectorError) as e:
        K.connector("offline_fixture")
    assert e.value.code == "development_only"


# ------------------------------------------------------------------ runs through the API
def test_an_offline_run_registers_sources_with_provenance_quality_and_a_log(client, api, auth):  # noqa: F811
    h, did = api("rs-run")
    run = _research(client, h, did)
    assert run["status"] == "partial" and run["mode"] == "offline" and run["cost_usd"] == "0.0000"
    assert run["counts"] == {"stored": 9, "duplicates": 1, "failed": 1, "claims": 11}
    pages = [e for e in run["log"] if e["event"] == "page"]
    assert [p["page"] for p in pages] == [1, 2, 3] and pages[-1]["next_cursor"] is None
    allsrc = _sources(client, h, did)
    srcs = {(s["source_type"], s["title"]): s for s in allsrc if s["status"] != "duplicate"}
    site = srcs[("company_website", "About Brightleaf (synthetic)")]
    stored = [s for s in allsrc if s["status"] == "stored"]
    assert len(stored) == 9 and all(s["data_status"] == "synthetic" and s["retrieved_at"] and
                                    len(s["content_sha256"]) == 64 and s["document"] for s in stored)
    reg = srcs[("regulatory", "Entity record: Brightleaf Oat Co. (synthetic)")]
    assert reg["provenance"] == "third_party" and reg["quality"] == "high"
    rumour = srcs[("news", "Rumour roundup (synthetic)")]
    assert rumour["quality"] == "low" and "publisher unknown" in rumour["quality_basis"] and rumour["stale"]
    assert srcs[("news", "Oatful raises seed round (synthetic)")]["stale"]
    # the second copy of the about page (www., trailing slash, no tracking) is a duplicate, not a new document
    dups = [s for s in allsrc if s["status"] == "duplicate"]
    assert len(dups) == 1 and dups[0]["duplicate_of"] in {s["id"] for s in stored if s["source_type"] ==
                                                          "company_website"}
    assert site["provenance"] == "company_narrative" and site["quality"] == "low"
    failed = [s for s in allsrc if s["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["error"] == "empty_content" and failed[0]["document"] is None
    # each stored source is a data-room document carrying its provenance
    docs = {d["filename"]: d for d in client.get(f"{B}/decisions/{did}/documents", headers=h).json()["items"]}
    for s in stored:
        assert docs[s["document"]["filename"]]["provenance"] == s["provenance"]
    # the run view lists its sources
    view = client.get(f"{B}/research-runs/{run['id']}", headers=h).json()
    assert len(view["sources"]) == 11


def test_research_claims_are_never_verified_company_facts(client, api, auth):  # noqa: F811
    h, did = api("rs-claims")
    _research(client, h, did)
    rows = _statements(did)
    assert len(rows) == 11
    by_type = {}
    for st, v in rows:
        by_type.setdefault(v.attributes["source_type"], []).append(v)
    assert {v.classification for _, v in rows} <= {"management_claim", "third_party_claim", "hypothesis"}
    assert {v.classification for v in by_type["company_website"]} == {"management_claim"}
    assert {v.classification for v in by_type["regulatory"] + by_type["industry_report"]} == {"third_party_claim"}
    # a claim whose quote is not in the source is a hypothesis and stays unverified
    hyp = [v for _, v in rows if v.classification == "hypothesis"]
    assert len(hyp) == 1 and hyp[0].verification == "unverified" and hyp[0].attributes["quote_found"] is False
    quoted = [v for _, v in rows if v.attributes["quote_found"]]
    assert quoted and all(v.verification == "source_verified" for v in quoted)
    stale = [v for _, v in rows if v.attributes["stale"]]
    assert any("2019" in v.text for v in stale)


def test_a_repeated_run_records_duplicates_and_ingests_nothing_new(client, api, auth):  # noqa: F811
    h, did = api("rs-dedupe")
    _research(client, h, did)
    n_docs = len(client.get(f"{B}/decisions/{did}/documents", headers=h).json()["items"])
    again = _research(client, h, did)
    assert again["counts"] == {"duplicates": 10, "failed": 1}
    assert len(client.get(f"{B}/decisions/{did}/documents", headers=h).json()["items"]) == n_docs
    assert len(_statements(did)) == 11


def test_a_research_figure_that_contradicts_a_record_is_disputed(client, api, auth):  # noqa: F811
    h, did = api("rs-conflict")
    _upload_dataroom(client, h, did)
    _diligence(client, h, did)
    _research(client, h, did, max_items=3)          # the about page, the catalogue and the news report
    news = next(s for s in _sources(client, h, did) if s["source_type"] == "news")
    conf = news["conflicts"]
    assert conf and all(c["metric"] == "revenue" and c["period"] == "FY2025" for c in conf)
    rec = [c for c in conf if c["other_classification"] == "verified_fact"]
    assert rec and rec[0]["other_value"] == "3600000" and rec[0]["value"] == "3900000"
    assert rec[0]["research_claim_disputed"] is True
    rev = [v for _, v in _statements(did) if v.attributes["source_type"] == "news" and v.value_num is not None]
    assert rev and rev[0].verification == "disputed"
    # the about page's 62,000 active customers also contradicts the workbook's 58,000
    site = next(s for s in _sources(client, h, did) if s["source_type"] == "company_website")
    assert [c["other_value"] for c in site["conflicts"] if c["other_classification"] == "verified_fact"] == ["58000"]
    run = client.get(f"{B}/decisions/{did}/research-runs", headers=h).json()["items"][0]
    assert run["counts"]["conflicts"] == len(conf) + len(site["conflicts"])


def test_a_rejected_source_is_not_used_by_later_runs_and_can_be_reopened(client, api, auth):  # noqa: F811
    h, did = api("rs-reject")
    _upload_dataroom(client, h, did)
    _research(client, h, did)
    report = next(s for s in _sources(client, h, did) if s["source_type"] == "industry_report")
    search = lambda: {r.get("filename") for r in client.post(  # noqa: E731
        f"{B}/decisions/{did}/search", headers=h, json={"query": "oat-based snacks retail sales", "mode": "keyword",
                                                        "k": 20}).json()["items"]}
    assert report["document"]["filename"] in search()
    r = client.post(f"{B}/research-sources/{report['id']}/review", headers=h, json={"action": "rejected",
                                                                                    "reason": "Synthetic: method unclear"})
    assert r.status_code == 201, r.text
    view = r.json()
    assert view["review"]["action"] == "rejected" and view["document"]["excluded"] is True
    assert report["document"]["filename"] not in search()
    claims = [v for _, v in _statements(did) if v.attributes["research_source"] == report["id"]]
    assert claims and all(v.verification == "rejected" for v in claims)
    # the next diligence run does not see the rejected document
    run_id = _diligence(client, h, did)
    for stage in ("intake", "market", "commercial"):
        out = client.get(f"{B}/diligence-runs/{run_id}/stages/{stage}", headers=h).json()
        assert report["document"]["filename"] not in {s.get("filename") for s in (out.get("sources") or {}).values()}
    # reopening restores the document and resets the claims to unverified (not verified)
    r = client.post(f"{B}/research-sources/{report['id']}/review", headers=h,
                    json={"action": "reopened", "reason": "Synthetic: method note received"})
    assert r.status_code == 201 and r.json()["document"]["excluded"] is False
    assert report["document"]["filename"] in search()
    claims = [v for _, v in _statements(did) if v.attributes["research_source"] == report["id"]]
    assert all(v.verification == "unverified" for v in claims)
    # accepting a source does not verify its claims
    r = client.post(f"{B}/research-sources/{report['id']}/review", headers=h,
                    json={"action": "accepted", "reason": "Synthetic: reviewed method"})
    assert r.status_code == 201
    claims = [v for _, v in _statements(did) if v.attributes["research_source"] == report["id"]]
    assert all(v.verification == "unverified" and v.classification == "third_party_claim" for v in claims)
    # reviews need a reason; duplicates cannot be reviewed
    assert client.post(f"{B}/research-sources/{report['id']}/review", headers=h,
                       json={"action": "rejected", "reason": ""}).status_code == 422
    dup = next(s for s in _sources(client, h, did) if s["status"] == "duplicate")
    assert client.post(f"{B}/research-sources/{dup['id']}/review", headers=h,
                       json={"action": "rejected", "reason": "Synthetic duplicate"}).status_code == 409


def test_budgets_and_the_deal_cap_are_enforced_before_collection(client, api, auth, monkeypatch):  # noqa: F811
    h, did = api("rs-budget")
    assert client.post(f"{B}/decisions/{did}/research-runs", headers=h,
                       json={"connector": "offline_fixture", "query": {"fixture": "../etc"}}).json()["status"] == \
        "failed"
    over = _research(client, h, did, budget_usd=settings.RESEARCH_MAX_RUN_USD + 1)
    assert over["status"] == "refused" and over["error"].startswith("budget_exceeded")
    monkeypatch.setitem(K.BY_KEY["offline_fixture"], "cost_per_item_usd", 0.5)
    worst = _research(client, h, did, max_items=10, budget_usd=1.0)
    assert worst["status"] == "refused" and "worst-case cost 5.0 USD" in worst["error"]
    monkeypatch.setitem(K.BY_KEY["offline_fixture"], "cost_per_item_usd", 0.01)
    monkeypatch.setattr(settings, "RESEARCH_MAX_DEAL_USD", 0.05)
    cap = _research(client, h, did, max_items=10, budget_usd=1.0)
    assert cap["status"] == "refused" and "spending cap" in cap["error"]
    assert _sources(client, h, did) == []
    assert client.post(f"{B}/decisions/{did}/research-runs", headers=h,
                       json={"connector": "news_api", "query": {}}).status_code == 409
    assert client.post(f"{B}/decisions/{did}/research-runs", headers=h,
                       json={"connector": "nope", "query": {}}).status_code == 422


def test_the_web_connector_refuses_external_hosts_and_reads_an_allowlisted_loopback_page(client, api, auth):  # noqa: F811
    h, did = api("rs-web")
    with socket_guard() as attempts, MockServer() as srv:
        srv.route("/robots.txt", lambda req: (200, {"Content-Type": "text/plain"}, "User-agent: *\nAllow: /\n"))
        srv.route("/about", lambda req: (200, {"Content-Type": "text/html; charset=utf-8"},
                                         "<html><head><title>Zentora about (synthetic)</title></head><body>"
                                         "<p>Zentora makes synthetic crunch bars.</p><script>x()</script></body></html>"))
        ext = client.post(f"{B}/decisions/{did}/research-runs", headers=h, json={
            "connector": "web_page", "query": {"urls": ["https://brightleaf-oat.example/about"],
                                               "allowlist": ["brightleaf-oat.example"]}}).json()
        assert ext["status"] == "refused" and "live_collection_disabled" in ext["error"]
        ok = client.post(f"{B}/decisions/{did}/research-runs", headers=h, json={
            "connector": "web_page", "query": {"urls": [srv.base + "/about"], "allowlist": [srv.host],
                                               "source_type": "company_website"}}).json()
        assert ok["status"] == "succeeded" and ok["mode"] == "live", ok
    assert not attempts
    src = _sources(client, h, did)
    assert len(src) == 1 and src[0]["data_status"] == "live" and src[0]["provenance"] == "company_narrative"
    assert src[0]["title"] == "Zentora about (synthetic)"


def test_roles_and_tenancy(client, api, auth):  # noqa: F811
    h, did = api("rs-tenant-a")
    hb, _ = api("rs-tenant-b")
    run = _research(client, h, did, max_items=2)
    assert client.get(f"{B}/research-runs/{run['id']}", headers=hb).status_code == 404
    assert client.get(f"{B}/decisions/{did}/research-sources", headers=hb).status_code == 404
    sid = _sources(client, h, did)[0]["id"]
    assert client.post(f"{B}/research-sources/{sid}/review", headers=hb,
                       json={"action": "rejected", "reason": "not my deal"}).status_code == 404
    assert client.post(f"{B}/decisions/{did}/research-runs", headers=hb,
                       json={"connector": "offline_fixture", "query": FIX}).status_code == 404


def test_document_exclusion_endpoint(client, api, auth):  # noqa: F811
    h, did = api("rs-exclude")
    _upload_dataroom(client, h, did)
    docs = client.get(f"{B}/decisions/{did}/documents", headers=h).json()["items"]
    deck = next(d for d in docs if "pitch_deck" in d["filename"])
    assert deck["exclusion"] is None
    url = f"{B}/documents/{deck['document_id']}/exclusion"
    assert client.post(url, headers=h, json={"excluded": True, "reason": ""}).status_code == 422
    r = client.post(url, headers=h, json={"excluded": True, "reason": "Synthetic: superseded deck"})
    assert r.status_code == 201 and r.json()["exclusion"]["excluded"] is True
    assert client.post(url, headers=h, json={"excluded": True, "reason": "again please"}).status_code == 409
    hits = client.post(f"{B}/decisions/{did}/search", headers=h,
                       json={"query": "Series A pre-money valuation", "mode": "keyword"}).json()["items"]
    assert deck["filename"] not in {x.get("filename") for x in hits}
    assert client.post(url, headers=h, json={"excluded": False, "reason": "Synthetic: restored"}).status_code == 201
    hits = client.post(f"{B}/decisions/{did}/search", headers=h,
                       json={"query": "Series A pre-money valuation", "mode": "keyword"}).json()["items"]
    assert deck["filename"] in {x.get("filename") for x in hits}


def test_an_excluded_workbook_drops_out_of_the_finance_facts(client, api, auth, session, blobs):  # noqa: F811
    h, did = api("rs-exclude-fin")
    FI.upload(FI._tenant_ids(session, did), "Tamarind_Trail_MIS_FY2026.xlsx")
    doc = FI._doc_id(session, did, "Tamarind_Trail_MIS_FY2026.xlsx")
    base = f"{B}/decisions/{did}/finance"
    assert client.post(f"{base}/ingest", headers=h, json={"document_id": doc}).status_code == 200
    total = client.get(f"{base}/facts", headers=h).json()["total"]
    assert total > 0
    url = f"{B}/documents/{doc}/exclusion"
    assert client.post(url, headers=h, json={"excluded": True, "reason": "Synthetic: wrong entity"}).status_code == 201
    assert client.get(f"{base}/facts", headers=h).json()["total"] == 0
    assert client.post(url, headers=h, json={"excluded": False, "reason": "Synthetic: confirmed"}).status_code == 201
    assert client.get(f"{base}/facts", headers=h).json()["total"] == total


def test_claims_of_sources_ingested_later_are_recorded_when_ingestion_finishes(client, api, auth, blobs):  # noqa: F811
    """With stored originals (as deployed) documents are ingested by the worker after collection: the claims wait
    and are recorded by the ingestion job, not lost and not recorded against an unready document."""
    h, did = api("rs-async")
    run = _research(client, h, did, max_items=4)
    assert run["counts"]["stored"] == 4 and run["counts"]["claims_pending"] == 6 and "claims" not in run["counts"]
    assert _statements(did) == []
    gw, _ = gateway()
    work(gw, limit=20)
    srcs = [s for s in _sources(client, h, did) if s["status"] == "stored"]
    assert all(s["claims_pending"] == 0 for s in srcs) and sum(s["claims"] for s in srcs) == 6
    rows = _statements(did)
    assert len(rows) == 6 and all(v.verification == "source_verified" for _, v in rows)
