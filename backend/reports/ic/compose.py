"""Section composition, validation, recommendation and assembly.

Two generators, recorded on every section:
  evidence_only  deterministic: the section's evidence items, grouped by subsection, each with its
                 classification and citation; gaps rendered as Unavailable + investment implication.
                 No model call. Always available.
  llm            the existing LLM gateway drafts analytical prose per section from the same items only.
                 Every block must cite item ids from the section's evidence; blocks with unknown citations
                 or numbers not present in the cited items are removed and reported. A gateway failure marks
                 the section FAILED with the error: it is never replaced by placeholder text.
The recommendation category is computed by rules from the diligence decision gates and the evidence; a model
may explain it but cannot change it.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Optional

from reports.ic.pack import CLASS_LABEL
from reports.ic.sections import BY_KEY, Section, layout

# IC sections are written prose over supplied evidence: the gateway's "synthesis" route (APEX_SYNTHESIS_PROVIDER /
# APEX_SYNTHESIS_MODEL, else the default provider). Must be one of llm_gateway.config.PURPOSES.
LLM_PURPOSE = "synthesis"

REC_LABEL = {"invest": "INVEST", "invest_with_conditions": "INVEST SUBJECT TO CONDITIONS",
             "further_diligence": "FURTHER DILIGENCE REQUIRED", "pass": "PASS"}
SEVERITY = {"critical": 0, "high": 1, "medium": 2, "low": 3}
_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?%?")


# --------------------------------------------------------------------------- recommendation
def recommendation(pack: dict) -> dict:
    """INVEST / INVEST SUBJECT TO CONDITIONS / FURTHER DILIGENCE REQUIRED / PASS, with its basis.
    Starts from the diligence workflow's gate-capped recommendation; IC-report gates can only lower it."""
    memo = pack.get("memo")
    reasons, conditions = [], []
    if not memo or not memo.get("recommendation"):
        return {"category": "further_diligence", "label": REC_LABEL["further_diligence"],
                "reasons": ["No completed diligence run: the business, market, financial and risk analysis has not "
                            "been performed, so no investment decision can be supported."],
                "conditions": [], "source": "ic_report_rules"}
    cat = memo["recommendation"]
    reasons += [f"Diligence workflow recommendation: {REC_LABEL.get(cat, cat)}"] + \
        [f"Capped by: {r}" for r in memo.get("capped_by") or []]
    conditions += memo.get("conditions") or []
    items = pack["items"]
    if not any(i["kind"] == "metric" and i.get("value") is not None for i in items) and \
            not any(i["origin"] == "financial_fact" for i in items):
        if cat in ("invest", "invest_with_conditions"):
            cat = "further_diligence"
        reasons.append("No calculated financial metrics or ingested financial statements: financial performance is unverified.")
    blocking = [i for i in items if i["kind"] == "gap" and (i.get("attributes") or {}).get("blocking")]
    if blocking and cat in ("invest", "invest_with_conditions"):
        cat = "further_diligence"
        reasons.append(f"{len(blocking)} blocking information gap(s) remain open.")
    reg = [i for i in items if i.get("origin") == "risk_register" and
           (i.get("attributes") or {}).get("status") in ("open", "mitigating")]
    crit_unmitigated = [i for i in reg if i["attributes"]["impact"] == "critical" and not i["attributes"].get("mitigation")]
    if crit_unmitigated and cat in ("invest", "invest_with_conditions"):
        cat = "further_diligence"
        reasons.append(f"{len(crit_unmitigated)} open critical-impact risk(s) in the register have no recorded "
                       f"mitigation ({', '.join(i['id'] for i in crit_unmitigated[:5])}).")
    high_open = [i for i in reg if i["attributes"]["impact"] in ("critical", "high") and i not in crit_unmitigated]
    if high_open and cat == "invest":
        cat = "invest_with_conditions"
        reasons.append(f"{len(high_open)} open high-impact risk(s) must be resolved as conditions.")
    if high_open and cat in ("invest", "invest_with_conditions"):
        conditions += [f"Resolve risk: {i['attributes']['title']} [{i['id']}]" for i in high_open[:6]]
    cons = pack.get("consumer") or {}
    if cons.get("data_status") in ("synthetic", "mixed_synthetic"):
        reasons.append("Consumer intelligence is SYNTHETIC demo data and carries no weight in this decision.")
    elif not cons:
        reasons.append("No consumer intelligence collected: consumer risk is unassessed.")
    return {"category": cat, "label": REC_LABEL.get(cat, cat), "reasons": reasons, "conditions": conditions,
            "source": "diligence decision gates + IC report rules"}


