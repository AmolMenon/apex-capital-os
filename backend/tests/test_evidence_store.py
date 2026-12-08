"""Report platform Phase 1: evidence store, classification, relationships, completeness engine
and analyst control, on PostgreSQL as apex_app. Fictional companies only.

Part A runs the real ten-stage workflow on the synthetic Brightleaf data room and checks what
the store records. Part B projects crafted (validated-shape) stage outputs for a second
fictional company, Corvana Pet Foods, to exercise each scenario deterministically:

  1. conflicting revenue figures across documents
  2. the same claim appearing in multiple documents
  3. outdated financial statements (stale period; restated re-upload)
  4. missing information
  5. information present but not successfully extracted
  6. a management claim contradicted by third-party evidence (Part A: SAM)
  7. a calculated metric with incomplete inputs
  8. an analyst overriding an incorrect classification
"""
import io
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import db.models as m
from core.config import settings
from diligence import store as dstore
from evidence import coverage as COV
from evidence.project import project_stage
from evidence.store import EvidenceStore
from tests.conftest import TestingSessionLocal
from tests.test_diligence_workflow import api, completed, deal, gateway, start, work  # noqa: F401 (fixtures)

CLASSES = {"verified_fact", "management_claim", "third_party_claim", "analyst_calculation",
           "analyst_interpretation", "hypothesis", "unavailable", "assumption"}
TODAY = datetime(2026, 12, 6, 12, 0, 0)


# =========================================================================== helpers
def _store(s, run_or_ws, decision_id=None):
    if decision_id is None:
        return EvidenceStore(s, run_or_ws.workspace_id, run_or_ws.decision_id)
    return EvidenceStore(s, run_or_ws, decision_id)


def _current(store, key_prefix=None, kind=None):
    cur = store.latest_many()
    out = {}
    for st in store.statements():
        if (key_prefix and not st.stmt_key.startswith(key_prefix)) or (kind and st.kind != kind):
            continue
        out[st.stmt_key] = (st, cur[st.id])
    return out


def _links(store, relation):
    return {(ln.from_statement_id, ln.to_statement_id) for ln in store.links() if ln.relation == relation}


def _linked(store, a, b, relation):
    pairs = _links(store, relation)
    return (a.id, b.id) in pairs or (b.id, a.id) in pairs


# =========================================================================== Part A: real workflow
@pytest.fixture
def brightleaf(completed):
    s = TestingSessionLocal()
    run = s.query(m.DiligenceRun).filter_by(public_id=completed.run_id).one()
    yield s, run, _store(s, run)
    s.close()


def test_every_statement_is_a_structured_classified_record(brightleaf):
    s, run, store = brightleaf
    cur = store.latest_many()
    assert len(cur) > 80
    for st in store.statements():
        v = cur[st.id]
        assert v.classification in CLASSES and v.verification and v.created_at and v.content_sha256
        assert st.decision_id == run.decision_id and st.workspace_id == run.workspace_id
    figs = _current(store, kind="figure")
    ev = store.evidence_of(v.id for _, v in figs.values())
    for key, (st, v) in figs.items():
        (e,) = ev[v.id]                                      # exact location and verbatim quote
        assert e.quote and e.quote_verified and e.anchor_label and e.segment_id
        src = s.get(m.EvSource, e.source_id)
        assert src.kind == "document_version" and src.reliability in ("high", "medium", "low") and src.retrieved_at
    rec = next(v for k, (st, v) in figs.items() if k.startswith("figure:revenue:FY2025") and
               v.classification == "verified_fact")
    assert ev[rec.id][0].anchor_label.startswith("P&L!")    # sheet and cell range of the workbook row


def test_calculations_link_to_inputs_and_interpretations_to_their_basis(brightleaf):
    s, run, store = brightleaf
    derived = _links(store, "derived_from")
    cur = store.latest_many()
    for st in store.statements():
        v = cur[st.id]
        if v.classification == "analyst_calculation":
            assert any(a == st.id for a, _ in derived), st.stmt_key
    risks = _current(store, kind="risk")
    basis = _links(store, "risk_basis")
    ev = store.evidence_of(v.id for _, v in risks.values())
    for key, (st, v) in risks.items():
        assert any(a == st.id for a, _ in basis) or ev.get(v.id), key       # a risk rests on something
    gm = _current(store, "metric:gross_margin:FY2025")["metric:gross_margin:FY2025"]
    inputs = {b for a, b in derived if a == gm[0].id}
    keys = {st.stmt_key for st in store.statements() if st.id in inputs}
    assert {k.split(":")[1] for k in keys} == {"revenue", "cogs"} and gm[1].attributes["inputs_verified"]


