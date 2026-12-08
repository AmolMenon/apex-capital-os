"""Completeness engine: the diligence coverage matrix, deal completeness and the prioritised
information request list, computed from the evidence store (never from keywords alone).

Requirements = the playbook's stage requirements + its coverage questions (one list). For each:

  status (first matching rule):
    not_applicable        an analyst marked it N/A (audited; reversible)
    verification_pending  answered, but an answer is disputed (contradicted by equal or more
                          reliable evidence) or not verified to the level required
                          (needs=record: a company record; needs=independent: not self-reported)
    incomplete            answered but stale (latest period older than allowed), or the analysis
                          the requirement needs could not be done (e.g. a metric missing inputs),
                          or only partly answered, or not found anywhere in the data room
    analysed              answered, verified to the required level, current, analysis done
    extraction_pending    not answered, the workstream has run, and an exhaustive scan finds
                          possible evidence that was not extracted: analyst review
    evidence_found        not answered, the workstream has not run yet, possible evidence exists
    not_started           not answered, the workstream has not run yet, nothing found yet

  A keyword hit can only ever produce evidence_found / extraction_pending; never analysed.

Impact on the decision: blocking (playbook blocks_investment), condition (critical),
material (other required), informational (optional).
"""
from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Optional

from agent_runtime.common import utcnow
from db.models import DiligenceRun, DiligenceStageResult, EvAssessment, EvCoverage, EvEvent
from diligence.playbook import CoverageQuestion, Playbook, load_playbook
from evidence.store import EvidenceStore

FACT_CLASSES = ("verified_fact", "management_claim", "third_party_claim")
OK_VERIFICATION = ("source_verified", "analyst_verified")
PRIORITY = {"blocking": 1, "condition": 2, "material": 3, "informational": 4}
MAT = {"critical": 1, "high": 2, "medium": 3, "low": 4}


def requirements(pb: Playbook) -> list[CoverageQuestion]:
    out = []
    for s in pb.stages:
        for r in s.required:
            out.append(CoverageQuestion(
                id=r.id, stage=s.id, question=r.description, required=True,
                materiality=r.materiality or ("critical" if r.critical else "medium"), criteria=r.satisfied_by,
                analysis=r.analysis, needs="record" if r.records_only else r.needs, probe_terms=r.probe_terms,
                blocks_investment=r.blocks_investment, max_period_age_years=r.max_period_age_years))
    return out + list(pb.coverage_questions)


def _impact(q: CoverageQuestion) -> str:
    if q.blocks_investment:
        return "blocking"
    if q.materiality == "critical":
        return "condition"
    return "material" if q.required else "informational"


def _year(period: Optional[str]) -> Optional[int]:
    m = re.search(r"(\d{4})", period or "")
    return int(m.group(1)) if m else None


class _Deal:
    """Current statements of a deal, indexed for criteria evaluation."""

    def __init__(self, store: EvidenceStore):
        self.store = store
        self.st = {s.id: s for s in store.statements()}
        self.cur = {sid: v for sid, v in store.latest_many().items()
                    if v.lifecycle == "active" and v.verification != "rejected"}
        links = store.links()
        self.contra: dict[int, set[int]] = {}
        self.challenged: set[int] = set()
        for ln in links:
            if ln.relation == "contradicts":
                self.contra.setdefault(ln.from_statement_id, set()).add(ln.to_statement_id)
                self.contra.setdefault(ln.to_statement_id, set()).add(ln.from_statement_id)
            if ln.relation == "challenges":
                self.challenged.add(ln.to_statement_id)

    def without(self, ids) -> "_Deal":
        """The same deal with some statements set aside (e.g. disputed ones)."""
        d = object.__new__(_Deal)
        d.__dict__.update(self.__dict__)
        d.cur = {k: v for k, v in self.cur.items() if k not in set(ids)}
        return d

    def of(self, kind: str, **kw) -> list[int]:
        out = []
        for sid, v in self.cur.items():
            s = self.st[sid]
            if s.kind != kind or v.classification == "unavailable":
                continue
            if any(getattr(s, k) != val for k, val in kw.items()):
                continue
            out.append(sid)
        return out

    def metric(self, name: str) -> tuple[list[int], list[int]]:
        """(computed, unavailable) metric statements of that name."""
        comp, unav = [], []
        for sid, v in self.store.latest_many().items():
            s = self.st.get(sid)
            if s is None or s.kind != "metric" or s.metric != name or v.lifecycle != "active":
                continue
            (unav if v.classification == "unavailable" else comp).append(sid)
        return comp, unav