# --------------------------------------------------------------------------- selection
def section_items(section: Section, pack: dict) -> list[tuple[str, list[dict]]]:
    out = []
    for sub in section.subs:
        its = [i for i in pack["items"] if sub.select(i)]
        if any(i.get("kind") == "metric" for i in its):     # latest period first
            its.sort(key=lambda i: (i.get("kind") != "metric", -(int(re.sub(r"\D", "", i.get("period") or "") or 0))))
        if sub.title.startswith("Risks"):
            its.sort(key=lambda i: min((SEVERITY[w] for w in SEVERITY if w in (i.get("text") or "").lower()), default=9))
        out.append((sub.title, its[:sub.limit]))
    return out


def _cite(i: dict) -> str:
    label = CLASS_LABEL.get(i["classification"], i["classification"])
    ver = f", {i['verification']}" if i.get("verification") not in (None, "unverified") else ""
    return f"[{i['id']}] _({label}{ver})_"


def _item_line(i: dict) -> str:
    text = " ".join((i.get("text") or "").split())
    if i["kind"] == "metric" and i.get("attributes", {}).get("formula"):
        text += f" — formula: `{i['attributes']['formula']}`"
    return f"- {text} {_cite(i)}"


# --------------------------------------------------------------------------- evidence-only generator
def evidence_only(key: str, pack: dict, rec: dict) -> dict:
    sec = BY_KEY[key]
    blocks, lines, missing = [], [], []
    if key == "recommendation":
        lines += [f"**Recommendation: {rec['label']}**", "", "Basis (rules, not model judgement):",
                  *[f"- {r}" for r in rec["reasons"]]]
        if rec["conditions"]:
            lines += ["", "Conditions:", *[f"- {c}" for c in rec["conditions"]]]
        lines.append("")
        blocks.append({"type": "recommendation", "category": rec["category"], "reasons": rec["reasons"],
                       "conditions": rec["conditions"]})
    if key == "conditions_next_steps":
        lines += [f"Recommendation: **{rec['label']}** (fixed by rules: {rec['source']}).", "", "### Conditions precedent"]
        if rec["category"] in ("invest", "invest_with_conditions"):
            lines += [f"- {c}" for c in rec["conditions"]] or ["- No condition is recorded by the decision rules."]
        else:
            lines.append(f"- Not applicable: the recommendation is {rec['label']}, so no investment is proposed on "
                         "conditions. The next steps below must be completed first.")
            if rec["conditions"]:
                lines += ["", "Conditions the diligence workflow recorded, which would apply to any later investment "
                              "proposal:", *[f"- {c}" for c in rec["conditions"]]]
        lines.append("")
        blocks.append({"type": "conditions", "category": rec["category"], "conditions": rec["conditions"]})
    for title, its in section_items(sec, pack):
        lines.append(f"### {title}")
        if its:
            for i in its:
                lines.append(_item_line(i))
                blocks.append({"type": "item", "subsection": title, "text": i.get("text"),
                               "classification": i["classification"], "citations": [i["id"]]})
        else:
            sub = next(s for s in sec.subs if s.title == title)
            lines.append(f"- **Unavailable.** {sub.missing} _(Unavailable information)_")
            blocks.append({"type": "unavailable", "subsection": title, "text": sub.missing,
                           "classification": "unavailable", "citations": []})
            missing.append(title)
        lines.append("")
    if key == "valuation":
        lines += _valuation_calcs(pack)
    if key == "financial_performance":
        lines += ["_Reported figures come from data-room documents (management claims unless audited); calculated "
                  "metrics are deterministic (formula and inputs in Appendix: calculation traceability). Nothing is "
                  "estimated where inputs are missing._", ""]
    if key == "unit_economics":
        lines += ["_Blended CAC (all marketing ÷ all new customers) is not paid CAC. In-period gross profit per customer "
                  "is not LTV; no projected LTV is presented._", ""]
    md = "\n".join(lines).strip() + "\n"
    return {"blocks": blocks, "markdown": md, "validation": {"generator": "evidence_only", "missing_subsections": missing,
                                                           "citations": sum(len(b.get("citations", [])) for b in blocks),
                                                           "removed_blocks": 0, "issues": []}}


