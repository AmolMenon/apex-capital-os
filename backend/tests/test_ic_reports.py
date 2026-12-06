"""IC report generator: evidence pack, 16 sections, citations, recommendation rules, LLM validation, failures,
section regeneration, edits, versions, exports and API.

Uses the synthetic Brightleaf data room and a completed rule-based diligence run (tests.test_diligence_workflow
`completed`), plus a mock consumer-discovery run. LLM mode uses a fake gateway (no live model call).
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

import db.models as m
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery.apify_api import ApifyApi
from consumer_intel.discovery.mock_apify import FakeApifyTransport, synthetic_scenario
from reports.ic import compose as C
from reports.ic import pack as P
from reports.ic import service as S
from reports.ic.sections import ORDER, SECTIONS
from tests.conftest import TestingSessionLocal
from tests.test_diligence_workflow import api, completed, deal, gateway, start, work  # noqa: F401 (fixtures)

_SESSIONS: list = []


def _s():
    s = TestingSessionLocal()
    _SESSIONS.append(s)
    return s


@pytest.fixture(autouse=True)
def _close():
    yield
    while _SESSIONS:
        _SESSIONS.pop().close()


def _consumer(t):
    s = _s()
    inp = {"brand": "Brightleaf Oat Co", "products": ["Oat Milk"], "competitors": ["Competitor Alpha Oats"],
           "website": "https://www.brightleafoats.example", "category": "food", "geography": "IN"}
    run = OR.create_run(s, t.user.id, t.ws, t.decision, inp, "mock")
    api_ = ApifyApi("k", transport=FakeApifyTransport(synthetic_scenario(inp["brand"], inp["products"], inp["competitors"],
                                                                          inp["website"]), token="k"), sleep=lambda x: None)
    return OR.execute(s, run.public_id, lambda r: api_, poll_s=0)


@pytest.fixture
def ready(completed):
    a = completed.deal.a
    _consumer(a)
    return a


class FakeGateway:
    """Drafts one block per subsection citing its first item, reusing that item's text (no new numbers).
    Optional faults: a section that raises, an unknown citation, a stray number."""

    def __init__(self, fail_sections=(), bad_cite=False, stray_number=False):
        self.fail, self.bad_cite, self.stray, self.calls = set(fail_sections), bad_cite, stray_number, []

    def generate(self, req):
        p = json.loads(req.prompt)
        key = req.metadata["section"]
        self.calls.append(key)
        if key in self.fail:
            raise RuntimeError("provider timeout")
        blocks = []
        for sub in p["subsections"]:
            if sub["items"]:
                it = sub["items"][0]
                blocks.append({"subsection": sub["title"], "text": f"Analysis: {it['text'][:200]}",
                               "classification": it["classification"], "citations": [it["id"]]})
            else:
                blocks.append({"subsection": sub["title"], "text": f"{sub['title']} is not evidenced.",
                               "classification": "unavailable", "citations": []})
        if self.bad_cite:
            blocks.append({"subsection": "x", "text": "Claim with invented source.", "classification": "verified_fact",
                           "citations": ["E99999"]})
        if self.stray:
            blocks.append({"subsection": "x", "text": "Revenue grew 987654 percent.", "classification": "verified_fact",
                           "citations": [p["subsections"][0]["items"][0]["id"]] if p["subsections"][0]["items"] else []})
        return SimpleNamespace(data={"blocks": blocks}, model="fake-model", provider="fake")


# =========================================================================== unit: recommendation rules
@pytest.mark.unit
def test_recommendation_rules_only_lower_and_explain():
    base = {"items": [], "consumer": None, "memo": None}
    assert C.recommendation(base)["label"] == "FURTHER DILIGENCE REQUIRED"
    memo = {"recommendation": "invest", "capped_by": [], "conditions": ["board seat"]}
    r = C.recommendation({**base, "memo": memo})
    assert r["category"] == "further_diligence" and any("financial" in x for x in r["reasons"])
    fin = [{"kind": "metric", "value": "0.5", "origin": "evidence_store"}]
    assert C.recommendation({**base, "memo": memo, "items": fin})["category"] == "invest"
    gap = {"kind": "gap", "origin": "evidence_store", "attributes": {"blocking": True}}
    assert C.recommendation({**base, "memo": memo, "items": fin + [gap]})["category"] == "further_diligence"
    assert C.recommendation({**base, "memo": {"recommendation": "pass"}, "items": fin + [gap]})["category"] == "pass"
    syn = C.recommendation({**base, "memo": memo, "items": fin, "consumer": {"data_status": "synthetic"}})
    assert any("SYNTHETIC" in x for x in syn["reasons"])


# =========================================================================== evidence-only report
def test_evidence_only_report_has_every_section_cited_and_honest_gaps(ready):
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "evidence_only")
    S.run_all(s, r)
    assert r.status == "complete"
    pack = r.pack
    assert pack["counts"]["evidence_store"] > 0 and pack["counts"]["consumer"] > 0
    md = S.markdown(s, r)
    for sec in SECTIONS:
        assert f"## {sec.number}. {sec.title}" in md
    assert "## 16. Appendices" in md and "### A. Source register" in md
    ids = {i["id"] for i in pack["items"]}
    cited = set(re.findall(r"\[([EFCQ]\d+)\]", md))
    assert cited and cited <= ids                              # every citation resolves
    assert "**Unavailable.**" in md                             # gaps are shown, not filled
    assert r.recommendation_basis["label"] in md
    assert r.recommendation == pack["memo"]["recommendation"] or r.recommendation == "further_diligence"
    assert "SYNTHETIC" in md                                    # consumer data status surfaced
    assert re.search(r"_\((Verified fact|Management claim|Analyst calculation|Analyst interpretation|Third-party claim|"
                     r"Hypothesis|Unavailable information)", md)
    val = S.current_sections(s, r)["valuation"].markdown      # synthetic deck: $6M round at $24M pre-money
    assert "= **30,000,000**" in val and "**20.0%**" in val and "MOIC and IRR" in val
    cur = S.current_sections(s, r)
    assert set(cur) == set(ORDER) and all(x.generator == "evidence_only" for x in cur.values())
    for fmt, magic in (("docx", b"PK"), ("pdf", b"%PDF-"), ("markdown", b"# Investment")):
        data, media, name = S.export(s, r, fmt)
        assert data.startswith(magic) and name.endswith({"docx": ".docx", "pdf": ".pdf", "markdown": ".md"}[fmt])


def test_market_section_never_manufactures_market_size_when_none_is_sourced(ready):
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "evidence_only")
    S.run_all(s, r)
    sec = S.current_sections(s, r)["market"].markdown
    has_sizes = any(i["kind"] == "market_size" for i in r.pack["items"])
    assert has_sizes or "TAM/SAM/SOM are NOT stated" in sec


# =========================================================================== LLM mode (fake gateway)
def test_llm_sections_are_validated_failures_recorded_and_regenerated(ready):
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "llm")
    gw = FakeGateway(fail_sections={"growth"}, bad_cite=True, stray_number=True)
    S.run_all(s, r, gw)
    cur = S.current_sections(s, r)
    assert r.status == "incomplete" and cur["growth"].status == "failed" and "provider timeout" in cur["growth"].error
    assert cur["growth"].markdown == ""                          # no placeholder content
    v = cur["executive_summary"].validation
    issues = {i["issue"] for i in v["issues"]}
    assert {"unknown_citation", "uncited_factual_block_removed", "unsupported_number_block_removed"} <= issues
    assert "987654" not in cur["executive_summary"].markdown and "E99999" not in cur["executive_summary"].markdown
    assert "SECTION GENERATION FAILED" in S.markdown(s, r)
    # regenerate only the failed section: a new version; earlier versions preserved; others untouched
    before = {k: x.version_no for k, x in cur.items()}
    S.generate_section(s, r, "growth", FakeGateway())
    cur2 = S.current_sections(s, r)
    assert cur2["growth"].status == "generated" and cur2["growth"].version_no == 2
    assert {k: x.version_no for k, x in cur2.items() if k != "growth"} == {k: v for k, v in before.items() if k != "growth"}
    assert s.query(m.ICReportSection).filter_by(report_id=r.id, section_key="growth").count() == 2
    rec = cur2["recommendation"].markdown
    assert f"Recommendation: {r.recommendation_basis['label']}" in rec


def test_llm_unavailable_marks_sections_failed_with_a_clear_error(ready):
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "llm")
    S.run_all(s, r, None)
    cur = S.current_sections(s, r)
    assert r.status == "failed"
    assert all(x.status == "failed" and "LLM unavailable" in x.error for k, x in cur.items() if k != "appendices")


def test_edit_creates_a_version_and_flags_unknown_citations(ready):
    s = _s()
    r = S.create(s, ready.ws, ready.decision, ready.user.id, "evidence_only")
    S.run_all(s, r)
    e = S.edit_section(s, r, "growth", "Expansion into quick commerce is plausible [E1] but unproven [E99999].", ready.user.id)
    assert e.status == "edited" and e.version_no == 2 and e.validation["unknown_citations"] == ["E99999"]
    assert "quick commerce" in S.markdown(s, r)
    r2 = S.create(s, ready.ws, ready.decision, ready.user.id, "evidence_only")
    S.run_all(s, r2)
    assert (r2.version_no, r.version_no) == (2, 1)
    assert s.query(m.ICReport).filter_by(decision_id=ready.decision).count() == 2


def test_report_without_any_diligence_run_is_further_diligence_with_reasons(clean_db):
    s = _s()
    from tests.test_diligence_workflow import make_tenant

    t = make_tenant(s, "nodil")
    s.commit()
    r = S.create(s, t.ws, t.decision, t.user.id, "evidence_only")
    S.run_all(s, r)
    md = S.markdown(s, r)
    assert r.recommendation == "further_diligence" and "No completed diligence run" in md
    assert md.count("**Unavailable.**") >= 10


# =========================================================================== API
def test_api_generate_preview_regenerate_edit_evidence_export(client, api, monkeypatch):
    h, did = api("ic-api-a")
    hb, _ = api("ic-api-b")
    st = client.get("/api/v2/ic-reports/llm-status", headers=h).json()
    assert st["llm_available"] is False
    r = client.post(f"/api/v2/decisions/{did}/ic-reports", headers=h, json={"generator": "evidence_only"})
    assert r.status_code == 202, r.text
    rid = r.json()["id"]
    v = client.get(f"/api/v2/ic-reports/{rid}", headers=h).json()
    assert v["status"] == "complete" and len(v["sections"]) == 16 and v["progress"] == {"done": 16, "total": 16}
    assert v["recommendation"]["label"] == "FURTHER DILIGENCE REQUIRED"
    rg = client.post(f"/api/v2/ic-reports/{rid}/sections/risks/regenerate", headers=h)
    assert rg.status_code == 202 and next(x for x in rg.json()["sections"] if x["key"] == "risks")["version"] == 2
    ed = client.put(f"/api/v2/ic-reports/{rid}/sections/growth", headers=h, json={"markdown": "Analyst view [Q1]."})
    assert ed.status_code == 200 and ed.json()["status"] == "edited"
    hist = client.get(f"/api/v2/ic-reports/{rid}/sections/risks/versions", headers=h).json()["items"]
    assert [x["version"] for x in hist] == [1, 2]
    assert client.get(f"/api/v2/ic-reports/{rid}/evidence/NOPE", headers=h).status_code == 404
    for fmt, magic in (("pdf", b"%PDF-"), ("docx", b"PK")):
        ex = client.get(f"/api/v2/ic-reports/{rid}/export?format={fmt}", headers=h)
        assert ex.status_code == 200 and ex.content.startswith(magic)
    assert client.get(f"/api/v2/ic-reports/{rid}", headers=hb).status_code == 404
    assert client.post(f"/api/v2/decisions/{did}/ic-reports", headers=hb, json={}).status_code == 404
    assert client.get(f"/api/v2/decisions/{did}/ic-reports", headers=h).json()["items"][0]["version"] == 1