def _criteria(deal: _Deal, crit: dict, stage: str) -> tuple[bool, list[int]]:
    """(all satisfied, answering statements). Partial answers return False with the answers found."""
    ok, ans = True, []
    for key, want in crit.items():
        found: list[int] = []
        if key in ("figures", "figures_any"):
            per = {m: deal.of("figure", metric=m) for m in want}
            found = [i for v in per.values() for i in v]
            sat = all(per.values()) if key == "figures" else any(per.values())
        elif key == "profile":
            fields = {deal.cur[i].attributes.get("field"): i for i in deal.of("profile")}
            found = [fields[f] for f in want if f in fields]
            sat = all(f in fields for f in want)
        elif key == "market_sizes":
            found = [i for i in deal.of("market_size") if deal.st[i].metric in want]
            sat = set(want) <= {deal.st[i].metric for i in found}
        elif key == "market_sizes_third_party":
            found = [i for i in deal.of("market_size") if deal.cur[i].classification == "third_party_claim"
                     or (deal.cur[i].attributes or {}).get("source_type") == "third_party"
                     # an analyst bottom-up model whose drivers rest on no management claim (diligence/ledger.py)
                     or (deal.cur[i].classification == "analyst_calculation"
                         and (deal.cur[i].attributes or {}).get("independent") is True)]
            sat = len(found) >= want
        elif key in ("competitors", "people"):
            found = deal.of({"competitors": "competitor", "people": "person"}[key])
            sat = len(found) >= want
        elif key == "findings":
            found = [i for i in deal.of("finding") if deal.cur[i].stage == stage
                     and deal.cur[i].classification in FACT_CLASSES]
            sat = len(found) >= want
        elif key == "metrics":
            found = [i for m in want for i in deal.metric(m)[0]]
            sat = all(deal.metric(m)[0] for m in want)
        elif key == "kinds":
            sat = True
            for kind, n in want.items():
                got = deal.of(kind)
                found += got
                sat = sat and len(got) >= n
        else:
            raise ValueError(f"unknown coverage criterion {key!r}")
        ans += found
        ok = ok and sat
    return ok, list(dict.fromkeys(ans))


def _analysis(deal: _Deal, analysis: dict, answers: list[int]) -> tuple[bool, list[str]]:
    reasons = []
    for key, want in analysis.items():
        if key in ("metrics", "metrics_any"):
            done = {m: bool(deal.metric(m)[0]) for m in want}
            sat = all(done.values()) if key == "metrics" else any(done.values())
            if not sat:
                for m in want:
                    if not done[m]:
                        unav = deal.metric(m)[1]
                        missing = deal.store.latest_many(unav)
                        why = "; ".join(", ".join(v.attributes.get("missing") or []) or v.text
                                        for v in missing.values()) or "no inputs in the data room"
                        reasons.append(f"analysis_incomplete: {m} not computed (missing: {why})")
        elif key == "pillars_challenged":
            unchallenged = [i for i in answers if deal.st[i].kind == "thesis_pillar" and i not in deal.challenged]
            if unchallenged:
                reasons.append(f"analysis_incomplete: {len(unchallenged)} thesis pillar(s) not challenged")
        else:
            raise ValueError(f"unknown analysis criterion {key!r}")
    return not reasons, reasons