def _valuation_calcs(pack: dict) -> list[str]:
    """Deterministic arithmetic on SOURCED round inputs only. Everything else stays unavailable."""
    def val(metric):
        for i in pack["items"]:
            if i.get("kind") == "figure" and i.get("metric") == metric and i.get("value") is not None:
                return Decimal(i["value"]), i["id"]
        return None, None
    pre, pre_id = val("pre_money_valuation")
    rnd, rnd_id = val("round_size")
    out = ["### Calculations from sourced inputs"]
    if pre is not None and rnd is not None and pre + rnd > 0:
        post = pre + rnd
        out += [f"- Post-money valuation = pre-money + round = {pre:,.0f} + {rnd:,.0f} = **{post:,.0f}** [{pre_id}] [{rnd_id}] "
                "_(Analyst calculation; assumes the whole round is primary capital)_",
                f"- Ownership sold in the round = round ÷ post-money = {rnd:,.0f} ÷ {post:,.0f} = **{rnd / post * 100:.1f}%** "
                f"[{pre_id}] [{rnd_id}] _(Analyst calculation; assumes no option-pool top-up or convertibles, whose terms are "
                "not in the data room)_"]
    else:
        out.append("- **Unavailable.** Pre-money valuation and round size are not both sourced. _(Unavailable information)_")
    engine = [i for i in pack["items"] if i.get("origin") == "calculation" and i.get("module") == "valuation"]
    if engine:
        out += [f"- {i['text'][:400]} [{i['id']}] _(Analyst calculation, {i['attributes'].get('model')}; inputs are the "
                "model's recorded assumptions)_" for i in engine[:12]]
    else:
        out += ["- **Unavailable.** Fund cheque size, dilution path, exit scenarios, MOIC and IRR: no sourced exit "
                "assumptions, cap table or fund terms; not computed. _(Unavailable information)_"]
    out += [
            "- **Unavailable.** Comparable-company multiples: no sourced comparables in the evidence. _(Unavailable information)_", ""]
    return out


# --------------------------------------------------------------------------- LLM generator
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["blocks"],
          "properties": {"blocks": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["subsection", "text", "classification", "citations"],
              "properties": {"subsection": {"type": "string"}, "text": {"type": "string"},
                             "classification": {"type": "string", "enum": list(CLASS_LABEL)},
                             "citations": {"type": "array", "items": {"type": "string"}}}}}}}
SYSTEM = ("You are drafting one section of an institutional venture-capital Investment Committee report. Use ONLY the "
          "evidence items provided. Every block must cite the ids of the items it relies on. Classify each block as "
          "verified_fact, management_claim, third_party_claim, analyst_calculation, analyst_interpretation, hypothesis or "
          "unavailable, consistent with the cited items (a management claim stays a management claim). Do not introduce any "
          "number that does not appear in a cited item. Where evidence is missing, write an 'unavailable' block stating what "
          "is missing and why it matters for the investment decision. Be analytical and decision-oriented; no filler.")


_SCALE = {"k": Decimal(10) ** 3, "thousand": Decimal(10) ** 3, "m": Decimal(10) ** 6, "mn": Decimal(10) ** 6,
          "million": Decimal(10) ** 6, "b": Decimal(10) ** 9, "bn": Decimal(10) ** 9, "billion": Decimal(10) ** 9,
          "lakh": Decimal(10) ** 5, "lakhs": Decimal(10) ** 5, "lac": Decimal(10) ** 5, "cr": Decimal(10) ** 7,
          "crore": Decimal(10) ** 7, "crores": Decimal(10) ** 7}
_SCALED = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?\s?(" + "|".join(sorted(_SCALE, key=len, reverse=True)) + r")\b",
                     re.IGNORECASE)


def _numbers(text: str) -> set[Decimal]:
    """Every number written in the text: as written, and for '42%' also 0.42, and for '$9M', '6.5B', '30 crore' also the
    scaled value (so a small number with a scale is checked as the figure it is, not exempted as a count)."""
    out = set()
    for m in _NUM.findall(text or ""):
        s = m.replace(",", "").rstrip("%")
        try:
            v = Decimal(s)
        except InvalidOperation:
            continue
        out |= {v, v.quantize(Decimal(1)) if v == v.to_integral_value() else v}
        if m.endswith("%"):
            out.add(v / 100)
    for m in _SCALED.finditer(text or ""):
        num = m.group(0)[: m.start(1) - m.start(0)].replace(",", "").strip()
        try:
            out.add(Decimal(num) * _SCALE[m.group(1).lower()])
        except InvalidOperation:
            continue
    return out


