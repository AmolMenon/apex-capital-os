"""M10: the research pipeline end to end, mock collection only (no external network, no cost).

One deal goes through the whole path:

1. the synthetic data room is uploaded;
2. an offline research run registers third-party sources with provenance, quality and claims;
3. a web research run fetches analyst-listed pages from a loopback "web" (robots.txt, an error page, a slow-drip page
   cut by the total deadline, an external host refused);
4. the analyst rejects one source, with a reason;
5. a diligence run reads the data room, including research documents but not the rejected one;
6. an evidence-only IC report is composed from it.

Checked throughout: research is never a verified company fact, a rejected source drops out everywhere downstream,
failures are recorded instead of hidden, and nothing leaves the loopback interface.
"""
from __future__ import annotations

import pytest

from core.config import settings
from tests.support.ci_mock import MockServer, socket_guard
from tests.test_diligence_workflow import api, gateway, work  # noqa: F401  (fixtures)
from tests.test_finance_ingest_store import blobs, session  # noqa: F401  (fixtures)
from tests.test_research_governed import B, _research, _sources, _statements, _upload_dataroom, auth  # noqa: F401
from tests.test_ci_fetcher import _DripServer

PAGES = {
    "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private\n"),
    "/news/oat-snacks": ("text/html; charset=utf-8",
                         "<html><head><title>Oat snacks gain shelf space (synthetic news)</title></head><body>"
                         "<p>Synthetic Retail Weekly reports that oat-based snack bars gained shelf space in 2025."
                         "</p></body></html>"),
    "/private/pricing": ("text/html", "<html><body>not for crawlers</body></html>"),
}


def _web(srv):
    def handler(path):
        ctype, body = PAGES[path]
        return lambda req: (200, {"Content-Type": ctype}, body)
    for p in PAGES:
        srv.route(p, handler(p))
    srv.route("/broken", lambda req: (500, {"Content-Type": "text/plain"}, "synthetic failure"))


def test_research_flows_through_diligence_into_the_ic_report(client, api, auth, monkeypatch):  # noqa: F811
    h, did = api("rp-e2e")
    _upload_dataroom(client, h, did)

    # ---------------------------------------------------------------- 2. offline research (synthetic pack)
    run = _research(client, h, did)
    # the pack holds one unreadable item on purpose: the run is "partial" and the failure is registered
    assert run["status"] == "partial" and run["counts"] == {"stored": 9, "duplicates": 1, "failed": 1, "claims": 11}
    sources = _sources(client, h, did)
    stored = [s for s in sources if s["status"] == "stored"]
    assert stored and all(s["data_status"] == "synthetic" and s["quality"] and s["content_sha256"] for s in stored)
    assert all(s["provenance"] in ("third_party", "company_narrative") for s in stored)
    claims = _statements(did)
    assert claims and not [v for _, v in claims if v.verification == "verified"]          # never a verified fact
    assert {v.classification for _, v in claims} <= {"third_party_claim", "management_claim", "hypothesis"}

    # ---------------------------------------------------------------- 3. web research (loopback mock web)
    monkeypatch.setattr(settings, "CI_REQUEST_DEADLINE_SECONDS", 0.8)
    monkeypatch.setattr(settings, "CI_REQUEST_TIMEOUT_SECONDS", 2.0)
    with socket_guard() as attempts, MockServer() as srv, _DripServer("body") as drip:
        _web(srv)
        drip_host = f"127.0.0.1:{drip.port}"
        ext = client.post(f"{B}/decisions/{did}/research-runs", headers=h, json={
            "connector": "web_page", "query": {"urls": ["https://news.example/oat"], "allowlist": ["news.example"]}})
        assert ext.json()["status"] == "refused" and "live_collection_disabled" in ext.json()["error"]
        web = client.post(f"{B}/decisions/{did}/research-runs", headers=h, json={
            "connector": "web_page",
            "query": {"urls": [srv.base + "/news/oat-snacks", srv.base + "/broken",
                               f"http://{drip_host}/slow", srv.base + "/private/pricing"],
                      "allowlist": [srv.host, drip_host], "source_type": "news"}}).json()
    assert not attempts                                                                    # loopback only
    # the good page is stored; the error page, the slow page (cut at the deadline) and the robots-disallowed page are
    # each logged with their reason, and the run says it is partial
    assert web["status"] == "partial" and web["counts"] == {"stored": 1, "not_fetched": 3}, web
    note = " ".join(str(e.get("note")) for e in web["log"] if e.get("note"))
    assert "/broken: http_error" in note and "/slow: deadline_exceeded" in note
    assert "/private/pricing: not fetched (robots_disallow)" in note
    news = [s for s in _sources(client, h, did) if s.get("data_status") == "live"]
    assert len(news) == 1 and news[0]["provenance"] == "third_party" and news[0]["source_type"] == "news"
    assert news[0]["title"] == "Oat snacks gain shelf space (synthetic news)"

    # ---------------------------------------------------------------- 4. analyst rejects a source
    report = next(s for s in _sources(client, h, did) if s["source_type"] == "industry_report"
                  and s["status"] == "stored")
    r = client.post(f"{B}/research-sources/{report['id']}/review", headers=h,
                    json={"action": "rejected", "reason": "Synthetic: method not disclosed"})
    assert r.status_code == 201 and r.json()["document"]["excluded"] is True
    rejected_file = report["document"]["filename"]

    # ---------------------------------------------------------------- 5. diligence over the data room
    d = client.post(f"{B}/decisions/{did}/diligence-runs", headers=h, json={"playbook": "consumer"})
    assert d.status_code == 202, d.text
    gw, _ = gateway()
    work(gw)
    run_id = d.json()["id"]
    assert client.get(f"{B}/diligence-runs/{run_id}", headers=h).json()["status"] == "succeeded"
    used = set()
    for stage in ("intake", "market", "competition", "commercial", "financial", "risks", "memo"):
        out = client.get(f"{B}/diligence-runs/{run_id}/stages/{stage}", headers=h).json()
        used |= {s.get("filename") for s in (out.get("sources") or {}).values()}
    assert rejected_file not in used
    research_files = {s["document"]["filename"] for s in _sources(client, h, did)
                      if s["status"] == "stored" and s.get("document") and s["id"] != report["id"]}
    assert research_files & used, "no research document reached the diligence run"

    # ---------------------------------------------------------------- 6. IC report (evidence only)
    ic = client.post(f"{B}/decisions/{did}/ic-reports", headers=h, json={"generator": "evidence_only"})
    assert ic.status_code == 202, ic.text
    v = client.get(f"{B}/ic-reports/{ic.json()['id']}", headers=h).json()
    assert v["status"] == "complete" and len(v["sections"]) == 22
    md = client.get(f"{B}/ic-reports/{ic.json()['id']}/export?format=markdown", headers=h)
    assert md.status_code == 200, md.status_code
    docs = [ln for ln in md.text.splitlines() if rejected_file in ln]
    # listed in the document inventory, marked as excluded, and cited nowhere else
    assert docs and all("excluded by the analyst, not used in this report" in ln for ln in docs), docs
    # research figures are attributed, not presented as the company's verified facts
    assert v["recommendation"]["label"] != "INVEST"