def _verified(deal: _Deal, needs: str, answers: list[int]) -> tuple[bool, list[str]]:
    vs = [deal.cur[i] for i in answers if deal.cur[i].classification in FACT_CLASSES]
    if not vs:
        return True, []
    reasons = []
    if any(v.verification not in OK_VERIFICATION for v in vs):
        reasons.append("unverified: an answering statement is not verified against its source")
    if needs == "record" and not any(v.classification == "verified_fact" or v.verification == "analyst_verified"
                                     for v in vs):
        reasons.append("needs_record: only management or third-party claims; no company record")
    if needs == "independent" and all(v.classification == "management_claim" and v.verification != "analyst_verified"
                                      for v in vs):
        reasons.append("needs_independent_verification: only self-reported (management claim)")
    return not reasons, reasons


def assess(db, workspace_id: int, decision_id: int, playbook_id: str, *, run: DiligenceRun | None = None,
           actor: str = "system", clock=utcnow, scan=None) -> EvAssessment:
    """Compute and persist one coverage assessment (insert-only)."""
    from docintel.retrieval import scan_terms

    pb = load_playbook(playbook_id)
    store = EvidenceStore(db, workspace_id, decision_id, clock=clock)
    store.lock()
    deal = _Deal(store)
    if run is None:
        run = (db.query(DiligenceRun).filter_by(workspace_id=workspace_id, decision_id=decision_id)
               .order_by(DiligenceRun.id.desc()).first())
    stages_done = {r.stage for r in db.query(DiligenceStageResult).filter_by(run_id=run.id)} if run else set()
    overrides = _overrides(db, workspace_id, decision_id)
    today: date = clock().date()
    scan = scan or (lambda terms: scan_terms(db, workspace_id=workspace_id, decision_id=decision_id, terms=terms,
                                             limit=10))
    rows = []
    for q in requirements(pb):
        rows.append(_row(q, deal, stages_done, overrides.get(q.id), today, scan))
    fingerprint = _fingerprint(rows, deal)
    prev = latest_assessment(db, workspace_id, decision_id)
    if prev is not None and (prev.summary or {}).get("fingerprint") == fingerprint and \
            prev.playbook == f"{pb.id}@{pb.version}":
        return prev                       # nothing changed: no new snapshot
    required_open = [r for r in rows if r["required"] and r["status"] not in ("analysed", "not_applicable")]
    summary = {"by_status": {}, "required": sum(r["required"] for r in rows), "required_open": len(required_open),
               "blocking_open": sum(r["impact"] == "blocking" for r in required_open),
               "analyst_action_required": sum(r["analyst_action_required"] for r in rows), "fingerprint": fingerprint}
    for r in rows:
        summary["by_status"][r["status"]] = summary["by_status"].get(r["status"], 0) + 1
    a = EvAssessment(public_id=str(uuid.uuid4()), workspace_id=workspace_id, decision_id=decision_id,
                     run_id=run.id if run else None, playbook=f"{pb.id}@{pb.version}",
                     status="incomplete" if required_open else "complete", summary=summary, actor=actor[:80],
                     created_at=clock())
    db.add(a)
    db.flush()
    pub = {sid: deal.st[sid].public_id for sid in deal.st}
    for r in rows:
        db.add(EvCoverage(workspace_id=workspace_id, assessment_id=a.id, requirement_key=r["key"],
                          workstream=r["workstream"], question=r["question"][:400], required=r["required"],
                          materiality=r["materiality"], impact=r["impact"], status=r["status"],
                          evidence_found=r["evidence_found"], extracted=r["extracted"], verified=r["verified"],
                          contradicted=r["contradicted"], analysed=r["analysed"],
                          analyst_action_required=r["analyst_action_required"], reasons=r["reasons"],
                          answer_statements=[pub[i] for i in r["answers"]],
                          candidate_locations=r["candidates"], request=r["request"], created_at=clock()))
    db.flush()
    return a