def _allowed_numbers(items: list[dict]) -> set[Decimal]:
    out = set()
    for i in items:
        out |= _numbers(i.get("text") or "")
        if i.get("value"):
            try:
                v = Decimal(i["value"])
                out |= {v, v * 100, v.quantize(Decimal("0.1")) * 100 if abs(v) < 10 else v}
            except InvalidOperation:
                pass
        for s in i.get("sources") or []:
            out |= _numbers(s.get("quote") or "")
    return out


def _close(n: Decimal, allowed: set[Decimal]) -> bool:
    if n in allowed or abs(n) < 10 and n == n.to_integral_value():
        return True     # small integers (counts of sections, years mentioned in labels) are not checked
    return any(a != 0 and abs(n - a) / abs(a) <= Decimal("0.005") for a in allowed) or \
        any(abs(n - a * 100) <= Decimal("0.05") for a in allowed if abs(a) <= 1)


# How strongly a block may assert what it cites. A block may never claim more than its weakest cited item:
# a management claim stays a management claim, whatever label the model gives it.
_STRENGTH = {"verified_fact": 4, "analyst_calculation": 3, "third_party_claim": 2, "management_claim": 1,
             "analyst_interpretation": 0, "hypothesis": 0, "unavailable": 0, "assumption": 0}
# A recommendation the prose asserts. The section validator removes a block whose stated recommendation differs
# from the rule-based one: the model may explain the recommendation, never change it. Phrasings covered: "we
# recommend X", "our recommendation is to X", "recommendation: X", "we recommend that the committee X",
# "the committee should X", "proceed with the investment". A negated form ("we do not recommend investing",
# "recommend against investing") asserts no category and is left alone.
_REC_TERM = (r"(?P<term>invest(?:ing|ment)?\s+(?:subject\s+to|with|on)\s+(?:\w+\s+){0,2}conditions|conditional(?:ly)?\s+"
             r"invest(?:ing|ment)?|further\s+diligence|invest(?:ing)?|pass(?:ing)?|declin(?:e|ing)|"
             r"proceed(?:ing)?\s+with\s+(?:the|an|this)\s+investment)\b")
_REC_STATED = re.compile(
    r"\brecommend(?:s|ed|ing|ation)?\b(?P<gap>(?:[\s:,\-]+(?:that|is|to|be|would|will|we|our|an?|the|committee|ic|"
    r"fund|firm|partners?|investors?|apex|should|now|at|this|stage|time|for|us){0,8})*?)[\s:,\-]+" + _REC_TERM,
    re.IGNORECASE)
