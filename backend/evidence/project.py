"""Projection of validated diligence stage outputs into the evidence store.

Runs inside the transaction that saves a stage result, so the store and the run's
insert-only stage record never disagree. Only validated items are projected (the stage
validator has already verified every quote verbatim against hash-checked source text).

Statement identity (stmt_key) is chosen so that re-running a workflow, or re-running it after a
document is re-uploaded, produces new VERSIONS of the same statements rather than new
statements: figures are keyed by metric, period and logical document (not document version);
metrics by name and period; risks by rule or title; gaps by requirement id; findings by stage,
topic and ordinal. Statements of a stage that a later run no longer produces are not deleted:
they receive a "withdrawn" version.

Link conventions (from -> to):
  derived_from  calculation / interpretation -> the statement it rests on
  risk_basis    risk -> the statement that creates it
  supports      evidence statement -> claim or thesis pillar it supports
  challenges    objection or counter-evidence -> the statement it challenges
  mitigates     mitigant -> risk
  contradicts / corroborates / related   symmetric (stored once, lower id first)
"""
from __future__ import annotations

import re
from decimal import Decimal
from itertools import combinations

from diligence.playbook import STAGE_ORDER
from diligence.schemas import QuoteRef, Statement, StageOutput
from evidence import classify as C
from evidence.store import EvidenceStore, sha

MODULE = {"intake": "company", "business_model": "business", "market": "market", "competition": "competition",
          "commercial": "commercial", "financial": "financial", "founders": "founders", "risks": "risk",
          "red_team": "red_team", "memo": "thesis"}
# statements that state something about the world (sides of a contradiction), as opposed to
# judgements about it (risks, objections, responses, thesis, rationale, recommendation)
FACT_KINDS = ("figure", "market_size", "finding", "profile", "competitor", "person")
METRICS_FINAL_STAGE = "financial"
EXTRACTED_ORIGINS = ("extraction", "rule", "calculation", "consumer")
FIGURE_TOLERANCE = Decimal("0.01")
REC = {"invest": "Invest", "invest_with_conditions": "Invest, subject to conditions",
       "further_diligence": "Further diligence required", "pass": "Pass"}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60] or "x"


def project_stage(db, run, stage: str, output: dict) -> dict:
    p = _Projector(db, run, stage, StageOutput.model_validate(output))
    p.store.lock()
    counts = p.run()
    if counts["new_versions"] or counts["links"]:   # audit genuine changes only
        p.store.event("stage_projected", f"run:{run.public_id}", detail={"stage": stage, **counts})
    return counts


def _dec(v):
    """A driver value as a number, when it is one (a driver can also be text)."""
    try:
        return Decimal(str(v)) if v is not None else None
    except Exception:  # noqa: BLE001 - InvalidOperation and friends: keep it as text only
        return None


