"""Deterministic IC memo rendering.

The memo is assembled by code from validated outputs. Only the judgement
(thesis, rationale, recommendation, responses) is drafted by a model, and it is
validated like everything else. Sections keep facts, management claims,
assumptions/inferences, risks and judgement apart; every statement shows its
label and numbered citations that resolve to document, location, version and
text hash.
"""
from __future__ import annotations

from decimal import Decimal

from diligence.schemas import Memo, Statement
from diligence.state import RunState

LABEL = {"evidence": "Fact", "management_claim": "Management claim", "inference": "Inference",
         "unverified": "Unverified", "unavailable": "Unavailable"}
def label(s: Statement) -> str:
    """Statements resting only on public consumer comments are never shown as company facts."""
    return "Consumer evidence" if "public_consumer_source" in (s.issues or []) else LABEL[s.basis]


REC = {"invest": "Invest", "invest_with_conditions": "Invest, subject to conditions",
       "further_diligence": "Further diligence required before a decision", "pass": "Pass"}


class _Cites:
    def __init__(self):
        self.order: dict[tuple[int, str], int] = {}

    def __call__(self, s: Statement | None) -> str:
        if s is None or not s.evidence:
            return ""
        nums = []
        for q in s.evidence:
            key = (q.segment_id, q.quote)
            self.order.setdefault(key, len(self.order) + 1)
            nums.append(self.order[key])
        return " [" + ", ".join(str(n) for n in nums) + "]"


def fmt_metric(value: str | None, unit: str) -> str:
    if value is None:
        return "—"
    v = Decimal(value)
    if unit in ("ratio", "percent_change"):
        return f"{v * 100:.1f}%"
    if unit == "multiple":
        return f"{v:.2f}x"
    if unit == "months":
        return f"{v:.1f} months"
    if unit == "currency":
        return f"{v:,.2f}"
    return f"{v:,.2f}"


def fmt_value(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.4g}"


def consumer_section(state: RunState, cite: "_Cites") -> list[str]:
    """Consumer intelligence frozen at run start (rule-based analysis of public comments).
    Every example is an exact comment with its source link and its evidence-pack citation."""
    snap = getattr(state, "consumer", None)
    L = ["## 9a. Consumer intelligence (public consumer evidence)", ""]
    if not snap:
        return L + ["No consumer-intelligence company is linked to this deal; no consumer evidence was used.", ""]
    ins = snap.get("insights") or {}
    smp, sen = ins.get("sample") or {}, ins.get("sentiment") or {}
    scope = next((g for g in state.all("gaps") if g.id == "GAP-consumer-scope"), None)
    if scope is not None:
        L += [f"**Scope warning:** {scope.item}. {scope.why_it_matters} The comments below are shown for "
              "review only and were not used in the risk assessment.", ""]
    L += [f"*Method: {ins.get('method', '')}* Snapshot taken {snap.get('taken_at', '')}. These are leads for "
          "diligence, not measurements.", "",
          f"- Analysed public items: **{smp.get('analysed_items', 0)}** from **{smp.get('independent_authors', 0)}** "
          f"independent authors; platforms: {', '.join(f'{k} {v}' for k, v in (smp.get('by_platform') or {}).items()) or 'none'}.",
          f"- Sentiment counts: {', '.join(f'{k} {v}' for k, v in (sen.get('counts') or {}).items()) or 'none'}; "
          f"net sentiment {sen.get('net_sentiment')}."]
    for f in ins.get("flags") or []:
        L.append(f"- **Caveat:** {f}")
    for g in snap.get("coverage_gaps") or []:
        L.append(f"- **Coverage gap:** {g}")

    def examples(block: dict) -> None:
        for e in (block or {}).get("examples") or []:
            ref = f" [pack S{e['segment_id']}]" if e.get("segment_id") else ""
            L.append(f"  - \"{e['text'][:280]}\" — {e['platform']}, {e.get('published_at') or 'date unknown'}, "
                     f"<{e.get('url') or 'no link'}>{ref}")
    sections = [("Complaints and pain points", ins.get("complaints") or {}),
                ("Competitor comparisons", ins.get("competitors") or {}),
                ("Campaign and advertising reactions", ins.get("campaigns") or {}),
                ("Product-specific feedback", ins.get("products") or {})]
    for title, blocks in sections:
        L += ["", f"**{title}**"]
        if not blocks:
            L.append("- none found in the collected evidence")
        for name, b in blocks.items():
            extra = f"; favours {b['favours']}" if "favours" in b else (
                f"; sentiment {b['sentiment']}" if "sentiment" in b else "")
            L.append(f"- {name}: {b.get('items', 0)} items, {b.get('independent_authors', 0)} authors{extra}")
            examples(b)
    for title, key in (("Purchase intent", "purchase_intent"), ("Repurchase signals", "repurchase"),
                       ("Switching or dissatisfaction", "switching")):
        b = ins.get(key) or {}
        L += ["", f"**{title}:** {b.get('items', 0)} items from {b.get('independent_authors', 0)} authors"
                  + (f"; named alternatives {b.get('to')}" if b.get("to") else "")]
        examples(b)
    consumer_findings = [f for f in state.all("findings") if "public_consumer_source" in f.statement.issues]
    if consumer_findings:
        L += ["", "**Analysis statements resting on consumer evidence**"]
        for f in consumer_findings:
            L.append(f"- {f.id}: {f.statement.text} *(Consumer evidence)*{cite(f.statement)}")
    L += ["", "Consumer-derived signals appear in the risk register as hypotheses (rule codes `ci_*`, at most "
              "medium severity) and in the information requests; on their own they never limit the "
              "recommendation.", ""]
    return L