def test_conflicting_revenue_across_documents_is_recorded_both_ways(brightleaf):
    s, run, store = brightleaf
    rev = {k: x for k, x in _current(store, "figure:revenue:FY2025").items()}
    record = next(x for x in rev.values() if x[1].classification == "verified_fact")
    deck = next(x for x in rev.values() if x[1].classification == "management_claim")
    assert (record[1].value_num, deck[1].value_num) == (3600000, 4200000)
    assert _linked(store, record[0], deck[0], "contradicts")
    assert record[1].verification == "source_verified"             # the record stands
    assert deck[1].verification == "disputed" and deck[1].confidence == "low"
    first = store.db.query(m.EvStatementVersion).filter_by(statement_id=deck[0].id, version_no=1).one()
    assert first.verification == "source_verified"                 # original extraction preserved
    assert deck[1].supersedes_id == first.id and "contradicted by" in deck[1].change_reason


def test_management_claim_contradicted_by_third_party_evidence(brightleaf):
    s, run, store = brightleaf
    sam = _current(store, "market:SAM")
    mgmt = next(x for x in sam.values() if x[1].classification == "management_claim")
    third = next(x for x in sam.values() if x[1].classification == "third_party_claim")
    assert _linked(store, mgmt[0], third[0], "contradicts")
    assert mgmt[1].verification == "disputed" and third[1].verification == "source_verified"
    tam = _current(store, "market:TAM")
    assert all(v.verification != "disputed" for _, v in tam.values())   # same slide, not the same claim


def test_thesis_risk_and_recommendation_are_traceable_to_sources(brightleaf):
    s, run, store = brightleaf
    rec = _current(store, "recommendation:current")["recommendation:current"]
    assert rec[1].attributes["recommendation"] == "further_diligence"
    pillars = [st for st, _ in _current(store, kind="thesis_pillar").values()]
    derived = _links(store, "derived_from")
    assert all((rec[0].id, p.id) in derived for p in pillars)
    supports = _links(store, "supports")
    assert any(b in {p.id for p in pillars} for _, b in supports)       # evidence supports a pillar
    assert _links(store, "challenges")                                  # and the red team challenges
    # recommendation -> pillar -> supporting statement (-> its inputs) -> verbatim source quote
    frontier, seen = {rec[0].id}, set()
    quotes = []
    while frontier:
        seen |= frontier
        cur = store.latest_many(frontier)
        quotes += [e for es in store.evidence_of(v.id for v in cur.values()).values() for e in es
                   if e.quote and e.quote_verified]
        nxt = {b for a, b in derived if a in frontier} | {a for a, b in supports if b in frontier}
        frontier = nxt - seen
    assert quotes and any(store.db.get(m.EvSource, e.source_id).provenance in (None, "record") for e in quotes)


def test_reprojecting_the_same_output_creates_no_new_versions(brightleaf):
    s, run, store = brightleaf
    n = s.query(m.EvStatementVersion).count()
    for row in dstore.stage_rows(s, run):
        project_stage(s, run, row.stage, row.output)
    s.flush()
    assert s.query(m.EvStatementVersion).count() == n
    s.rollback()


def test_completeness_engine_on_the_workflow(brightleaf):
    s, run, store = brightleaf
    a = COV.latest_assessment(s, run.workspace_id, run.decision_id)
    assert a is not None and a.status == "incomplete"
    rows = {c.requirement_key: c for c in COV.matrix(s, a)}
    cash = rows["cash"]
    assert (cash.status, cash.impact, cash.extracted) == ("incomplete", "blocking", False)
    assert cash.reasons[0].startswith("not_found: not in any of the 4 documents")
    rev = rows["revenue_history"]
    assert rev.status == "analysed" and rev.contradicted and rev.request["type"] == "reconciliation"
    assert rows["founder_backgrounds_verified"].status == "verification_pending"
    assert rows["thesis_challenged"].required is False
    reqs = COV.information_requests(s, a)
    assert reqs[0]["impact"] == "blocking" and "cash" in reqs[0]["text"].lower()
    assert [r["priority"] for r in reqs] == sorted(r["priority"] for r in reqs)


def test_no_verified_fact_without_a_verbatim_record_quote(brightleaf):
    s, run, store = brightleaf
    cur = store.latest_many()
    facts = [v for v in cur.values() if v.classification == "verified_fact"]
    assert facts
    ev = store.evidence_of(v.id for v in facts)
    for v in facts:
        recs = [e for e in ev.get(v.id, []) if e.quote and e.quote_verified and
                s.get(m.EvSource, e.source_id).provenance in (None, "record")]
        assert recs or v.verification == "analyst_verified", v.text


def test_evidence_store_is_append_only_for_the_runtime_role(brightleaf):
    s, run, store = brightleaf
    for sql in ("UPDATE ev_statement_versions SET classification = 'verified_fact'",
                "DELETE FROM ev_statement_versions", "UPDATE ev_statements SET kind = 'x'", "DELETE FROM ev_links",
                "UPDATE ev_coverage SET status = 'analysed'", "DELETE FROM ev_events", "DELETE FROM ev_evidence"):
        with pytest.raises(DBAPIError):
            s.execute(text(sql))
        s.rollback()