def _fingerprint(rows: list[dict], deal: "_Deal") -> str:
    import hashlib
    import json

    stable = [{k: (sorted(deal.st[i].public_id for i in r["answers"]) if k == "answers" else r[k])
               for k in sorted(r)} for r in rows]
    return hashlib.sha256(json.dumps(stable, sort_keys=True, default=str).encode()).hexdigest()


def _overrides(db, ws: int, dec: int) -> dict[str, EvEvent]:
    out: dict[str, EvEvent] = {}
    for e in (db.query(EvEvent).filter(EvEvent.workspace_id == ws, EvEvent.decision_id == dec,
                                       EvEvent.action.in_(("requirement_not_applicable", "requirement_reinstated")))
              .order_by(EvEvent.id)):
        out[e.requirement_key] = e
    return {k: e for k, e in out.items() if e.action == "requirement_not_applicable"}


def _row(q: CoverageQuestion, deal: _Deal, stages_done: set[str], override, today: date, scan) -> dict:
    r = {"key": q.id, "workstream": q.stage, "question": q.question, "required": q.required,
         "materiality": q.materiality, "impact": _impact(q), "evidence_found": False, "extracted": False,
         "verified": False, "contradicted": False, "analysed": False, "analyst_action_required": False,
         "reasons": [], "answers": [], "candidates": [], "request": None}
    satisfied, answers = _criteria(deal, q.criteria, q.stage)
    r["answers"] = answers
    r["extracted"] = r["evidence_found"] = bool(answers)
    if override is not None:
        r.update(status="not_applicable", reasons=[f"not_applicable: {override.comment or ''}".strip()])
        return r
    # A disputed answer blocks only if nothing undisputed answers the same thing (same kind,
    # metric and period): a disputed deck figure next to a sound company record is a
    # discrepancy to explain, not a gap in the evidence.
    # A disputed answer blocks the requirement when nothing more reliable stands against it: every
    # statement contradicting it is itself disputed (two sources of equal reliability disagree), or an
    # analyst disputed it. A deck figure disputed by a sound company record does not block: the record
    # answers the question and the deck's discrepancy becomes a reconciliation request.
    all_disputed = [i for i in answers if deal.cur[i].verification == "disputed"]
    disputed = [i for i in all_disputed
                if not deal.contra.get(i) or all(deal.cur.get(j) is None or deal.cur[j].verification == "disputed"
                                                 for j in deal.contra[i])]
    lower_conflict = [i for i in answers if i not in disputed and
                      (i in deal.contra or deal.cur[i].verification == "disputed")]
    r["contradicted"] = bool(disputed or lower_conflict)
    review = [i for i in answers if (deal.cur[i].attributes or {}).get("analyst_review_required")]
    if satisfied:
        verified, vreasons = _verified(deal, q.needs, [i for i in answers if i not in all_disputed] or answers)
        r["verified"] = verified and not disputed
        analysed, areasons = _analysis(deal, q.analysis, answers)
        stale = _stale(deal, q, answers, today)
        if disputed:
            keys = sorted(deal.st[i].stmt_key for i in disputed)
            r["status"] = "verification_pending"
            r["reasons"] = [f"contradicted: {', '.join(keys)} disputed by equal or more reliable evidence"]
            r["request"] = _req("reconciliation", "company", f"Reconcile the conflicting sources for: {q.question}.")
        elif not verified:
            r["status"], r["reasons"] = "verification_pending", vreasons
            r["request"] = _req("verification", "company",
                                f"Provide a primary record or independent evidence that verifies: {q.question}.")
        elif stale:
            r["status"], r["reasons"] = "incomplete", [stale]
            r["request"] = _req("company_request", "company", f"Provide current information for: {q.question} "
                                                              f"({stale.split(': ', 1)[1]}).")
        elif not analysed:
            r["status"], r["reasons"] = "incomplete", areasons
            r["request"] = _req("company_request", "company",
                                f"Provide the inputs needed to complete the analysis for: {q.question} "
                                f"({'; '.join(x.split(': ', 1)[1] for x in areasons)}).")
        else:
            r["status"], r["analysed"] = "analysed", True
            if lower_conflict:
                keys = sorted({deal.st[j].stmt_key for i in lower_conflict for j in deal.contra.get(i, set()) | {i}
                               if deal.cur.get(j) is not None and deal.cur[j].verification == "disputed"})
                r["reasons"] = ["contradicted_by_less_reliable_source: " + ", ".join(keys)]
                r["request"] = _req("reconciliation", "company",
                                    f"Explain the discrepancy between the company's own materials and better-sourced "
                                    f"evidence for: {q.question}.")
    else:
        hits = scan(q.probe_terms) if q.probe_terms else {"matches": [], "documents_searched": 0}
        r["candidates"] = list(dict.fromkeys(f"{m['filename']} {m['anchor_label']}".strip()
                                             for m in hits["matches"]))[:5]
        if answers:
            r["status"], r["reasons"] = "incomplete", ["partial: only part of the requirement is answered"]
            r["request"] = _req("company_request", "company", f"Provide the rest of: {q.question}.")
        elif r["candidates"]:
            r["evidence_found"] = True
            if q.stage in stages_done:
                r["status"] = "extraction_pending"
                r["reasons"] = ["found_unextracted: possible evidence present but no validated statement extracted"]
                r["request"] = _req("analyst_review", "analyst",
                                    f"Review {'; '.join(r['candidates'][:3])} and record whether it answers: "
                                    f"{q.question}.")
            else:
                r["status"], r["reasons"] = "evidence_found", ["workstream not yet run"]
        elif q.stage in stages_done:
            r["status"] = "incomplete"
            r["reasons"] = [f"not_found: not in any of the {hits.get('documents_searched', 0)} documents searched"
                            if q.probe_terms else "not_found: no validated statement answers it"]
            r["request"] = _req("company_request", "company", f"Provide: {q.question}.")
        else:
            r["status"], r["reasons"] = "not_started", ["workstream not yet run"]
    r["analyst_action_required"] = r["status"] in ("extraction_pending", "verification_pending", "evidence_found") \
        or r["contradicted"] or bool(review)
    if review:
        r["reasons"].append("analyst_review_required: extraction changed after an analyst correction")
    if r["request"]:
        r["request"]["priority"] = PRIORITY[r["impact"]] * 10 + MAT[q.materiality]
        r["request"]["requirement"] = q.id
        r["request"]["impact"] = r["impact"]
    return r