class _Projector:
    def __init__(self, db, run, stage: str, out: StageOutput):
        self.db, self.run_, self.stage, self.out = db, run, stage, out
        self.store = EvidenceStore(db, run.workspace_id, run.decision_id)
        self.items = self.store.run_items(run.id)        # item id -> statement id (this run, all stages)
        self.touched: set[int] = set()
        self.counts = {"statements": 0, "new_versions": 0, "links": 0}

    # ------------------------------------------------------------------ helpers
    def ev(self, refs: list[QuoteRef], role: str = "supports") -> list[dict]:
        out = []
        for q in refs:
            src = self.out.sources.get(str(q.segment_id))
            if src is None:
                continue
            source = self.store.source_for_version(src.version_id, src.source_class)
            anchor, label = self.store.segment_anchor(q.segment_id)
            out.append({"source": source, "segment_id": q.segment_id, "anchor": anchor,
                        "anchor_label": label or src.anchor_label, "quote": q.quote, "quote_verified": True,
                        "role": role, "_prov": C.effective_provenance(source.provenance, src.source_class),
                        "_doc": src.document_id, "_file": src.filename})
        return out

    @staticmethod
    def provs(evs: list[dict]) -> list[str]:
        return [e["_prov"] for e in evs]

    def put(self, item_id: str | None, key: str, *, kind: str, text_: str, classification: str,
            evidence: list[dict] | None = None, verification: str | None = None, subject: str = "company",
            metric: str | None = None, period: str | None = None, value=None, unit: str | None = None,
            currency: str | None = None, attributes: dict | None = None, origin: str = "extraction"):
        evidence = evidence or []
        st = self.store.statement(key, kind=kind, module=MODULE.get(self.stage, "general"), subject=subject,
                                  metric=metric, period=period,
                                  created_by_kind={"extraction": "extraction", "consumer": "extraction"}.get(origin, origin))
        verification = verification or C.initial_verification(classification, bool(evidence))
        prev = self.store.latest(st.id)
        if prev is not None and prev.run_id == self.run_.id and prev.stage in STAGE_ORDER and \
                STAGE_ORDER.index(prev.stage) > STAGE_ORDER.index(self.stage):
            # within one run a later stage's version wins (e.g. metrics recomputed by the financial
            # stage with complete inputs); re-projecting an earlier stage must not regress it
            if item_id:
                self.store.map_item(self.run_.id, item_id, st, prev)
                self.items[item_id] = st.id
            self.touched.add(st.id)
            return st
        v, created = self.store.write(
            st, text_=text_, classification=classification, verification=verification, origin=origin,
            evidence=[{k: e[k] for k in e if not k.startswith("_")} for e in evidence], value=value, unit=unit,
            currency=currency, period=period, run_id=self.run_.id, stage=self.stage, item_id=item_id,
            attributes=attributes or {}, change_reason=f"recorded by diligence run {self.run_.public_id} ({self.stage})")
        if item_id:
            self.store.map_item(self.run_.id, item_id, st, v)
            self.items[item_id] = st.id
        self.touched.add(st.id)
        self.counts["statements"] += 1
        self.counts["new_versions"] += int(created)
        return st

    def link(self, a: int | None, b: int | None, relation: str, origin: str = "extraction", note: str | None = None):
        if a is None or b is None or a == b:
            return
        if relation in ("contradicts", "corroborates", "related"):
            a, b = min(a, b), max(a, b)
        if self.store.link(a, b, relation, origin=origin, run_id=self.run_.id, note=note) is not None \
                and self.store.link_created:
            self.counts["links"] += 1

    def stmt_class(self, s: Statement, evs: list[dict]) -> str:
        return C.classify(s.basis, self.provs(evs), s.issues)

    def derived(self, st, ids: list[str], relation: str = "derived_from"):
        for i in ids:
            self.link(st.id, self.items.get(i), relation)

    # ------------------------------------------------------------------ main
    def run(self) -> dict:
        o = self.out
        for p in o.profile:
            evs = self.ev(p.statement.evidence)
            st = self.put(f"profile:{p.field}", f"profile:{p.field}", kind="profile", text_=p.statement.text,
                          classification=self.stmt_class(p.statement, evs), evidence=evs,
                          attributes={"field": p.field, "issues": p.statement.issues})
            self.derived(st, p.statement.derived_from)
        for f in o.figures:
            evs = self.ev([f.evidence])
            doc = evs[0]["_doc"] if evs else "unknown"
            self.put(f.id, f"figure:{f.metric}:{f.period}:{doc}", kind="figure", metric=f.metric, period=f.period,
                     text_=f"{f.metric} {f.period}: {f.value:g} ({evs[0]['_file'] if evs else 'unknown source'})",
                     classification=C.classify("evidence", self.provs(evs)), evidence=evs, value=f.value, unit=f.unit,
                     attributes={"source_class": f.source_class,
                                 **({"ledger_fact": f.ledger_fact} if f.ledger_fact else {})})
        if self.stage == METRICS_FINAL_STAGE:
            # Earlier stages compute provisional metrics over the figures extracted so far (e.g. CAC is
            # "unavailable" in the commercial stage because marketing spend is extracted later). The
            # financial stage recomputes every metric over the complete figure set; only those are
            # analyst calculations of record.
            for m in o.metrics:
                self._metric(m)
            self._backfill_metric_references()
        for s in o.market_sizes:
            evs = self.ev([s.evidence])
            doc = evs[0]["_doc"] if evs else "unknown"
            if s.source_type == "management_estimate" or s.basis == "management_claim":
                cls = "management_claim"
            elif s.source_type == "third_party":
                cls = "third_party_claim"          # a study's estimate, however the upload was tagged
            else:
                cls = C.classify("evidence", self.provs(evs))
            self.put(s.id, f"market:{s.kind}:{slug(s.geography)}:{s.year}:{doc}", kind="market_size", metric=s.kind,
                     period=str(s.year) if s.year else None,
                     text_=f"{s.kind.upper()} {s.geography} {s.year or ''}: {s.value:,.0f} {s.currency} ({s.source_type})",
                     classification=cls, evidence=evs, value=s.value, currency=s.currency,
                     attributes={"source_type": s.source_type, "geography": s.geography})
        for c in o.competitors:
            evs = self.ev(c.positioning.evidence)
            self.put(c.id, f"competitor:{slug(c.name)}", kind="competitor", subject=f"competitor:{c.name}",
                     text_=f"{c.name}: {c.positioning.text}", classification=self.stmt_class(c.positioning, evs),
                     evidence=evs, attributes={"name": c.name})
        for p in o.people:
            evs = self.ev(p.background.evidence)
            self.put(p.id, f"person:{slug(p.name)}", kind="person", subject=f"person:{p.name}",
                     text_=f"{p.name} ({p.role}): {p.background.text}", classification=self.stmt_class(p.background, evs),
                     evidence=evs, attributes={"name": p.name, "role": p.role})
        seen_topics: dict[str, int] = {}
        for f in o.findings:
            n = seen_topics[f.topic] = seen_topics.get(f.topic, 0) + 1
            evs = self.ev(f.statement.evidence)
            st = self.put(f.id, f"finding:{self.stage}:{slug(f.topic)}:{n}", kind="finding",
                          text_=f.statement.text, classification=self.stmt_class(f.statement, evs), evidence=evs,
                          attributes={"topic": f.topic, "signal": f.signal, "importance": f.importance,
                                      "issues": f.statement.issues})
            self.derived(st, f.statement.derived_from)
        for c in o.contradictions:
            self._contradiction(c)
        for g in o.gaps:
            self.put(g.id, f"gap:{g.id}", kind="gap", classification="unavailable", text_=f"{g.item}: {g.why_it_matters}",
                     attributes={"item": g.item, "request": g.request, "critical": g.critical, "blocking": g.blocking,
                                 "origin": g.origin, "search_status": g.search_status,
                                 "searched_documents": g.searched_documents,
                                 "candidate_locations": g.candidate_locations},
                     origin="consumer" if g.origin == "consumer" else ("rule" if g.origin != "analysis" else "extraction"))
        for r in o.risks:
            self._risk(r)
        for x in o.objections:
            evs = self.ev(x.objection.evidence)
            target = self.items.get(x.target_id)
            st = self.put(x.id, f"objection:{x.target_id}:{sha(x.objection.text)[:12]}", kind="objection",
                          text_=x.objection.text, classification="analyst_interpretation"
                          if x.objection.basis != "unverified" else "hypothesis", evidence=evs,
                          origin="rule" if x.origin == "deterministic" else "extraction",
                          attributes={"severity": x.severity, "requested_action": x.requested_action,
                                      "target_id": x.target_id, "origin": x.origin})
            self.link(st.id, target, "challenges")
            self.derived(st, x.objection.derived_from)
        if self.stage == "market":
            self._market_models()
        if o.memo:
            self._memo()
        self._figure_relations()
        self._disputes()
        self._withdraw_unreproduced()
        return self.counts

    # ------------------------------------------------------------------ kinds
    def _market_models(self):
        """The analyst's market models frozen with the run (diligence/ledger.py): each driver as a statement (an
        analyst assumption, or a third-party / management / data-room input as the analyst sourced it, unverified
        because no document quote backs it), and the bottom-up TAM/SAM/SOM as analyst calculations derived from
        them."""
        from db.models import DiligenceLedgerSnapshot

        snap = self.db.query(DiligenceLedgerSnapshot).filter_by(run_id=self.run_.id).first()
        for mm in ((snap.snapshot if snap else None) or {}).get("market_models") or []:
            base = f"market_model:{slug(mm['name'])}"
            drivers = []
            for d in mm["drivers"]:
                cls = {"analyst_assumption": "assumption", "management_claim": "management_claim",
                       "third_party": "third_party_claim", "public_record": "third_party_claim"}.get(d["basis"],
                                                                                              "analyst_interpretation")
                st = self.put(None, f"{base}:driver:{slug(d['driver'])}", kind="assumption" if cls == "assumption"
                              else "model_input", subject="market", origin="analyst", classification=cls,
                              verification="unverified",
                              text_=(f"Market model '{mm['name']}' v{mm['version_no']}: {d['driver']}"
                                     f"{' = ' + d['value'] if d.get('value') is not None else ''} "
                                     f"(basis: {d['basis'].replace('_', ' ')}; source as stated by the analyst: "
                                     f"{d.get('source') or 'none'})"),
                              value=_dec(d.get("value")),
                              attributes={"model_id": mm["model_id"], "version_no": mm["version_no"],
                                          "driver": d["driver"], "basis": d["basis"], "source": d.get("source"),
                                          "sources_verified": False})
                drivers.append((d["driver"], st))
            # each figure is derived from the inputs its formula uses (finance/engine/market.py):
            # TAM <- segment drivers; SAM <- TAM and serviceable filters; SOM <- SAM and the obtainable share
            uses = {"tam": lambda p: p.startswith("segments"), "sam": lambda p: p.startswith("serviceable_filters"),
                    "som": lambda p: p.startswith("obtainable_share")}
            prev = None
            for k in ("tam", "sam", "som"):
                if not mm.get(k):
                    continue
                st = self.put(None, f"{base}:{k}", kind="market_size", metric=k.upper(), subject="market",
                              origin="calculation", classification="analyst_calculation",
                              verification="unverified",    # its drivers' sources are not document-verified
                              value=Decimal(mm[k]), currency=mm.get("currency"),
                              period=str(mm["year"]) if mm.get("year") else None,
                              text_=(f"Bottom-up {k.upper()} (market model '{mm['name']}' v{mm['version_no']}): "
                                     f"{Decimal(mm[k]):,.0f} {mm.get('currency') or ''}"),
                              attributes={"model_id": mm["model_id"], "version_no": mm["version_no"],
                                          "independent": mm["independent"], "bases": mm["bases"],
                                          "formula": {"tam": "sum over segments of units x addressable share x "
                                                             "purchases per year x average price",
                                                      "sam": "TAM x product of serviceable filters",
                                                      "som": "SAM x obtainable share"}[k]})
                for path, dr in drivers:
                    if uses[k](path):
                        self.link(st.id, dr.id, "derived_from", origin="calculation")
                if prev is not None:
                    self.link(st.id, prev.id, "derived_from", origin="calculation")
                prev = st

    def _metric(self, m):
        key = f"metric:{m.name}:{m.period}"
        inputs = [self.items.get(i) for i in m.inputs]
        cur = self.store.latest_many([i for i in inputs if i])
        inputs_verified = bool(inputs) and all(
            i and cur.get(i) is not None and cur[i].classification == "verified_fact"
            and cur[i].verification in ("source_verified", "analyst_verified") for i in inputs)
        if m.status == "computed":
            st = self.put(m.id, key, kind="metric", metric=m.name, period=m.period, origin="calculation",
                          text_=f"{m.name} {m.period} = {m.value} ({m.formula})", classification="analyst_calculation",
                          value=Decimal(m.value), unit=m.unit,
                          attributes={"formula": m.formula, "note": m.note, "inputs": m.inputs,
                                      "inputs_verified": inputs_verified})
        else:
            st = self.put(m.id, key, kind="metric", metric=m.name, period=m.period, origin="calculation",
                          text_=f"{m.name} {m.period} cannot be calculated ({m.formula}); missing: "
                                f"{', '.join(m.missing) or m.note or 'inputs'}",
                          classification="unavailable", unit=m.unit,
                          attributes={"formula": m.formula, "missing": m.missing, "note": m.note, "inputs": m.inputs})
        for i in inputs:
            self.link(st.id, i, "derived_from", origin="calculation")

    def _backfill_metric_references(self):
        """Earlier stages of this run may cite provisional metric ids (e.g. a commercial finding derived
        from M-repeat_rate-FY2025) before metrics are recorded here. Link them now, so the result does
        not depend on projection order (a replay finds the links already present)."""
        from db.models import DiligenceStageResult

        rows = (self.db.query(DiligenceStageResult).filter_by(run_id=self.run_.id)
                .filter(DiligenceStageResult.stage.in_(STAGE_ORDER[:STAGE_ORDER.index(self.stage)])).all())
        for row in rows:
            out = StageOutput.model_validate(row.output)
            for item_id, stmt in [(f.id, f.statement) for f in out.findings] + \
                                 [(f"profile:{p.field}", p.statement) for p in out.profile]:
                for ref in stmt.derived_from:
                    if ref.startswith("M-"):
                        self.link(self.items.get(item_id), self.items.get(ref), "derived_from")

    def _contradiction(self, c):
        evs = self.ev(c.evidence, role="context")
        cls = "analyst_calculation" if c.origin == "deterministic" else "analyst_interpretation"
        st = self.put(c.id, f"contradiction:{c.origin}:{sha(c.description)[:16]}", kind="contradiction",
                      text_=c.description, classification=cls, evidence=evs,
                      origin="calculation" if c.origin == "deterministic" else "extraction",
                      attributes={"origin": c.origin, "related": c.related})
        sides = [self.items.get(i) for i in c.related if self.items.get(i)]
        if not sides:   # analysis contradiction: FACTUAL statements whose own quote overlaps a side's quote
            kinds = {st.id: st.kind for st in self.store.statements()}
            facts = {sid for sid, v in self.store.latest_many().items()
                     if v.classification in C.FACT_CLASSES and kinds.get(sid) in FACT_KINDS}
            per_side = [(self.store.citing_quote(q.segment_id, q.quote) & facts) - {st.id} for q in c.evidence]
            sides = sorted(set().union(*per_side)) if per_side else []
            pairs = {(a, b) for i, j in combinations(range(len(per_side)), 2)
                     for a in per_side[i] for b in per_side[j] if a != b}
        else:
            pairs = set(combinations(sides, 2))
        for s in sides:
            self.link(st.id, s, "derived_from", origin="calculation" if c.origin == "deterministic" else "extraction")
        for a, b in pairs:
            self.link(a, b, "contradicts", origin="rule" if c.origin == "deterministic" else "extraction",
                      note=f"see {c.id}")

    def _risk(self, r):
        evs = self.ev(r.description.evidence)
        linked = [self.items.get(i) for i in r.linked_ids]
        if r.rule:
            key = f"risk:{r.rule}"
        elif r.origin == "deterministic" and r.linked_ids:
            key = f"risk:about:{r.linked_ids[0]}"
        else:
            key = f"risk:{slug(r.title)}"
        hypothesis = "hypothesis" in r.description.issues
        st = self.put(r.id, key, kind="risk", text_=f"{r.title}: {r.description.text}",
                      classification="hypothesis" if hypothesis else "analyst_interpretation", evidence=evs,
                      origin="consumer" if (r.rule or "").startswith("ci_") else
                      ("rule" if r.origin == "deterministic" else "extraction"),
                      attributes={"title": r.title, "category": r.category, "severity": r.severity,
                                  "likelihood": r.likelihood, "rule": r.rule, "origin": r.origin,
                                  "issues": r.description.issues})
        for i in linked:
            self.link(st.id, i, "risk_basis", origin="rule" if r.origin == "deterministic" else "extraction")
        self.derived(st, r.description.derived_from, "risk_basis")
        for n, mtg in enumerate(r.mitigants, 1):
            mev = self.ev(mtg.evidence)
            m = self.put(None, f"mitigant:{key}:{n}", kind="mitigant", text_=mtg.text,
                         classification=self.stmt_class(mtg, mev), evidence=mev)
            self.link(m.id, st.id, "mitigates")

    def _memo(self):
        memo = self.out.memo
        pillars = []
        for n, t in enumerate(memo.thesis, 1):
            evs = self.ev(t.evidence)
            st = self.put(f"THESIS-{n}", f"thesis:{n}", kind="thesis_pillar", text_=t.text,
                          classification=self.stmt_class(t, evs), evidence=evs, attributes={"issues": t.issues})
            for i in t.derived_from:
                self.link(self.items.get(i), st.id, "supports")
            pillars.append(st)
        for x in self.store.latest_many(self.items.values()).values():
            if x.stage == "red_team" and (x.attributes or {}).get("target_id") == "thesis":
                for p in pillars:
                    self.link(x.statement_id, p.id, "challenges")
        rationale = None
        if memo.rationale:
            evs = self.ev(memo.rationale.evidence)
            rationale = self.put("RATIONALE", "recommendation:rationale", kind="rationale", text_=memo.rationale.text,
                                 classification=self.stmt_class(memo.rationale, evs), evidence=evs)
            self.derived(rationale, memo.rationale.derived_from)
        rec = self.put("RECOMMENDATION", "recommendation:current", kind="recommendation", origin="rule",
                       text_=f"{REC[memo.recommendation]} (conviction {memo.conviction})",
                       classification="analyst_interpretation",
                       attributes={"recommendation": memo.recommendation, "model_recommendation": memo.model_recommendation,
                                   "conviction": memo.conviction, "model_conviction": memo.model_conviction,
                                   "limited_by": memo.recommendation_capped_by, "conditions": memo.conditions,
                                   "open_questions": memo.open_questions})
        for p in pillars:
            self.link(rec.id, p.id, "derived_from")
        if rationale is not None:
            self.link(rec.id, rationale.id, "derived_from")
        for resp in memo.responses:
            target = self.items.get(resp.objection_id)
            evs = self.ev(resp.response.evidence)
            st = self.put(f"RESPONSE-{resp.objection_id}", f"response:{resp.objection_id}:{sha(resp.response.text)[:12]}",
                          kind="objection_response", text_=resp.response.text,
                          classification=self.stmt_class(resp.response, evs), evidence=evs,
                          attributes={"stance": resp.stance, "objection_id": resp.objection_id})
            self.link(st.id, target, "challenges" if resp.stance == "rebut" else "related")

    # ------------------------------------------------------------------ cross-statement rules
    def _figure_relations(self):
        """Across all current figure statements of the deal: the same metric and period from
        different documents corroborate (equal within 1%) or contradict each other."""
        if not self.out.figures:
            return
        figs = [s for s in self.store.statements() if s.kind == "figure"]
        cur = self.store.latest_many(s.id for s in figs)
        groups: dict[tuple, list] = {}
        for s in figs:
            v = cur.get(s.id)
            if v is None or v.lifecycle != "active" or v.verification == "rejected" or v.value_num is None:
                continue
            groups.setdefault((s.metric, s.period), []).append(v)
        mine = self.touched
        for (metric, period), vs in groups.items():
            for a, b in combinations(vs, 2):
                if a.statement_id not in mine and b.statement_id not in mine:
                    continue
                big = max(abs(a.value_num), abs(b.value_num)) or Decimal(1)
                rel = "corroborates" if abs(a.value_num - b.value_num) / big <= FIGURE_TOLERANCE else "contradicts"
                self.link(a.statement_id, b.statement_id, rel, origin="rule",
                          note=f"{metric} {period}: {a.value_num.normalize():f} vs {b.value_num.normalize():f}")

    def _reliability(self, statement_id: int, version) -> int:
        evs = self.store.evidence_of([version.id]).get(version.id, [])
        if not evs:
            return 0
        from db.models import EvSource
        return max(C.RANK[self.db.get(EvSource, e.source_id).reliability] for e in evs)

    def _disputes(self):
        """A statement contradicted by evidence of equal or higher reliability becomes 'disputed'
        (a new version; the previous one is kept). The more reliable side is not disputed but
        keeps its contradicts link, so coverage still reports the conflict."""
        links = [ln for ln in self.store.links(self.touched) if ln.relation == "contradicts"]
        if not links:
            return
        cur = self.store.latest_many({ln.from_statement_id for ln in links} | {ln.to_statement_id for ln in links})
        for ln in links:
            a, b = cur.get(ln.from_statement_id), cur.get(ln.to_statement_id)
            if a is None or b is None:
                continue
            ra, rb = self._reliability(a.statement_id, a), self._reliability(b.statement_id, b)
            for v, mine, other in ((a, ra, rb), (b, rb, ra)):
                if v.classification in ("verified_fact", "management_claim", "third_party_claim") and mine <= other \
                        and v.verification in ("source_verified", "unverified") and v.origin != "analyst":
                    from db.models import EvStatement
                    st = self.db.get(EvStatement, v.statement_id)
                    other_st = self.db.get(EvStatement, (b if v is a else a).statement_id)
                    nv = self.store.copy_version(st, origin="rule", verification="disputed",
                                                 change_reason=f"contradicted by {other_st.stmt_key} "
                                                               f"(equal or higher source reliability)")
                    cur[v.statement_id] = nv

    def _withdraw_unreproduced(self):
        """Statements this stage produced in earlier runs but not in this one are withdrawn
        (a new version), never deleted."""
        cur = self.store.latest_many()
        from db.models import EvStatement
        for sid, v in cur.items():
            if v.stage == self.stage and sid not in self.touched and v.lifecycle == "active" \
                    and v.origin in EXTRACTED_ORIGINS and v.run_id != self.run_.id:
                self.store.copy_version(self.db.get(EvStatement, sid), origin=v.origin, lifecycle="withdrawn",
                                        run_id=self.run_.id,
                                        change_reason=f"not reproduced by diligence run {self.run_.public_id}")
