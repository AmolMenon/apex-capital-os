"""Deterministic specialist reports from validated diligence stage outputs.

Pure: no database or model access. Input is the run's checkpointed stage outputs (StageOutput), its frozen consumer
snapshot (or None) and the run id; output is one SpecialistReport per specialist. Rebuilding from the same inputs
gives the same reports (review-point keys are stable), so an analyst's resolution of a point survives a rebuild.

Confidence rules (one place, stated in each item's confidence_reason):
  statement basis evidence, cited, no issues      high    quoted from the data room
  evidence with issues (e.g. presentation only)   medium
  inference resting on citations or derivations   medium
  management claim                                low     self-reported by the company
  inference without support / unverified          low
  unavailable                                     none
  figure from a company record / third party / presentation   high / medium / low
  computed metric                                 the lowest confidence of its input figures
  metric that could not be computed               none
"""
from __future__ import annotations

from typing import Iterable, Optional

from diligence.schemas import QuoteRef, Statement, StageOutput
from specialists.schemas import (Citation, Item, LogEntry, ReviewPoint, SpecialistInput, SpecialistReport)

RANK = {"high": 3, "medium": 2, "low": 1, "none": 0}
GRADE = {v: k for k, v in RANK.items()}

CATALOG = {
    "deal": {"title": "Deal specialist", "stages": ("intake", "founders"),
             "scope": "company profile, round terms, founders and team, related parties"},
    "financial": {"title": "Financial specialist", "stages": ("business_model", "commercial", "financial"),
                  "scope": "reported figures, normalised ledger facts, computed metrics and their gaps"},
    "market": {"title": "Market Intelligence specialist", "stages": ("market", "competition"),
               "scope": "market sizes by source type, the analyst market model, competitors"},
    "consumer": {"title": "Consumer Intelligence specialist", "stages": (),
                 "scope": "the run's frozen consumer-evidence snapshot (public consumer content, rule-based)"},
    "investment": {"title": "Investment Analyst", "stages": ("risks", "red_team", "memo"),
                   "scope": "synthesis: risks, red-team objections and the recommendation, over the other four "
                            "specialists' reports"},
}
ORDER = ("deal", "financial", "market", "consumer", "investment")


# ------------------------------------------------------------------ helpers
def _cites(refs: Iterable[QuoteRef], sources: dict) -> list[Citation]:
    out = []
    for q in refs:
        src = sources.get(str(q.segment_id))
        out.append(Citation(segment_id=q.segment_id, quote=q.quote,
                            filename=getattr(src, "filename", None) if src else None,
                            anchor_label=getattr(src, "anchor_label", None) if src else None))
    return out


def _stmt_conf(st: Statement) -> tuple[str, str]:
    if st.basis == "evidence" and st.evidence and not st.issues:
        return "high", "quoted from the data room"
    if st.basis == "evidence":
        return "medium", f"cited, with issues: {', '.join(st.issues) or 'no quote'}"
    if st.basis == "management_claim":
        return "low", "self-reported by the company"
    if st.basis == "inference" and (st.evidence or st.derived_from):
        return "medium", "analyst inference resting on cited evidence or derived items"
    if st.basis == "unavailable":
        return "none", "information not in the data room"
    return "low", f"{st.basis.replace('_', ' ')} without supporting evidence"


CITATION_PROBLEMS = {"contradicted_by_citation": "A cited source says the opposite",
                     "citations_conflict": "The cited sources contradict each other",
                     "citation_misleading": "The cited source is about another subject or period"}
QUALIFIED = {"forward_looking_as_fact": "The source is forward-looking or conditional; the claim states a fact",
             "weaker_commitment": "The source commits to less than the claim says",
             "scope_overreach": "The source covers part of the population; the claim covers all of it"}

FIG_CONF = {"data_room": ("high", "taken from a company record"),
            "third_party": ("medium", "stated by a third party"),
            "presentation": ("low", "company presentation material (self-reported)")}