def _req(kind: str, to: str, text: str) -> dict:
    return {"type": kind, "to": to, "text": text}


def _stale(deal: _Deal, q: CoverageQuestion, answers: list[int], today: date) -> Optional[str]:
    if q.max_period_age_years is None:
        return None
    years = [y for y in (_year(deal.cur[i].period) for i in answers) if y]
    if not years:
        return None
    latest = max(years)
    if today.year - latest > q.max_period_age_years:
        return f"outdated: latest period is {latest}, more than {q.max_period_age_years} year(s) old"
    return None


def latest_assessment(db, workspace_id: int, decision_id: int) -> Optional[EvAssessment]:
    return (db.query(EvAssessment).filter_by(workspace_id=workspace_id, decision_id=decision_id)
            .order_by(EvAssessment.id.desc()).first())


def matrix(db, a: EvAssessment) -> list[EvCoverage]:
    return db.query(EvCoverage).filter_by(workspace_id=a.workspace_id, assessment_id=a.id).order_by(EvCoverage.id).all()


def information_requests(db, a: EvAssessment) -> list[dict]:
    reqs, seen = [], set()
    for c in matrix(db, a):
        if c.request and c.request["text"] not in seen:
            seen.add(c.request["text"])
            reqs.append({**c.request, "status": c.status, "question": c.question})
    return sorted(reqs, key=lambda r: (r["priority"], r["requirement"]))