def render_markdown(memo: Memo, state: RunState, own_sources: dict) -> str:
    cite = _Cites()
    L: list[str] = []

    def stmt(s: Statement | None, prefix: str = "- ") -> None:
        if s is not None:
            L.append(f"{prefix}{s.text} *({label(s)})*{cite(s)}")

    L += [f"# Investment Committee Memo: {memo.company}", "",
          f"Playbook: `{memo.playbook}`. Generated by the Apex diligence workflow from validated, cited outputs. "
          "Labels: **Fact** = verified in a data-room record; **Management claim** = company-stated, not "
          "corroborated; **Inference** = analytical conclusion; **Unverified** / **Unavailable**.", ""]

    L += ["## 1. Recommendation and investment judgement", "",
          "*This section is judgement, not fact.*", "",
          f"**Recommendation:** {REC[memo.recommendation]}  ", f"**Conviction:** {memo.conviction}"]
    if memo.recommendation_capped_by:
        L += ["", f"The drafted recommendation was *{REC[memo.model_recommendation]}*"
                  + (f" at {memo.model_conviction} conviction" if memo.model_conviction else "")
                  + ". It is limited by the decision gates (each issue counted once):", ""]
        L += [f"- {r}" for r in memo.recommendation_capped_by]
    elif memo.model_conviction and memo.model_conviction != memo.conviction:
        L += ["", f"Conviction lowered from {memo.model_conviction} because high-severity issues remain open."]
    L.append("")
    stmt(memo.rationale, "**Rationale:** ")
    if memo.thesis:
        L += ["", "**Thesis**"]
        for s in memo.thesis:
            stmt(s)
    if memo.conditions:
        L += ["", "**Conditions**"] + [f"- {c}" for c in memo.conditions]
    L.append("")

    intake = state.outputs.get("intake")
    L += ["## 2. Company snapshot", ""]
    for p in intake.profile if intake else []:
        L.append(f"- **{p.field.replace('_', ' ')}:** {p.statement.text} *({LABEL[p.statement.basis]})*"
                 f"{cite(p.statement)}")
    L.append("")

    findings = state.all("findings")
    for title, bases in (("3. Facts (verified in data-room records)", ("evidence",)),
                         ("4. Management claims (not independently corroborated)", ("management_claim",)),
                         ("5. Assumptions and inferences", ("inference",)),
                         ("6. Unverified or unavailable", ("unverified", "unavailable"))):
        L += [f"## {title}", ""]
        rows = [f for f in findings if f.statement.basis in bases
                and "public_consumer_source" not in f.statement.issues]
        for f in rows:
            stmt(f.statement, f"- **{f.id}** ({f.topic}, {f.signal}): ")
        if not rows:
            L.append("- None.")
        L.append("")

    L += ["## 7. Key metrics (computed deterministically from cited figures)", "",
          "| Metric | Period | Value | Formula | Inputs / missing |", "|---|---|---|---|---|"]
    for m in state.latest_metrics():
        detail = ", ".join(m.inputs) if m.status == "computed" else "missing: " + (", ".join(m.missing) or m.note or "")
        L.append(f"| {m.name} | {m.period} | {fmt_metric(m.value, m.unit) if m.status == 'computed' else 'unavailable'}"
                 f" | `{m.formula}` | {detail} |")
    figs = state.figures()
    if figs:
        L += ["", "Reported figures:", ""]
        for f in figs:
            origin = f"{f.source_class}, normalised finance fact" if f.ledger_fact else f.source_class
            L.append(f"- {f.id}: {f.metric} {f.period} = {fmt_value(f.value)} ({origin})"
                     f"{cite(Statement(text='', basis='evidence', evidence=[f.evidence]))}")
    L.append("")

    L += ["## 8. Market (as sourced; never estimated by the platform)", ""]
    sizes = state.all("market_sizes")
    for s in sizes:
        L.append(f"- {s.id} {s.kind}: {fmt_value(s.value)} {s.currency}, {s.geography}"
                 f"{f' ({s.year})' if s.year else ''}: {s.source_type.replace('_', ' ')} *({LABEL[s.basis]})*"
                 f"{cite(Statement(text='', basis=s.basis, evidence=[s.evidence]))}")
    if not sizes:
        L.append("- No sourced market size in the data room.")
    for mm in (state.ledger or {}).get("market_models") or []:
        figs_ = ", ".join(f"{k.upper()} {Decimal(mm[k]):,.0f}" for k in ("tam", "sam", "som") if mm.get(k))
        L.append(f"- Analyst bottom-up model '{mm['name']}' v{mm['version_no']}: {figs_ or 'not computed'} "
                 f"{mm.get('currency') or ''} ({mm.get('year') or 'year not stated'}). Driver bases: "
                 f"{', '.join(b.replace('_', ' ') for b in mm['bases']) or 'none'}. *(Analyst calculation; driver "
                 f"sources as stated by the analyst, not verified against documents"
                 f"{'' if mm['independent'] else '; not counted as an independent estimate'}.)*")
    for c in state.all("competitors"):
        stmt(c.positioning, f"- Competitor **{c.name}**: ")
    for p in state.all("people"):
        stmt(p.background, f"- **{p.name}** ({p.role}): ")
    L.append("")

    L += ["## 9. Contradictions", ""]
    contradictions = state.all("contradictions")
    for c in contradictions:
        L.append(f"- **{c.id}** ({c.origin}): {c.description}"
                 f"{cite(Statement(text='', basis='evidence', evidence=c.evidence))}")
    if not contradictions:
        L.append("- None found.")
    L.append("")

    L += consumer_section(state, cite)
    L += ["## 10. Risk register", "", "| Id | Risk | Category | Severity | Likelihood | Basis |", "|---|---|---|---|---|---|"]
    for r in state.all("risks"):
        basis = LABEL[r.description.basis] + cite(r.description) + (f"; links {', '.join(r.linked_ids)}"
                                                                     if r.linked_ids else "")
        L.append(f"| {r.id} | {r.title} | {r.category} | {r.severity} | {r.likelihood} | {basis} |")
    L.append("")

    L += ["## 11. Red-team objections and responses", ""]
    responses = {r.objection_id: r for r in memo.responses}
    for o in state.all("objections"):
        L.append(f"- **{o.id}** [{o.severity}, {o.origin.replace('_', ' ')}] on `{o.target_id}`: "
                 f"{o.objection.text} *({LABEL[o.objection.basis]})*{cite(o.objection)}")
        r = responses.get(o.id)
        if r:
            L.append(f"  - Response ({r.stance}): {r.response.text} *({LABEL[r.response.basis]})*{cite(r.response)}")
        else:
            L.append("  - Response: none; the objection remains open.")
    L.append("")

    L += ["## 12. Information gaps and diligence requests", ""]
    for g in state.all("gaps"):
        L.append(f"- **{g.id}**{' (critical)' if g.critical else ''}: {g.item}. {g.request}")
    for q in memo.open_questions:
        L.append(f"- Open question: {q}")
    L.append("")

    sources = {**state.sources(), **own_sources}
    L += ["## 13. Sources", ""]
    for (segment_id, quote), n in sorted(cite.order.items(), key=lambda kv: kv[1]):
        s = sources.get(str(segment_id))
        where = f"{s.filename}, {s.anchor_label}, version {s.version_no} (sha256 {s.text_sha256[:12]}…)" if s \
            else f"segment {segment_id}"
        L.append(f"{n}. {where}: \"{quote}\"")
    return "\n".join(L).rstrip() + "\n"