class _Builder:
    def __init__(self, key: str, run_id: str, outputs: dict[str, StageOutput]):
        self.key, self.run_id, self.outputs = key, run_id, outputs
        self.cat = CATALOG[key]
        self.items: list[Item] = []
        self.points: list[ReviewPoint] = []
        self.log: list[LogEntry] = []
        self.sources: dict = {}
        for o in outputs.values():
            self.sources.update(o.sources)

    def item(self, **kw) -> Item:
        it = Item(**kw)
        self.items.append(it)
        return it

    def point(self, rule: str, severity: str, reason: str, item_ids: list[str], inherited_from: str | None = None):
        key = f"{rule}:{'+'.join(item_ids) if item_ids else self.key}"
        if any(p.key == key for p in self.points):
            return
        self.points.append(ReviewPoint(key=key[:200], rule=rule, severity=severity, reason=reason[:600],
                                       item_ids=item_ids, inherited_from=inherited_from))

    def statement(self, id_: str, kind: str, st: Statement, stage: str, prefix: str = "") -> Item:
        conf, why = _stmt_conf(st)
        it = self.item(id=id_, kind=kind, text=(prefix + st.text)[:2000], basis=st.basis, confidence=conf,
                       confidence_reason=why, citations=_cites(st.evidence, self.sources),
                       derived_from=list(st.derived_from), stage=stage)
        if st.basis in ("unverified",) or "hypothesis" in st.issues:
            self.point("unverified_statement", "medium", f"Unverified statement: {st.text[:200]}", [id_])
        bad_cite = [i for i in st.issues if i in CITATION_PROBLEMS]
        if bad_cite:      # M7: the claim's own citations contradict it, conflict, or are about something else
            self.point("citation_problem", "high", f"{', '.join(CITATION_PROBLEMS[i] for i in bad_cite)}: "
                       f"{st.text[:200]}", [id_])
        qualified = [i for i in st.issues if i in QUALIFIED]
        if qualified:
            self.point("qualified_claim", "medium", f"{', '.join(QUALIFIED[i] for i in qualified)}: {st.text[:200]}",
                       [id_])
        return it

    # -------------------------------------------------------------- stage content
    def stage_content(self, stage: str, out: StageOutput) -> None:
        self.log.append(LogEntry(step=f"stage:{stage}", detail={
            "model": out.model, "findings": len(out.findings), "figures": len(out.figures),
            "statements_rejected": out.validation.statements_rejected, "refs_rejected": out.validation.refs_rejected}))
        if out.validation.statements_rejected or out.validation.refs_rejected:
            self.point("validation_removed_output", "medium",
                       f"Stage {stage}: validation removed {out.validation.statements_rejected} statements and "
                       f"{out.validation.refs_rejected} citations from the model's draft; check nothing material "
                       "was lost.", [f"stage:{stage}"])
        for p in out.profile:
            self.statement(f"{stage}:profile:{p.field}", "profile", p.statement, stage, prefix=f"{p.field}: ")
        for f in out.findings:
            it = self.statement(f.id, "finding", f.statement, stage)
            if f.importance == "high" and it.confidence == "low":
                self.point("material_low_confidence", "medium",
                           f"A high-importance finding rests on low-confidence support ({it.confidence_reason}).",
                           [f.id])
        figs = {}
        for g in out.figures:
            conf, why = FIG_CONF.get(g.source_class, ("low", f"source class {g.source_class}"))
            figs[g.id] = conf
            self.item(id=g.id, kind="figure", text=f"{g.metric} {g.period}: {g.value:,.2f} {g.unit}",
                      basis="evidence", confidence=conf, confidence_reason=why,
                      citations=_cites([g.evidence], self.sources), stage=stage)
        for mt in out.metrics:
            if mt.status == "computed":
                ins = [figs.get(i) or self._conf_of(i) for i in mt.inputs]
                conf = GRADE[min((RANK[c] for c in ins if c), default=0)]
                self.item(id=mt.id, kind="metric", text=f"{mt.name} {mt.period}: {mt.value} {mt.unit} "
                          f"(formula {mt.formula})", basis="calculation", confidence=conf,
                          confidence_reason="lowest confidence of its input figures", derived_from=list(mt.inputs),
                          stage=stage)
            else:
                self.item(id=mt.id, kind="metric", text=f"{mt.name} {mt.period}: not computed; missing "
                          f"{', '.join(mt.missing) or 'inputs'}", basis="unavailable", confidence="none",
                          confidence_reason="inputs missing", stage=stage)
        for ms in out.market_sizes:
            conf = "medium" if ms.source_type == "third_party" else "low"
            self.item(id=ms.id, kind="market_size", text=f"{ms.kind.upper()} {ms.value:,.0f} {ms.currency} "
                      f"({ms.geography}, {ms.year or 'year not stated'}; {ms.source_type.replace('_', ' ')})",
                      basis=ms.basis, confidence=conf,
                      confidence_reason="third-party estimate" if conf == "medium" else "management estimate",
                      citations=_cites([ms.evidence], self.sources), stage=stage)
            if ms.source_type != "third_party":
                self.point("management_market_size", "medium",
                           f"{ms.kind.upper()} of {ms.value:,.0f} {ms.currency} is a management estimate; compare "
                           "with an independent source or the analyst market model.", [ms.id])
        for c in out.competitors:
            self.statement(c.id, "competitor", c.positioning, stage, prefix=f"{c.name}: ")
        for p in out.people:
            self.statement(p.id, "person", p.background, stage, prefix=f"{p.name} ({p.role}): ")
        for c in out.contradictions:
            self.item(id=c.id, kind="contradiction", text=c.description, basis="evidence", confidence="medium",
                      confidence_reason="both sides cited", citations=_cites(c.evidence, self.sources),
                      derived_from=list(c.related), stage=stage)
            self.point("contradiction", "high", f"Sources disagree: {c.description[:300]}", [c.id])
        for g in out.gaps:
            self.item(id=g.id, kind="gap", text=f"{g.item}: {g.why_it_matters} Request: {g.request}",
                      basis="unavailable", confidence="none", confidence_reason="missing from the data room",
                      stage=stage)
            if g.blocking or g.critical:
                self.point("critical_gap", "critical",
                           f"{'Blocking' if g.blocking else 'Critical'} gap: {g.item}. Request: {g.request}", [g.id])
            elif g.search_status == "found_unextracted":
                self.point("unextracted_evidence", "high",
                           f"Possible evidence for '{g.item}' exists in the data room but was not extracted.", [g.id])
        for r in out.risks:
            it = self.statement(r.id, "risk", r.description, stage, prefix=f"[{r.severity}] {r.title}: ")
            if r.severity in ("critical", "high") and not r.mitigants:
                self.point("unmitigated_risk", "high", f"{r.severity.title()} risk without a mitigant: {r.title}",
                           [it.id])
        for o in out.objections:
            self.statement(o.id, "objection", o.objection, stage, prefix=f"[{o.severity}] ")
            if o.severity in ("critical", "high"):
                self.point("open_objection", "high", f"Red-team objection: {o.objection.text[:250]} "
                           f"Requested: {o.requested_action[:200]}", [o.id])

    def _conf_of(self, item_id: str) -> Optional[str]:
        for o in self.outputs.values():
            for g in o.figures:
                if g.id == item_id:
                    return FIG_CONF.get(g.source_class, ("low", ""))[0]
        return None

    def report(self, summary: str, status: str | None = None, missing: list[str] | None = None,
               inputs: list[SpecialistInput] | None = None) -> SpecialistReport:
        counts = {g: sum(1 for i in self.items if i.confidence == g) for g in ("high", "medium", "low", "none")}
        graded = [RANK[i.confidence] for i in self.items if i.kind not in ("gap", "input")]
        overall = GRADE[round(sum(graded) / len(graded))] if graded else "none"
        if any(p.severity == "critical" for p in self.points) and overall == "high":
            overall = "medium"      # a critical open point caps the overall grade
        order = {"critical": 0, "high": 1, "medium": 2}
        self.points.sort(key=lambda p: (order[p.severity], p.key))
        return SpecialistReport(specialist=self.key, title=self.cat["title"], run_id=self.run_id,
                                status=status or ("partial" if missing else "complete"),
                                stages_used=[s for s in self.cat["stages"] if s in self.outputs],
                                missing_stages=missing or [], summary=summary, items=self.items,
                                review_points=self.points, confidence=counts, overall_confidence=overall,
                                inputs=inputs or [], log=self.log)


