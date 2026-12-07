"""DSG pilot: the complete synthetic workflow, end to end, behind the socket guard.
Company -> Apify-style collection (loopback mock) -> ingestion -> consumer intelligence
-> evidence pack in the data room -> ten-stage diligence -> evidence-linked IC memo."""
import pytest

import db.models as m
from tests.conftest import TestingSessionLocal
from tests.support.ci_mock import socket_guard
from tests.support.pilot_demo import SYNTHETIC_TOKEN, run_pilot


@pytest.fixture(scope="module")
def pilot(clean_db_module=None):
    from tests.conftest import _OWNER_ENGINE
    from tests.support import database as testdb
    testdb.truncate_all(_OWNER_ENGINE)
    with socket_guard() as attempts:
        out = run_pilot(TestingSessionLocal)
    assert not attempts, attempts
    return out


def test_collection_enters_the_common_pipeline_with_provenance_and_dedup(pilot):
    c = pilot["collection"]
    assert c["error"] is None and c["status"] == "partial"                  # partial: one item was excluded
    s0 = TestingSessionLocal()
    assert s0.query(m.CIBatch).one().error_codes == {"excluded_term": 1}
    s0.close()
    assert c["gaps"].get("apify_out_of_scope_item_dropped") == 1          # the Instagram record never enters
    s = TestingSessionLocal()
    items = s.query(m.CIItem).all()
    assert items and all(i.discovered_via == "apify:apexsynthetic~youtube-comments@1.0.0" for i in items)
    assert all(i.url.startswith("https://www.youtube.com/") for i in items)
    assert s.query(m.CIBatch).one().duplicates >= 1                        # exact repeat counted once
    assert not any("solar" in (i.text or "") for i in items)               # exclude term vetoed
    (ledger,) = pilot["apify_ledger"]                                     # an existing dataset was read:
    assert ledger["status"] == "SUCCEEDED" and ledger["cap"] == 0.0 and ledger["run"] is None   # nothing started
    s.close()


def test_consumer_intelligence_is_generated_with_exact_quotes(pilot):
    ins = pilot["insights"]
    assert pilot["analysis"]["analysed"] >= 30
    assert ins["complaints"]["packaging"]["items"] >= 5
    assert ins["complaints"]["health"]["independent_authors"] >= 3
    assert ins["switching"]["to"].get("Avenly", 0) >= 3
    assert ins["repurchase"]["items"] >= 2 and ins["purchase_intent"]["items"] >= 2
    assert "Avenly" in ins["competitors"] and "#BrightleafMornings" in ins["campaigns"]
    assert "Brightleaf Barista" in ins["products"]
    ex = ins["complaints"]["packaging"]["examples"][0]
    assert ex["url"].startswith("https://www.youtube.com/watch?v=") and "leak" in ex["text"].lower()
    assert ins["method"].startswith("Rule-based")


def test_consumer_findings_enter_diligence_as_cited_hypotheses_that_never_cap_alone(pilot):
    assert pilot["run"]["status"] == "succeeded"
    assert {"ci_complaints_packaging", "ci_complaints_health", "ci_switching"} <= set(pilot["snapshot_risks"])
    ci_risks = [r for r in pilot["risks"] if (r.get("rule") or "").startswith("ci_")]
    assert {r["rule"] for r in ci_risks} >= {"ci_complaints_packaging", "ci_complaints_health"}
    for r in ci_risks:
        assert r["description"]["evidence"], r                              # re-verified quotes from the pack
        assert {"public_consumer_source", "hypothesis"} <= set(r["description"]["issues"])
        assert r["description"]["text"].startswith("Hypothesis to verify")
        assert r["severity"] in ("low", "medium")                           # leads, not measurements
    memo = pilot["memo"]
    reasons = " ".join(memo["recommendation_capped_by"])
    assert not any(f"({r['id']})" in reasons for r in ci_risks)           # never a gate on their own
    assert any("Verify consumer hypothesis: Consumer complaints about health" in q and "adverse-reaction" in q
               for q in memo["open_questions"])


def test_ic_memo_is_evidence_linked_and_labels_consumer_evidence(pilot):
    md = pilot["memo_markdown"]
    assert "## 9a. Consumer intelligence (public consumer evidence)" in md
    assert "apex-consumer-evidence-brightleaf.docx" in md                  # consumer quotes cite the pack
    assert "https://www.youtube.com/watch?v=" in md
    assert "Rule-based lexicon v2" in md and "Coverage gap" in md
    assert SYNTHETIC_TOKEN not in md


def test_consumer_comments_never_become_financial_figures_or_facts(pilot):
    s = TestingSessionLocal()
    run = s.query(m.DiligenceRun).one()
    rows = {r.stage: r.output for r in s.query(m.DiligenceStageResult).filter_by(run_id=run.id)}
    pack_segments = {k for o in rows.values() for k, src in o["sources"].items() if src["source_class"] ==
                     "public_consumer"}
    assert pack_segments
    for o in rows.values():
        for f in o["figures"]:
            assert str(f["evidence"]["segment_id"]) not in pack_segments
        for f in o["findings"]:
            ev = {str(q["segment_id"]) for q in f["statement"]["evidence"]}
            if ev and ev <= pack_segments:
                assert "public_consumer_source" in f["statement"]["issues"]
    snap = s.query(m.DiligenceConsumerSnapshot).one()
    assert snap.run_id == run.id and snap.snapshot["evidence_document_id"]
    s.close()


def test_consumer_signals_enter_the_evidence_store_as_hypotheses_from_a_low_reliability_source(pilot):
    """Report platform Phase 1: public consumer comments are third-party, low-reliability
    evidence; the risks drawn from them are hypotheses, never facts."""
    s = TestingSessionLocal()
    try:
        from evidence.store import EvidenceStore

        run = s.query(m.DiligenceRun).one()
        store = EvidenceStore(s, run.workspace_id, run.decision_id)
        cur = store.latest_many()
        health = next(st for st in store.statements() if st.stmt_key == "risk:ci_complaints_health")
        v = cur[health.id]
        assert v.classification == "hypothesis" and v.origin == "consumer"
        (e, *_) = store.evidence_of([v.id])[v.id]
        src = s.get(m.EvSource, e.source_id)
        assert (src.kind, src.provenance, src.reliability) == ("consumer_pack", "public_consumer", "low")
        assert not any(cur[st.id].classification == "verified_fact" for st in store.statements()
                       for ev in store.evidence_of([cur[st.id].id]).get(cur[st.id].id, [])
                       if s.get(m.EvSource, ev.source_id).kind == "consumer_pack")
    finally:
        s.close()