_SHOULD_STATED = re.compile(r"\b(?:we|the\s+committee|the\s+ic|ic|the\s+fund|the\s+firm|investors?)\s+should\s+"
                            r"(?:now\s+)?" + _REC_TERM, re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:not|never|against|n't)\b", re.IGNORECASE)


def _rec_category(term: str) -> str:
    w = re.sub(r"\s+", " ", term.lower())
    if "condition" in w:
        return "invest_with_conditions"
    if "diligence" in w:
        return "further_diligence"
    if w.startswith(("pass", "declin")):
        return "pass"
    return "invest"


def stated_recommendations(text: str) -> list[str]:
    """Every recommendation category the prose asserts, in order (negated forms excluded)."""
    out = []
    for rx in (_REC_STATED, _SHOULD_STATED):
        for m in rx.finditer(text or ""):
            lead = (text or "")[max(0, m.start() - 24):m.start()]
            span = m.group(0)[:m.start("term") - m.start()]
            if _NEGATED.search(span) or re.search(r"\b(?:not|never|n't)\s*\w*\s*$", lead, re.IGNORECASE):
                continue
            out.append((m.start(), _rec_category(m.group("term"))))
    return [c for _, c in sorted(out)]


def _stated_recommendation(text: str) -> Optional[str]:
    """The first recommendation category a block's prose asserts, if any (e.g. 'we recommend INVEST')."""
    found = stated_recommendations(text)
    return found[0] if found else None


def _significant(nums: set[Decimal]) -> set[Decimal]:
    """Numbers that identify a figure: not small counts and not calendar years."""
    return {n for n in nums if not (abs(n) < 10 and n == n.to_integral_value())
            and not (1900 <= n <= 2100 and n == n.to_integral_value())}


def _block_problem(b) -> Optional[str]:
    """Structural check of one model block against the section schema."""
    if not isinstance(b, dict):
        return "block is not an object"
    if not isinstance(b.get("text"), str) or not b["text"].strip():
        return "missing or empty text"
    if b.get("classification") not in CLASS_LABEL:
        return f"classification {b.get('classification')!r} is not one of {', '.join(CLASS_LABEL)}"
    cites = b.get("citations", [])
    if not isinstance(cites, list) or not all(isinstance(c, str) for c in cites):
        return "citations must be a list of item ids"
    if b.get("subsection") is not None and not isinstance(b.get("subsection"), str):
        return "subsection must be text"
    return None


def _item_texts(i: dict) -> list[str]:
    out = [i.get("text") or ""]
    out += [s.get("quote") for s in i.get("sources") or [] if s.get("quote")]
    return [t for t in out if t]


def _pack_names(pack: dict) -> tuple[tuple[str, ...], tuple[str, ...]]:
    company = (pack.get("deal") or {}).get("company")
    others = tuple(sorted({i.get("subject") or "" for i in pack.get("items", []) if i.get("kind") == "competitor"}
                          - {""}))
    return ((company,) if isinstance(company, str) and company else ()), others


def _supporting(text: str, cites: list[str], by_id: dict, pack: dict) -> tuple[list[str], list[dict]]:
    """Keep the citations whose item (its text or a source quote) supports the block; report the others."""
    from diligence import support as SUP

    subjects, others = _pack_names(pack)
    kept, issues = [], []
    for c in cites:
        item = by_id[c]
        if item.get("kind") == "contradiction":       # cited to show a disagreement, not to support one side
            kept.append(c)
            continue
        found = [SUP.assess(text, t, subjects=subjects, others=others) for t in _item_texts(item)]
        best = min(found, key=lambda a: SUP._RANK[a.verdict]) if found else SUP.Assessment("unrelated")
        mine = _significant(_numbers(text))
        if best.verdict == "unrelated" and mine and all(_close(n, _allowed_numbers([item])) for n in mine):
            best = SUP.Assessment("supports", ["numbers_match"])   # tied by its figures (42% / 0.42), not words
        if best.keeps_citation:
            kept.append(c)
            if best.verdict == "qualified":
                issues.append({"issue": "qualified_claim", "citation": c, "reasons": best.reasons,
                               "text": text[:200]})
        else:
            issues.append({"issue": "citation_not_supporting", "citation": c, "verdict": best.verdict,
                           "reasons": best.reasons, "text": text[:200]})
    return kept, issues


def llm(key: str, pack: dict, rec: dict, gateway, *, model: Optional[str] = None) -> dict:
    from llm_gateway.types import LLMRequest

    sec = BY_KEY[key]
    groups = section_items(sec, pack)
    items = [i for _, its in groups for i in its]
    by_id = {i["id"]: i for i in items}
    payload = {"section": f"{sec.number}. {sec.title}", "guidance": sec.guidance,
               "subsections": [{"title": t, "items": [{k: i.get(k) for k in ("id", "kind", "text", "value", "unit", "period",
                                                                            "classification", "verification")} | {
                   "sources": [{"title": s.get("title"), "location": s.get("location"), "quote": s.get("quote")}
                               for s in i.get("sources") or []]} for i in its]} for t, its in groups]}
    if key == "recommendation":
        payload["fixed_recommendation"] = rec
    prompt = json.dumps(payload, default=str)
    res = gateway.generate(LLMRequest(system=SYSTEM, prompt=prompt, purpose=LLM_PURPOSE, json_schema=SCHEMA,
                                      model=model, metadata={"section": key}))
    data = res.data if isinstance(res.data, dict) else {}
    raw_blocks = data.get("blocks")
    if not isinstance(raw_blocks, list):
        raise RuntimeError("model output failed the IC section schema: 'blocks' must be a list of block objects")
    blocks, issues = [], []
    allowed = _allowed_numbers(items)
    contradictions = [i for i in pack["items"] if i.get("kind") == "contradiction"]
    contested = {c["id"]: _significant(_allowed_numbers([c])) for c in contradictions}
    for b in raw_blocks:
        problem = _block_problem(b)
        if problem:
            issues.append({"issue": "malformed_block_removed", "reason": problem,
                           "text": (b.get("text") or "")[:200] if isinstance(b, dict) and isinstance(b.get("text"), str) else ""})
            continue
        text_ = b["text"].strip()
        cites = [c for c in b.get("citations") or [] if c in by_id]
        bad = [c for c in b.get("citations") or [] if c not in by_id]
        if bad:
            issues.append({"issue": "unknown_citation", "citations": bad, "text": text_[:200]})
        if not cites and b["classification"] not in ("unavailable", "hypothesis", "analyst_interpretation"):
            issues.append({"issue": "uncited_factual_block_removed", "text": text_[:200]})
            continue
        # number gate first: a fabricated figure is the more specific failure and is reported as such
        cited_nums = _allowed_numbers([by_id[c] for c in cites]) if cites else allowed
        stray = [str(n) for n in _numbers(text_) if not _close(n, cited_nums)]
        if stray:
            issues.append({"issue": "unsupported_number_block_removed", "numbers": stray, "text": text_[:200]})
            continue
        if cites:   # semantic check (M7): each citation must support the block, not contradict or mislead
            kept, sem = _supporting(text_, cites, by_id, pack)
            issues += sem
            if not kept:
                contradicted = any(x["verdict"] == "contradicts" for x in sem)
                issues.append({"issue": "contradicted_block_removed" if contradicted else "unsupported_block_removed",
                               "text": text_[:200]})
                continue
            if kept != cites:   # the block's figures must still be backed by the citations that remain
                cites = kept
                stray = [str(n) for n in _numbers(text_) if not _close(n, _allowed_numbers([by_id[c] for c in cites]))]
                if stray:
                    issues.append({"issue": "unsupported_number_block_removed", "numbers": stray,
                                   "text": text_[:200]})
                    continue
        stated = next((x for x in stated_recommendations(text_) if x != rec.get("category")), None)
        if stated:
            issues.append({"issue": "recommendation_contradicted_removed", "stated": stated,
                           "rules": rec.get("category"), "text": text_[:200]})
            continue
        cls = b["classification"]
        if cites:
            weakest = min((by_id[c] for c in cites), key=lambda i: _STRENGTH.get(i.get("classification"), 0))
            if _STRENGTH.get(cls, 0) > _STRENGTH.get(weakest.get("classification"), 0):
                issues.append({"issue": "classification_downgraded", "from": cls, "to": weakest["classification"],
                               "because": weakest["id"], "text": text_[:200]})
                cls = weakest["classification"]
        # a figure that sources disagree on is shown as contested, with the contradiction cited
        mine = _significant(_numbers(text_))
        for cid, nums in contested.items():
            if cid not in cites and mine and any(_close(n, nums) for n in mine):
                cites.append(cid)
                text_ += " (Contested: sources disagree on this figure.)"
                issues.append({"issue": "contested_figure_linked", "contradiction": cid, "text": text_[:200]})
                break
        blocks.append({"type": "prose", "subsection": b.get("subsection"), "text": text_,
                       "classification": cls, "citations": cites})
    if not blocks:
        raise RuntimeError("the model returned no valid blocks for this section")
    # contradictions in this section are never silently dropped: any the model did not cite is added as evidence
    cited_all = {c for b in blocks for c in b["citations"]}
    for title, its in groups:
        for i in its:
            if i.get("kind") == "contradiction" and i["id"] not in cited_all:
                blocks.append({"type": "evidence", "subsection": title, "text": i["text"],
                               "classification": i.get("classification"), "citations": [i["id"]]})
                issues.append({"issue": "contradiction_added_deterministically", "contradiction": i["id"]})
    lines = []
    if key == "recommendation":
        lines += [f"**Recommendation: {rec['label']}** _(fixed by rules: {rec['source']})_", ""]
    cur = None
    for b in blocks:
        if b["subsection"] != cur:
            cur = b["subsection"]
            lines += ["", f"### {cur}"]
        cites = " ".join(f"[{c}]" for c in b["citations"])
        note = "; added from the evidence because the draft did not cover it" if b.get("type") == "evidence" else ""
        lines.append(f"{b['text']} {cites} _({CLASS_LABEL.get(b['classification'], b['classification'])}{note})_")
    if not blocks:
        raise RuntimeError("the model returned no valid blocks for this section")
    return {"blocks": blocks, "markdown": "\n".join(lines).strip() + "\n",
            "validation": {"generator": "llm", "model": res.model, "provider": res.provider,
                           "citations": sum(len(b["citations"]) for b in blocks), "removed_blocks":
                           sum(1 for x in issues if x["issue"].endswith("_removed")),
                           "downgraded_blocks": sum(1 for x in issues if x["issue"] == "classification_downgraded"),
                           "issues": issues,
                           "missing_subsections": [t for t, its in groups if not its]}}


# --------------------------------------------------------------------------- appendices and assembly
_APPENDIX_VALIDATION = {"generator": "evidence_only", "citations": 0, "removed_blocks": 0, "issues": [],
                        "missing_subsections": []}


def _cell(text, n=140) -> str:
    return " ".join(str(text or "").split())[:n].replace("|", "/")


def evidence_appendix(pack: dict) -> dict:
    """21. Every item the report may cite, with its classification, verification and source; then the documents,
    consumer evidence, open requests and the method."""
    L = ["### A. Evidence register", "",
         "| Id | Classification | Verification | Statement | Source | Location | Quote |", "|---|---|---|---|---|---|---|"]
    for i in pack["items"]:
        s = (i.get("sources") or [{}])[0]
        L.append(f"| {i['id']} | {CLASS_LABEL.get(i['classification'], i['classification'])} | "
                 f"{i.get('verification') or 'unverified'} | {_cell(i.get('text'))} | {_cell(s.get('title'), 60) or '—'} | "
                 f"{_cell(s.get('location'), 40) or '—'} | {_cell(s.get('quote'), 100)} |")
    L += ["", "### B. Financial statements ingested", ""]
    L += [f"- {i['id']}: {i['text']} — {i['sources'][0]['title']} {i['sources'][0]['location']}"
          for i in pack["items"] if i["origin"] == "financial_fact"][:60] or ["- None ingested."]
    L += ["", "### C. Consumer evidence", ""]
    L += [f"- {i['id']}: {i['text'][:200]}" for i in pack["items"] if i["origin"] == "consumer_intelligence"] or \
        ["- None collected."]
    L += ["", "### D. Outstanding information requests", ""]
    L += [f"- {i['id']}: {i['text']}" for i in pack["items"] if i["kind"] in ("information_request", "gap")] or ["- None."]
    L += ["", "### E. Documents", ""] + ([f"- {d['filename']} (v{d['version']}, {d['provenance'] or 'provenance not set'}, "
                                          f"{d['status']})" + ("; **excluded by the analyst, not used in this report**" if d.get("excluded") else "")
                                          for d in pack["documents"]] or ["- None."])
    L += ["", "### F. Method", "",
          "- Evidence classes: verified fact, management claim, third-party claim, analyst calculation, analyst "
          "interpretation, analyst assumption, hypothesis, unavailable. This report never upgrades a classification.",
          "- Figures that the finance engine holds back (for example revenue whose GST treatment is not stated) are not "
          "used by diligence either; the gap says why.",
          "- Consumer findings are rule-based classifications of publicly collected records, not a representative survey.",
          "- The recommendation is fixed by rules (diligence decision gates and IC report gates); missing evidence can only "
          "lower it."]
    return {"blocks": [{"type": "appendix"}], "markdown": "\n".join(L) + "\n", "validation": dict(_APPENDIX_VALIDATION)}


# formulas of the analyst market model (finance/engine/market.py), for its TAM/SAM/SOM statements
MARKET_FORMULA = {"TAM": "sum over segments of units x addressable share x purchases per year x average price",
                  "SAM": "TAM x product of serviceable filters", "SOM": "SAM x obtainable share"}


def _input_ref(i: dict) -> str:
    v = f" = {i['value']}" if i.get("value") is not None else ""
    a = i.get("attributes") or {}
    name = a.get("driver") or i.get("metric") or i.get("kind")
    basis = f" ({a['basis'].replace('_', ' ')})" if a.get("driver") and a.get("basis") else ""
    return f"[{i['id']}] {name} {i.get('period') or ''}{v}{basis}".replace("  ", " ").strip()


def calculations_appendix(pack: dict) -> dict:
    """22. Every calculated number in the report, with its formula and its inputs. Inputs are cited by item id
    (Appendix 21) where the input is evidence; engine inputs show the recorded value and where it came from."""
    by_id = {i["id"]: i for i in pack["items"]}
    L, n = [], 0
    calcs = [i for i in pack["items"] if i.get("classification") in ("analyst_calculation", "unavailable")
             and (i.get("kind") in ("metric", "projection") or (i.get("kind") == "market_size" and i.get("derived_from"))
                  or i.get("origin") == "calculation")]
    diligence = [i for i in calcs if i["origin"] == "evidence_store"]
    engine = [i for i in calcs if i["origin"] == "calculation"]
    L += ["### A. Diligence calculations (from the run's figures)", ""]
    for i in diligence:
        a = i.get("attributes") or {}
        ins = [by_id[x] for x in i.get("derived_from") or [] if x in by_id]
        formula = a.get("formula") or (MARKET_FORMULA.get(i.get("metric") or "") if i["kind"] == "market_size" else None)
        if i["classification"] == "unavailable":
            L.append(f"- [{i['id']}] {i.get('metric')} {i.get('period') or ''}: **not computed**; formula `{formula}`; "
                     f"missing: {', '.join(a.get('missing') or []) or a.get('note') or 'inputs'}")
            continue
        n += 1
        L.append(f"- [{i['id']}] {i.get('metric')} {i.get('period') or ''} = **{i.get('value')}**{' ' + i['unit'] if i.get('unit') else ''}; "
                 f"formula `{formula}`; inputs: {'; '.join(_input_ref(x) for x in ins) or 'not linked'}"
                 f"{'' if a.get('inputs_verified') or i['kind'] == 'market_size' else ' _(inputs not all verified facts)_'}")
    if not diligence:
        L.append("- No diligence calculations: no diligence run has completed.")
    L += ["", "### B. Financial-engine calculations (from ingested statements and analyst models)", ""]
    for i in engine:
        a = i.get("attributes") or {}
        n += 1
        ins = "; ".join(f"{x['name']} = {x['value']}{' (' + x['source'] + ')' if x.get('source') else ''}"
                        for x in (a.get("inputs") or [])[:12]) or "see the model"
        L.append(f"- [{i['id']}] {i.get('metric')} {i.get('period') or ''} ({a.get('model')}, formula v{a.get('formula_version')}, "
                 f"{a.get('status')}): {_cell((i.get('text') or '').split('; formula:')[0], 400)}; formula `{a.get('formula') or 'see text'}`; inputs: {ins}")
    if not engine:
        L.append("- No financial-engine calculations: no statements analysed and no analyst model run.")
    L += ["", "### C. Valuation arithmetic in section 12", ""] + [x for x in _valuation_calcs(pack)[1:] if x]
    L += ["", f"_{n} calculated value(s). Every input cited by id resolves in Appendix 21; engine inputs show the value "
          "and the cell or assumption it came from._"]
    return {"blocks": [{"type": "appendix", "calculations": n}], "markdown": "\n".join(L) + "\n",
            "validation": dict(_APPENDIX_VALIDATION)}


def appendices(pack: dict) -> dict:
    """The single appendix section of the legacy 16-section layout (kept so earlier report versions regenerate)."""
    a, c = evidence_appendix(pack), calculations_appendix(pack)
    return {"blocks": a["blocks"] + c["blocks"], "markdown": a["markdown"] + "\n" + c["markdown"],
            "validation": dict(_APPENDIX_VALIDATION)}


BUILT_SECTIONS = {"evidence_appendix": evidence_appendix, "calculations_appendix": calculations_appendix,
                          "appendices": appendices}


def assemble(pack: dict, rec: dict, sections: dict[str, dict], meta: dict) -> str:
    """sections: key -> {status, markdown, generator, error}"""
    deal = pack["deal"]
    L = [f"# Investment Committee Report: {deal.get('company') or deal.get('title')}", "",
         f"Deal: {deal.get('title')} · report version {meta.get('version')} · generated {meta.get('generated_at')} · "
         f"generator: {meta.get('generator')} · evidence pack {pack['sha256'][:12]}", "",
         f"**Recommendation: {rec['label']}**", ""]
    warn = []
    if (pack.get("consumer") or {}).get("data_status") in ("synthetic", "mixed_synthetic"):
        warn.append("Consumer intelligence in this report is SYNTHETIC (mock Apify transport, fictional records).")
    failed = [k for k, v in sections.items() if v["status"] == "failed"]
    if failed:
        warn.append(f"{len(failed)} section(s) FAILED to generate and are shown as failures: {', '.join(failed)}.")
    if meta.get("generator") == "evidence_only":
        warn.append("Evidence-only draft: sections list the classified evidence and gaps; no model-written analysis.")
    L += [f"> **{w}**" for w in warn] + ([""] if warn else [])
    L += ["Classification key: Verified fact · Management claim · Third-party claim · Analyst calculation · Analyst "
          "interpretation · Analyst assumption · Hypothesis · Unavailable information. Citations [E#/F#/C#/Q#/…] resolve "
          "in the evidence appendix.", ""]
    for key, title in layout(sections):
        v = sections.get(key)
        L.append(f"## {title}")
        if v is None:
            L += ["_Not generated._", ""]
        elif v["status"] == "failed":
            L += [f"> **SECTION GENERATION FAILED** ({v.get('generator')}): {v.get('error')}", ""]
        else:
            L += [v["markdown"], ""]
    return "\n".join(L).rstrip() + "\n"