# ------------------------------------------------------------------ specialists
def _stage_specialist(key: str, run_id: str, outputs: dict[str, StageOutput]) -> SpecialistReport:
    b = _Builder(key, run_id, outputs)
    missing = [s for s in b.cat["stages"] if s not in outputs]
    for s in b.cat["stages"]:
        if s in outputs:
            b.stage_content(s, outputs[s])
    for s in missing:
        b.point("stage_missing", "critical", f"Stage '{s}' did not complete; this report is partial.", [f"stage:{s}"])
    summaries = [outputs[s].summary.text for s in b.cat["stages"] if s in outputs and outputs[s].summary]
    summary = " ".join(summaries)[:1500] or f"{b.cat['title']}: {len(b.items)} items from {b.cat['scope']}."
    if not any(s in outputs for s in b.cat["stages"]):
        return b.report("No stage of this specialist completed.", status="unavailable", missing=missing)
    return b.report(summary, missing=missing)


def _consumer(run_id: str, consumer: Optional[dict]) -> SpecialistReport:
    b = _Builder("consumer", run_id, {})
    if not consumer:
        b.point("no_consumer_evidence", "high", "No consumer-intelligence evidence is linked to this deal; demand, "
                "satisfaction and repeat-purchase claims rest on company data only.", [])
        b.log.append(LogEntry(step="consumer_snapshot", detail={"present": False}))
        return b.report("No consumer evidence linked to this deal.", status="unavailable")
    ins = consumer.get("insights") or {}
    sample = (ins.get("sample") or {}).get("analysed_items", 0)
    b.log.append(LogEntry(step="consumer_snapshot", detail={"present": True, "analysed_items": sample,
                                                           "evidence_document_id": consumer.get("evidence_document_id")}))
    b.item(id="consumer:sample", kind="finding",
           text=f"{sample} public consumer items analysed (rule-based); "
                f"{len(consumer.get('risks') or [])} consumer risk signals raised.",
           basis="third_party_claim", confidence="low",
           confidence_reason="public consumer content: unsampled, authors unverified (rule-based)")
    for r in consumer.get("risks") or []:
        cites = [Citation(segment_id=q["segment_id"], quote=q["quote"]) for q in r.get("quotes") or []]
        b.item(id=f"consumer:{r['code']}", kind="consumer_signal", text=f"{r['title']}: {r['text']}",
               basis="third_party_claim", confidence="low",
               confidence_reason="public consumer content: unsampled, authors unverified (rule-based)",
               citations=cites)
    for code in consumer.get("risks_without_citable_quotes") or []:
        b.point("consumer_signal_uncited", "medium", f"Consumer signal {code} has no citable quote in the evidence "
                "pack; do not rely on it.", [f"consumer:{code}"])
    if sample < 30:
        b.point("consumer_sample_small", "high", f"Only {sample} consumer items analysed (minimum 30): consumer "
                "signals are anecdotal.", [])
    for g in consumer.get("coverage_gaps") or []:
        b.item(id=f"consumer:gap:{len(b.items)}", kind="gap", text=f"Not covered: {g}", basis="unavailable",
               confidence="none", confidence_reason="platform not collected")
    return b.report(f"{sample} public consumer items analysed (rule-based); {len(consumer.get('risks') or [])} "
                    "consumer risk signals with citable quotes.")