# =========================================================================== Part B: crafted scenarios
def _xlsx(rows: list[tuple]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "P&L"
    for r in rows:
        ws.append(list(r))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _docx(paragraphs: list[str]) -> bytes:
    import docx

    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


FIN_V1 = _xlsx([("Metric", "FY2022", "FY2023"), ("Revenue (USD)", 1200000, 1800000), ("COGS (USD)", 700000, 990000)])
FIN_V2 = _xlsx([("Metric", "FY2022", "FY2023"), ("Revenue (USD)", 1200000, 1750000), ("COGS (USD)", 700000, 990000)])
DOCS = {
    "Corvana_financials.xlsx": (FIN_V1, "record"),
    "Corvana_deck.docx": (_docx(["Corvana Pet Foods: fresh premium dog food.", "FY2023 revenue of $2.0M.",
                                 "Founded by Priya Raman (CEO), previously head of category at a pet retailer."]),
                          "presentation"),
    "Corvana_management_accounts.docx": (_docx(["Management accounts: FY2023 revenue 1,900,000 USD."]), "record"),
    "Corvana_investor_update.docx": (_docx(["Investor update: FY2023 revenue of $2.0M, a record year."]),
                                     "presentation"),
    "Corvana_bank_letter.docx": (_docx(["Confirmed cash balance at 30 June 2024: $1.2M."]), "record"),
}


@pytest.fixture
def corvana(client, api):   # noqa: F811
    h, did = api("corvana-analyst")
    for name, (data, prov) in DOCS.items():
        r = client.post(f"/api/v2/decisions/{did}/documents", headers=h, data={"provenance": prov},
                        files={"file": (name, data, "application/octet-stream")})
        assert r.status_code == 201, r.text
    s = TestingSessionLocal()
    d = s.get(m.Decision, did)
    user = s.query(m.User).filter_by(email="corvana-analyst@example.test").one()
    yield s, h, did, d.workspace_id, user
    s.close()


def _seg(s, did, filename, contains):
    row = (s.query(m.DocSegment, m.DocVersion, m.DocDocument)
           .join(m.DocVersion, m.DocVersion.id == m.DocSegment.version_id)
           .join(m.DocDocument, m.DocDocument.id == m.DocSegment.document_id)
           .filter(m.DocDocument.decision_id == did, m.DocDocument.filename == filename,
                   m.DocSegment.text.contains(contains))
           .order_by(m.DocVersion.version_no.desc()).first())
    assert row is not None, (filename, contains)
    seg, v, doc = row
    source = {"segment_id": seg.id, "document_id": doc.public_id, "version_id": v.public_id, "version_no": v.version_no,
              "filename": doc.filename, "anchor_label": seg.anchor_label, "text_sha256": seg.text_sha256,
              "source_class": "presentation" if doc.provenance == "presentation" else "data_room"}
    return seg.id, source


def _fig(fid, metric, period, value, seg, quote, cls="data_room"):
    return {"id": fid, "metric": metric, "period": period, "value": value, "unit": "currency",
            "evidence": {"segment_id": seg, "quote": quote}, "source_class": cls}


def _financial(s, did, *, restated=False, with_deck=True):
    rev_quote = "Revenue (USD) | 1200000 | " + ("1750000" if restated else "1800000")
    seg_fin, src_fin = _seg(s, did, "Corvana_financials.xlsx", rev_quote)
    seg_deck, src_deck = _seg(s, did, "Corvana_deck.docx", "FY2023 revenue")
    seg_upd, src_upd = _seg(s, did, "Corvana_investor_update.docx", "FY2023 revenue")
    cogs_quote = "COGS (USD) | 700000 | 990000"          # unchanged in the restated workbook
    seg_cogs, src_cogs = _seg(s, did, "Corvana_financials.xlsx", cogs_quote)
    figs = [_fig("FIN-FG1", "revenue", "FY2022", 1200000, seg_fin, rev_quote),
            _fig("FIN-FG2", "revenue", "FY2023", 1750000 if restated else 1800000, seg_fin, rev_quote),
            _fig("FIN-FG9", "cogs", "FY2023", 990000, seg_cogs, cogs_quote)]
    sources = {str(seg_fin): src_fin, str(seg_cogs): src_cogs}
    if with_deck:
        figs += [_fig("FIN-FG3", "revenue", "FY2023", 2000000, seg_deck, "FY2023 revenue of $2.0M", "presentation"),
                 _fig("FIN-FG4", "revenue", "FY2023", 2000000, seg_upd, "FY2023 revenue of $2.0M", "presentation")]
        sources.update({str(seg_deck): src_deck, str(seg_upd): src_upd})
    growth = "0.4583" if restated else "0.5"
    return {"stage": "financial", "title": "Financial", "figures": figs, "sources": sources,
            "metrics": [{"id": "M-revenue_growth-FY2023", "name": "revenue_growth", "period": "FY2023",
                         "status": "computed", "value": growth, "unit": "percent_change",
                         "formula": "revenue[FY2023] / revenue[FY2022] - 1", "inputs": ["FIN-FG1", "FIN-FG2"]},
                        {"id": "M-aov-FY2023", "name": "aov", "period": "FY2023", "status": "unavailable",
                         "unit": "currency", "formula": "revenue / orders", "inputs": ["FIN-FG2"],
                         "missing": ["orders"]}]}


def _run(s, user, did, ws):
    run = dstore.create_run(s, user, did, ws, "consumer")
    return s.query(m.DiligenceRun).filter_by(public_id=run.public_id).one()


def _save_and_project(s, run, output):
    row = dstore.save_stage(s, run, output["stage"], 6, output, "test")
    project_stage(s, run, output["stage"], row.output)
    s.commit()


def _assess(s, run):
    a = COV.assess(s, run.workspace_id, run.decision_id, "consumer", run=run, clock=lambda: TODAY)
    s.commit()
    return {c.requirement_key: c for c in COV.matrix(s, a)}, a


def test_scenarios_revenue_conflict_duplicates_outdated_missing_unextracted_and_incomplete_metric(corvana):
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    store = EvidenceStore(s, ws, did)
    figs = _current(store, "figure:revenue:FY2023")
    record = next(x for x in figs.values() if x[1].classification == "verified_fact")
    claims = [x for x in figs.values() if x[1].classification == "management_claim"]
    assert len(claims) == 2

    # 2. same claim in two documents: two statements (one per document), corroborating each other
    assert _linked(store, claims[0][0], claims[1][0], "corroborates")
    assert {e.source_id for c in claims for e in store.evidence_of([c[1].id])[c[1].id]} and \
        len({store.evidence_of([c[1].id])[c[1].id][0].source_id for c in claims}) == 2
    # 1. conflict: the record contradicts both presentation claims, which become disputed
    for c in claims:
        assert _linked(store, record[0], c[0], "contradicts") and c[1].verification == "disputed"
    assert record[1].verification == "source_verified"

    # 7. calculated metric with incomplete inputs
    aov = _current(store, "metric:aov:FY2023")["metric:aov:FY2023"]
    assert aov[1].classification == "unavailable" and aov[1].attributes["missing"] == ["orders"]
    assert (aov[0].id, record[0].id) in _links(store, "derived_from")        # linked to the input it has
    growth = _current(store, "metric:revenue_growth:FY2023")["metric:revenue_growth:FY2023"]
    assert growth[1].classification == "analyst_calculation" and growth[1].attributes["inputs_verified"]
    assert growth[1].confidence == "high"

    rows, a = _assess(s, run)
    # 3. outdated financial statements: latest period FY2023 assessed in 2026
    rev = rows["revenue_history"]
    assert rev.status == "incomplete" and rev.reasons[0].startswith("outdated: latest period is 2023")
    assert rev.request["type"] == "company_request"
    # 5. present but not extracted: the bank letter states the cash balance, nothing was extracted
    cash = rows["cash"]
    assert cash.status == "extraction_pending" and cash.analyst_action_required and not cash.extracted
    assert cash.candidate_locations and cash.candidate_locations[0].startswith("Corvana_bank_letter.docx")
    assert cash.request["type"] == "analyst_review" and not cash.analysed
    # 4. missing information: nothing anywhere about monthly burn / channel split
    assert rows["channel_mix"].status == "not_started"        # business-model workstream has not run
    assert rows["burn"].status in ("extraction_pending", "incomplete")
    assert a.status == "incomplete"


def test_keyword_alone_never_marks_a_requirement_analysed(corvana):
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    rows, _ = _assess(s, run)
    for c in rows.values():
        if c.status == "analysed":
            assert c.extracted and c.answer_statements, c.requirement_key
        if not c.answer_statements:
            assert c.status != "analysed", c.requirement_key


def test_restated_reupload_creates_a_new_version_and_keeps_the_original(client, corvana):
    s, h, did, ws, user = corvana
    run1 = _run(s, user, did, ws)
    _save_and_project(s, run1, _financial(s, did))
    r = client.post(f"/api/v2/decisions/{did}/documents", headers=h, data={"provenance": "record"},
                    files={"file": ("Corvana_financials.xlsx", FIN_V2, "application/octet-stream")})
    assert r.status_code == 201 and r.json()["version_no"] == 2
    run1.status = "succeeded"
    s.commit()
    run2 = _run(s, user, did, ws)
    _save_and_project(s, run2, _financial(s, did, restated=True, with_deck=False))
    store = EvidenceStore(s, ws, did)
    st, v = next(x for x in _current(store, "figure:revenue:FY2023").values() if x[1].value_num == 1750000)
    assert v.version_no == 2 and "recorded by diligence run" in v.change_reason
    v1 = s.query(m.EvStatementVersion).filter_by(statement_id=st.id, version_no=1).one()
    assert v1.value_num == 1800000 and v.supersedes_id == v1.id          # never silently overwritten
    e1, e2 = store.evidence_of([v1.id])[v1.id][0], store.evidence_of([v.id])[v.id][0]
    assert s.get(m.EvSource, e1.source_id).title.endswith("(version 1)")
    assert s.get(m.EvSource, e2.source_id).title.endswith("(version 2)")
    # the presentation claims were not reproduced by run 2: withdrawn, not deleted
    for key, (stc, vc) in _current(store, "figure:revenue:FY2023").items():
        if vc.classification == "management_claim":
            assert vc.lifecycle == "withdrawn" and "not reproduced" in vc.change_reason


def test_analyst_override_of_an_incorrect_classification(client, corvana):
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    out = _financial(s, did)
    _save_and_project(s, run, out)
    store = EvidenceStore(s, ws, did)
    st, v = next(x for x in _current(store, "figure:revenue:FY2023").values()
                 if x[1].classification == "verified_fact")
    # 8. the analyst knows this workbook is a management forecast, not an actual: reclassify
    r = client.post(f"/api/v2/statements/{st.public_id}/classification", headers=h,
                    json={"classification": "management_claim", "reason": "workbook is a forecast, not actuals"})
    assert r.status_code == 200 and r.json()["classification"] == "management_claim", r.text
    tr = client.get(f"/api/v2/statements/{st.public_id}", headers=h).json()
    assert [x["classification"] for x in tr["versions"]][:1] == ["verified_fact"]      # original kept
    assert tr["versions"][-1]["origin"] == "analyst" and tr["versions"][-1]["created_by"] == user.id
    assert any(e["action"] == "classification_changed" and e["comment"] == "workbook is a forecast, not actuals"
               for e in tr["events"])
    n = len(tr["versions"])
    # the same extraction arriving again does not overwrite the analyst's correction
    s.expire_all()
    run.status = "succeeded"
    s.commit()
    run2 = _run(s, user, did, ws)
    _save_and_project(s, run2, out)
    tr = client.get(f"/api/v2/statements/{st.public_id}", headers=h).json()
    assert len(tr["versions"]) == n and tr["statement"]["classification"] == "management_claim"
    # a CHANGED extraction is recorded, but flagged for analyst review
    run2.status = "succeeded"
    s.commit()
    client.post(f"/api/v2/decisions/{did}/documents", headers=h, data={"provenance": "record"},
                files={"file": ("Corvana_financials.xlsx", FIN_V2, "application/octet-stream")})
    run3 = _run(s, user, did, ws)
    _save_and_project(s, run3, _financial(s, did, restated=True))
    tr = client.get(f"/api/v2/statements/{st.public_id}", headers=h).json()
    assert tr["statement"]["analyst_review_required"] is True
    assert any(e["action"] == "extraction_changed_after_review" for e in tr["events"])
    rows, _ = _assess(s, run3)
    assert rows["revenue_history"].analyst_action_required


def test_class_invariants_and_analyst_additions(client, corvana):
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    store = EvidenceStore(s, ws, did)
    deck = next(x for x in _current(store, "figure:revenue:FY2023").values()
                if x[1].classification == "management_claim")[0]
    growth = _current(store, "metric:revenue_growth")["metric:revenue_growth:FY2023"][0]
    post = lambda path, body: client.post(path, headers=h, json=body)          # noqa: E731
    # a management claim cannot become a verified fact without a record quote
    assert post(f"/api/v2/statements/{deck.public_id}/classification",
                {"classification": "verified_fact", "reason": "trust me"}).json()["code"] == "FACT_WITHOUT_RECORD"
    # a calculation must link to inputs; an interpretation must rest on something
    base = {"kind": "finding", "module": "financial", "text": "Growth is decelerating.", "reason": "analyst view"}
    assert post(f"/api/v2/decisions/{did}/statements",
                {**base, "classification": "analyst_calculation"}).json()["code"] == "CALCULATION_WITHOUT_INPUTS"
    assert post(f"/api/v2/decisions/{did}/statements",
                {**base, "classification": "analyst_interpretation"}).json()["code"] == "INTERPRETATION_WITHOUT_BASIS"
    ok = post(f"/api/v2/decisions/{did}/statements",
              {**base, "classification": "analyst_interpretation",
               "links": [{"to": growth.public_id, "relation": "derived_from"}]})
    assert ok.status_code == 201 and ok.json()["classification"] == "analyst_interpretation"
    # information from a reference call is recorded with that source and cannot be a verified fact
    call = {"kind": "fact", "module": "founders", "text": "A former employer confirms the CEO's role.",
            "source": {"kind": "reference_call", "title": "Call with former employer (synthetic)"},
            "reason": "reference call"}
    assert post(f"/api/v2/decisions/{did}/statements",
                {**call, "classification": "verified_fact"}).json()["code"] == "FACT_WITHOUT_RECORD"
    r = post(f"/api/v2/decisions/{did}/statements", {**call, "classification": "third_party_claim"})
    assert r.status_code == 201
    tr = client.get(f"/api/v2/statements/{r.json()['id']}", headers=h).json()
    src = tr["versions"][0]["evidence"][0]["source"]
    assert src["kind"] == "reference_call" and src["reliability"] == "medium"
    # document evidence must be verbatim
    seg, _ = _seg(s, did, "Corvana_bank_letter.docx", "cash balance")
    bad = post(f"/api/v2/decisions/{did}/statements",
               {"kind": "figure", "module": "financial", "text": "Cash is $9M.", "classification": "verified_fact",
                "evidence": [{"segment_id": seg, "quote": "cash balance of $9M"}], "reason": "manual check"})
    assert bad.json()["code"] == "QUOTE_NOT_FOUND"
    good = post(f"/api/v2/decisions/{did}/statements",
                {"kind": "figure", "module": "financial", "metric": "cash_balance", "period": "2024-06",
                 "text": "Cash balance at 30 June 2024: $1.2M.", "value": 1200000, "unit": "currency",
                 "classification": "verified_fact", "reason": "extracted manually from the bank letter",
                 "evidence": [{"segment_id": seg, "quote": "Confirmed cash balance at 30 June 2024: $1.2M."}]})
    assert good.status_code == 201 and good.json()["verification"] == "analyst_verified"
    # the analyst's own conclusion now answers the cash requirement
    rows, _ = _assess(s, run)
    assert rows["cash"].extracted and rows["cash"].status != "extraction_pending"


def test_links_retraction_and_not_applicable_are_audited(client, corvana):
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    store = EvidenceStore(s, ws, did)
    a, b = [x[0] for x in _current(store, "figure:revenue:FY2023").values()][:2]
    tr = client.get(f"/api/v2/statements/{a.public_id}", headers=h).json()
    link = next(ln for ln in tr["links"] if ln["active"])
    assert client.post(f"/api/v2/evidence-links/{link['id']}/retract", headers=h,
                       json={"reason": "duplicate upload, not independent"}).status_code == 200
    tr = client.get(f"/api/v2/statements/{a.public_id}", headers=h).json()
    assert next(ln for ln in tr["links"] if ln["id"] == link["id"])["active"] is False
    assert s.query(m.EvLink).filter_by(public_id=link["id"]).one()          # never deleted
    r = client.post(f"/api/v2/decisions/{did}/coverage/channel_mix/not-applicable", headers=h,
                    json={"reason": "single-channel D2C business"})
    rows = {i["requirement"]: i for i in r.json()["items"]}
    assert rows["channel_mix"]["status"] == "not_applicable"
    assert "single-channel" in rows["channel_mix"]["reasons"][0]
    r = client.post(f"/api/v2/decisions/{did}/coverage/channel_mix/reinstate", headers=h, json={"reason": "oops"})
    assert {i["requirement"]: i for i in r.json()["items"]}["channel_mix"]["status"] != "not_applicable"
    assert client.post(f"/api/v2/decisions/{did}/coverage/nope/not-applicable", headers=h,
                       json={"reason": "x x x"}).status_code == 404
    reqs = client.get(f"/api/v2/decisions/{did}/information-requests", headers=h).json()
    assert reqs["deal_status"] == "incomplete" and reqs["items"]
    assert [i["priority"] for i in reqs["items"]] == sorted(i["priority"] for i in reqs["items"])


def test_tenancy_and_roles(client, corvana, api):   # noqa: F811
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    sid = EvidenceStore(s, ws, did).statements()[0].public_id
    hb, did_b = api("corvana-other-tenant")
    assert client.get(f"/api/v2/statements/{sid}", headers=hb).status_code == 404
    assert client.get(f"/api/v2/decisions/{did}/statements", headers=hb).status_code == 404
    assert client.get(f"/api/v2/decisions/{did}/coverage", headers=hb).status_code == 404
    for role, read, write in (("Viewer", 200, 403), ("Founder", 403, 403)):
        user.role = role
        s.commit()
        assert client.get(f"/api/v2/statements/{sid}", headers=h).status_code == read
        assert client.post(f"/api/v2/statements/{sid}/comments", headers=h, json={"text": "x"}).status_code == write
    user.role = "Analyst"
    s.commit()
    assert client.post(f"/api/v2/statements/{sid}/comments", headers=h, json={"text": "noted"}).status_code == 201
    assert settings.ENABLE_AUTH


def test_completeness_distinguishes_every_state(client, corvana):
    """One deal, every completeness state, and no requirement 'complete' merely because a
    statement exists."""
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    fin = _financial(s, did)
    seg_ma, src_ma = _seg(s, did, "Corvana_management_accounts.docx", "FY2023 revenue")
    fin["figures"].append(_fig("FIN-FG5", "revenue", "FY2023", 1900000, seg_ma, "FY2023 revenue 1,900,000 USD"))
    fin["sources"][str(seg_ma)] = src_ma
    _save_and_project(s, run, fin)
    seg_d, src_d = _seg(s, did, "Corvana_deck.docx", "Priya Raman")
    quote = "Founded by Priya Raman (CEO), previously head of category at a pet retailer."
    _save_and_project(s, run, {"stage": "founders", "title": "Founders", "sources": {str(seg_d): src_d},
                               "people": [{"id": "TEAM-P1", "name": "Priya Raman", "role": "CEO",
                                           "background": {"text": "Previously head of category at a pet retailer.",
                                                          "basis": "management_claim",
                                                          "evidence": [{"segment_id": seg_d, "quote": quote}]}}]})
    # the analyst extracts the cash balance by hand from the bank letter (a verified record)
    seg_b, _ = _seg(s, did, "Corvana_bank_letter.docx", "cash balance")
    r = client.post(f"/api/v2/decisions/{did}/statements", headers=h, json={
        "kind": "figure", "module": "financial", "metric": "cash_balance", "period": "2024-06",
        "text": "Cash balance at 30 June 2024: $1.2M.", "value": 1200000, "unit": "currency",
        "classification": "verified_fact", "reason": "manual extraction",
        "evidence": [{"segment_id": seg_b, "quote": "Confirmed cash balance at 30 June 2024: $1.2M."}]})
    assert r.status_code == 201
    client.post(f"/api/v2/decisions/{did}/coverage/channel_mix/not-applicable", headers=h,
                json={"reason": "single-channel D2C"})
    rows, a = _assess(s, run)

    def show(k):
        c = rows[k]
        return c.status, c.reasons

    # evidence not present: nothing about burn anywhere in the documents
    assert rows["burn"].status == "incomplete" and rows["burn"].reasons[0].startswith("not_found")
    assert not rows["burn"].evidence_found
    # evidence present but not extracted: the bank letter before the analyst stepped in is shown by
    # test_scenarios_...; here the competition workstream has not run, the deck names nothing either
    assert rows["named_competitors"].status == "not_started"
    # extracted but not verified: the founder's background is self-reported only
    assert show("founder_backgrounds_verified")[0] == "verification_pending"
    assert rows["founder_backgrounds_verified"].extracted and not rows["founder_backgrounds_verified"].verified
    assert rows["founders_identified"].status == "analysed"              # identified is not "verified"
    # verified but not analysed: a verified cash balance exists, but runway cannot be computed
    cash = rows["cash"]
    assert cash.extracted and cash.verified and not cash.analysed and cash.status == "incomplete"
    assert cash.reasons[0].startswith("analysis_incomplete: runway_months not computed")
    # conflicting evidence requiring reconciliation: two company records disagree on FY2023 revenue
    rev = rows["revenue_history"]
    assert rev.status == "verification_pending" and rev.contradicted and rev.request["type"] == "reconciliation"
    # not applicable
    assert rows["channel_mix"].status == "not_applicable" and "single-channel" in rows["channel_mix"].reasons[0]
    # never complete merely because a statement exists
    for c in rows.values():
        if c.answer_statements and c.status != "analysed":
            assert not c.analysed
    assert a.status == "incomplete"
    in_matrix = {c.status for c in rows.values()}
    assert {"incomplete", "verification_pending", "analysed", "not_applicable", "not_started"} <= in_matrix


def test_present_but_not_extracted_before_any_analyst_action(corvana):
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    rows, _ = _assess(s, run)
    cash = rows["cash"]
    assert cash.status == "extraction_pending" and cash.evidence_found and not cash.extracted
    assert any(loc.startswith("Corvana_bank_letter.docx") for loc in cash.candidate_locations)


def test_cross_workspace_links_and_evidence_are_refused(client, corvana, api):   # noqa: F811
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    mine = EvidenceStore(s, ws, did).statements()[0]
    hb, did_b = api("corvana-intruder")
    seg, _ = _seg(s, did, "Corvana_bank_letter.docx", "cash balance")
    # tenant B cannot cite tenant A's document segment, nor link to A's statement
    r = client.post(f"/api/v2/decisions/{did_b}/statements", headers=hb, json={
        "kind": "figure", "module": "financial", "text": "Borrowed evidence.", "classification": "verified_fact",
        "reason": "probe", "evidence": [{"segment_id": seg, "quote": "Confirmed cash balance at 30 June 2024: $1.2M."}]})
    assert r.json()["code"] == "UNKNOWN_SEGMENT"
    r = client.post(f"/api/v2/decisions/{did_b}/statements", headers=hb, json={
        "kind": "finding", "module": "financial", "text": "Linked to someone else's data.",
        "classification": "analyst_interpretation", "reason": "probe",
        "links": [{"to": mine.public_id, "relation": "derived_from"}]})
    assert r.json()["code"] == "UNKNOWN_STATEMENT"
    for path in (f"/api/v2/statements/{mine.public_id}/classification",):
        assert client.post(path, headers=hb, json={"classification": "hypothesis", "reason": "probe"}).status_code == 404
    assert client.get(f"/api/v2/decisions/{did}/information-requests", headers=hb).status_code == 404


def test_analyst_correction_keeps_the_original(client, corvana):   # noqa: F811
    s, h, did, ws, user = corvana
    run = _run(s, user, did, ws)
    _save_and_project(s, run, _financial(s, did))
    store = EvidenceStore(s, ws, did)
    st, v = next(iter(_current(store, "figure:revenue:FY2023").values()))
    orig_value, orig_n = v.value_num, v.version_no
    old_s = format(orig_value.normalize(), ",f")
    new_value = orig_value + 1000
    new_s = format(new_value.normalize(), ",f")
    url = f"/api/v2/statements/{st.public_id}/correction"
    tr = lambda: client.get(f"/api/v2/statements/{st.public_id}", headers=h).json()   # noqa: E731
    events = lambda: [e for e in tr()["events"] if e["action"] == "corrected"]          # noqa: E731

    # validation
    assert client.post(url, headers=h, json={"reason": "nothing given here"}).status_code == 422
    assert client.post(url, headers=h, json={"value": "12a", "reason": "typo in the source"}).status_code == 422
    assert client.post(url, headers=h, json={"value": "1", "reason": "short"}).status_code == 422

    # 1. wording fix: the sentence states the extracted number
    r = client.post(url, headers=h, json={"text": f"Revenue FY2023 was {old_s}", "reason": "state the figure in the text"})
    assert r.status_code == 200, r.text
    n_after_text = len(tr()["versions"])

    # 2. value-only correction refused: the text would still state the old number
    r = client.post(url, headers=h, json={"value": str(new_value), "reason": "MIS total double-counts returns"})
    assert r.status_code == 422 and r.json()["code"] == "TEXT_VALUE_MISMATCH", r.text
    r = client.post(url, headers=h, json={"value": str(new_value), "text": f"Revenue FY2023 was {old_s} (restated)",
                                          "reason": "MIS total double-counts returns"})
    assert r.status_code == 422 and r.json()["code"] == "TEXT_VALUE_MISMATCH"
    assert len(tr()["versions"]) == n_after_text                          # refused corrections store nothing

    # 3. value and text corrected together
    new_text = f"Revenue FY2023 was {new_s} (corrected from the ledger)"
    r = client.post(url, headers=h, json={"value": str(new_value), "unit": "INR", "text": new_text,
                                          "reason": "MIS total double-counts returns; corrected from ledger"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["analyst_corrected"] is True and body["origin"] == "analyst" and body["unit"] == "INR"
    assert body["value"] == format(new_value.normalize(), "f") and body["text"] == new_text
    t1 = tr()
    orig = next(x for x in t1["versions"] if x["version"] == orig_n)            # original kept, unchanged
    assert orig["value"] == format(orig_value.normalize(), "f") and orig["evidence"]
    assert t1["versions"][-1]["origin"] == "analyst" and t1["versions"][-1]["created_by"] == user.id
    ev = events()
    assert len(ev) == 2 and ev[-1]["comment"].startswith("MIS total double-counts")
    assert ev[-1]["detail"]["changes"]["value"] == {"from": format(orig_value.normalize(), "f"),
                                                    "to": format(new_value.normalize(), "f")}
    assert set(ev[-1]["detail"]["changes"]) >= {"value", "text"}

    # the same correction again is a no-op: no new version, no new event
    n = len(t1["versions"])
    client.post(url, headers=h, json={"value": str(new_value), "reason": "MIS total double-counts returns again"})
    assert len(tr()["versions"]) == n and len(events()) == 2

    # qualitative text that states no number can take a value-only correction
    assert client.post(url, headers=h, json={"text": "Revenue FY2023, restated from the ledger",
                                             "reason": "drop the number from the sentence"}).status_code == 200
    assert client.post(url, headers=h, json={"value": str(new_value + 500),
                                             "reason": "second ledger adjustment applied"}).status_code == 200

    # roles: a Viewer can read but not correct
    user.role = "Viewer"
    s.commit()
    assert client.post(url, headers=h, json={"text": "Revenue restated", "reason": "viewer should be refused"}
                       ).status_code == 403
    user.role = "Analyst"
    s.commit()
    # a withdrawn statement cannot be corrected
    s.expire_all()
    store = EvidenceStore(s, ws, did)
    store.copy_version(s.get(type(st), st.id), origin="rule", change_reason="test withdraw", lifecycle="withdrawn")
    s.commit()
    r = client.post(url, headers=h, json={"text": "Revenue restated", "reason": "withdrawn should be refused"})
    assert r.status_code == 409 and r.json()["code"] == "NOT_CORRECTABLE"