@pytest.mark.parametrize("bad", [{"urls": []}, {"urls": ["ftp://127.0.0.1/x"], "allowlist": ["127.0.0.1"]}])
def test_bad_web_queries_are_refused_or_failed_with_a_reason(client, api, auth, bad):  # noqa: F811
    h, did = api(f"rp-bad-{len(bad.get('urls', []))}")
    with socket_guard() as attempts:
        r = client.post(f"{B}/decisions/{did}/research-runs", headers=h, json={"connector": "web_page", "query": bad})
    assert not attempts
    assert r.status_code in (201, 422)
    if r.status_code == 201:
        assert r.json()["status"] in ("failed", "refused") and r.json()["error"]


def test_an_excluded_workbook_contributes_no_figures_to_the_ic_report(client, api, auth, session, blobs):  # noqa: F811
    """Found by the M10 pipeline test: the IC pack read fin_facts directly and kept an excluded document's figures."""
    from tests import test_finance_ingest_store as FI

    h, did = api("rp-exclude-ic")
    name = "Tamarind_Trail_MIS_FY2026.xlsx"
    FI.upload(FI._tenant_ids(session, did), name)
    doc = FI._doc_id(session, did, name)
    assert client.post(f"{B}/decisions/{did}/finance/ingest", headers=h, json={"document_id": doc}).status_code == 200

    def figures():
        ic = client.post(f"{B}/decisions/{did}/ic-reports", headers=h, json={"generator": "evidence_only"}).json()
        md = client.get(f"{B}/ic-reports/{ic['id']}/export?format=markdown", headers=h).text
        import re
        return md, sorted(set(re.findall(r"\[F\d+\]", md)))     # financial-fact citations (this deal has one workbook)

    md, before = figures()
    assert before, "the workbook's figures should be cited before it is excluded"
    url = f"{B}/documents/{doc}/exclusion"
    assert client.post(url, headers=h, json={"excluded": True, "reason": "Synthetic: wrong entity"}).status_code == 201
    md, after = figures()
    assert after == []
    assert any(name in ln and "excluded by the analyst" in ln for ln in md.splitlines())
    assert client.post(url, headers=h, json={"excluded": False, "reason": "Synthetic: confirmed"}).status_code == 201
    assert len(figures()[1]) == len(before)