def _investment(run_id: str, outputs: dict[str, StageOutput], others: list[SpecialistReport]) -> SpecialistReport:
    b = _Builder("investment", run_id, outputs)
    missing = [s for s in b.cat["stages"] if s not in outputs]
    inputs = []
    for r in others:
        open_pts = [p for p in r.review_points if p.state == "open"]
        inputs.append(SpecialistInput(specialist=r.specialist, status=r.status,
                                      overall_confidence=r.overall_confidence, open_review_points=len(open_pts),
                                      critical_review_points=sum(1 for p in open_pts if p.severity == "critical")))
        b.item(id=f"input:{r.specialist}", kind="input",
               text=f"{r.title}: {r.status}, overall confidence {r.overall_confidence}, {len(open_pts)} open review "
                    "points", basis="specialist_report", confidence=r.overall_confidence,
               confidence_reason="the specialist's overall grade")
        for p in r.review_points:      # what blocks a decision upstream blocks it here too
            if p.severity == "critical" and p.state == "open":
                b.point(p.rule, "critical", p.reason, list(p.item_ids), inherited_from=r.specialist)
        if r.status != "complete":
            b.point("specialist_incomplete", "high", f"{r.title} is {r.status}; the synthesis lacks its input.",
                    [f"input:{r.specialist}"])
    for s in b.cat["stages"]:
        if s in outputs:
            b.stage_content(s, outputs[s])
    for s in missing:
        b.point("stage_missing", "critical", f"Stage '{s}' did not complete; no recommendation.", [f"stage:{s}"])
    memo = outputs["memo"].memo if "memo" in outputs else None
    if memo is None:
        return b.report("No recommendation: the memo stage did not complete.", status="unavailable",
                        missing=missing, inputs=inputs)
    rec_conf = "medium" if memo.conviction in ("high", "medium") else "low"
    b.item(id="recommendation", kind="recommendation",
           text=f"Recommendation: {memo.recommendation.replace('_', ' ')} (conviction {memo.conviction})"
                + (f"; capped by: {'; '.join(memo.recommendation_capped_by)}" if memo.recommendation_capped_by else ""),
           basis="rules", confidence=rec_conf,
           confidence_reason="decision rules over the specialists' validated outputs; conviction "
                             f"{memo.conviction}")
    if memo.model_recommendation != memo.recommendation:
        b.point("recommendation_capped", "high", f"The model proposed {memo.model_recommendation.replace('_', ' ')}"
                f"; the rules capped it at {memo.recommendation.replace('_', ' ')}.", ["recommendation"])
    for i, t in enumerate(memo.thesis):
        b.statement(f"thesis:{i + 1}", "thesis", t, "memo")
    crit = sum(1 for p in b.points if p.severity == "critical")
    summary = (f"Recommendation {memo.recommendation.replace('_', ' ')} with {memo.conviction} conviction, over "
               f"{len(others)} specialist reports; {crit} critical review points open.")
    return b.report(summary, missing=missing, inputs=inputs)


def build_reports(run_id: str, outputs: dict[str, StageOutput], consumer: Optional[dict]) -> dict[str, SpecialistReport]:
    reports = {k: _stage_specialist(k, run_id, outputs) for k in ("deal", "financial", "market")}
    reports["consumer"] = _consumer(run_id, consumer)
    reports["investment"] = _investment(run_id, outputs, [reports[k] for k in ("deal", "financial", "market",
                                                                               "consumer")])
    return reports
