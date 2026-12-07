"""Deterministic red-team challenges and the top-5 questions for management, derived from the evidence pack.

Both are rules over items already in the pack; every output cites the pack items that triggered it, so a reader can
check the basis. Challenges are classified as hypotheses (they say what could be wrong, not that it is); questions
are classified as unavailable information (they say what is not yet known).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Optional

CHALLENGE_VERSION = "red-team-rules-1"
QUESTION_VERSION = "top-questions-2"


def _dec(v) -> Optional[Decimal]:
    try:
        return Decimal(str(v)) if v not in (None, "", "unavailable") else None
    except (InvalidOperation, ValueError):
        return None


def _calc(items, metric, latest=True):
    hits = [i for i in items if i.get("origin") == "calculation" and i.get("metric") == metric]
    if not hits:
        return None
    return sorted(hits, key=lambda i: i.get("period") or "")[-1] if latest else hits


def challenges(items: list[dict]) -> list[dict]:
    out = []

    def add(rule, text, cites, severity):
        out.append({"origin": "red_team_rules", "kind": "objection", "module": "red_team", "key": f"rt_{rule}",
                    "text": text, "classification": "hypothesis",
                    "attributes": {"rule": rule, "severity": severity, "cites": cites, "version": CHALLENGE_VERSION},
                    "sources": [{"title": "Red-team rule", "location": rule, "quote": "cites " + ", ".join(cites)}]})

    claim = next((i for i in items if i.get("origin") == "calculation" and
                  i.get("metric") in ("claimed_tam_vs_bottom_up", "claimed_sam_vs_bottom_up") and
                  (i.get("attributes") or {}).get("status") == "warning"), None)
    if claim:
        add("market_overstated", "The market size claimed in the materials is not supported by the bottom-up "
            "estimate; if the bottom-up figure is right, the exit and growth case built on the claimed market is "
            "overstated.", [claim["id"]], "high")
    rw = _calc(items, "runway_months")
    if rw and _dec(rw.get("value")) is not None and _dec(rw["value"]) < 12:
        add("runway", f"Runway is {_dec(rw['value']).quantize(Decimal('0.1'))} months; the company may need to raise before milestones that would "
            "justify the proposed valuation are reached, so the round may be followed by a down or bridge round.",
            [rw["id"]], "high")
    cm3 = _calc(items, "cm3")
    if cm3 and _dec(cm3.get("value")) is not None and _dec(cm3["value"]) < 0:
        add("negative_cm3", f"Contribution after marketing is negative in {cm3.get('period')}; growth funded by this "
            "round may enlarge losses rather than reach scale economies.", [cm3["id"]], "high")
    cac = _calc(items, "cac")
    ltv = _calc(items, "ltv_to_cac")
    if cac and not ltv:
        add("ltv_unproven", "CAC is measured but lifetime value is not: there is no cohort evidence that customers "
            "repay their acquisition cost.", [cac["id"]], "medium")
    cq = [i for i in items if i.get("kind") == "consumer_question"]
    anecdotal = [i for i in cq if "support: anecdotal" in (i.get("text") or "")]
    if cq and len(anecdotal) == len(cq):
        add("consumer_anecdotal", "Every consumer-evidence answer is anecdotal (small or single-source sample); "
            "claims of brand love or product-market fit are not established by the consumer data.",
            [i["id"] for i in anecdotal[:4]], "medium")
    comps = [i for i in items if i.get("kind") == "competitor"]
    if not comps:
        add("no_competition_view", "No competitor is recorded: the absence of identified competition is more likely "
            "a gap in diligence than a moat.", [], "medium")
    mgmt = [i for i in items if i.get("classification") == "management_claim" and i.get("kind") in ("figure", "metric")]
    verified = [i for i in items if i.get("classification") == "verified_fact"]
    if mgmt and not verified:
        add("unverified_numbers", f"{len(mgmt)} financial figure(s) rest on management claims and none is verified "
            "against audited accounts or bank records.", [i["id"] for i in mgmt[:4]], "medium")
    conflicts = [i for i in items if i.get("kind") == "contradiction"]
    if conflicts:
        add("conflicting_sources", f"{len(conflicts)} contradiction(s) between sources are unresolved; the figures "
            "of record may change.", [i["id"] for i in conflicts[:4]], "medium")
    return out


def top_questions(items: list[dict], limit: int = 5) -> list[dict]:
    """Rank open questions: unmitigated high risks, red-team challenges, high-priority information requests,
    calculation warnings, then consumer-evidence limits. Ties keep pack order."""
    cands, warns, challenged = [], {}, set()
    for i in items:
        k, a = i.get("kind"), i.get("attributes") or {}
        if k == "risk" and i.get("origin") == "risk_register" and a.get("status") in ("open", "mitigating"):
            w = {"critical": 100, "high": 80, "medium": 40, "low": 10}[a.get("impact", "low")] + (10 if not a.get("mitigation") else 0)
            cands.append((w, f"What evidence resolves the risk '{a.get('title')}'"
                             f"{'' if a.get('mitigation') else ' and what is the mitigation'}?", i["id"]))
        elif k == "objection" and i.get("origin") == "red_team_rules":
            w = 70 if a.get("severity") == "high" else 45
            head = re.split(r";|: |\. ", i["text"], maxsplit=1)[0].rstrip(". ")
            cands.append((w, f"How does management answer the challenge that {head[0].lower() if head[1:2].islower() else head[0]}{head[1:]}?", i["id"]))
            challenged.update(a.get("cites") or [])
        elif k == "information_request":
            w = {"high": 60, "critical": 75, "medium": 35}.get(str(a.get("priority")), 20)
            cands.append((w, i["text"], i["id"]))
        elif i.get("origin") == "calculation" and a.get("status") == "warning":
            warns.setdefault(i.get("metric"), []).append(i)
    # one question per metric with warnings (not one per period), naming the periods affected
    for metric, ws in warns.items():
        ws = [w for w in ws if w["id"] not in challenged]     # already asked through the challenge that cites it
        if not ws:
            continue
        periods = sorted(p for p in (w.get("period") for w in ws) if p)
        span = f" ({periods[0]} to {periods[-1]}, {len(periods)} period(s))" if len(periods) > 1 else \
            (f" {periods[0]}" if periods else "")
        why = (ws[0].get("text") or "").split("[warning: ")[-1].rstrip("]")
        for p in periods:
            why = why.replace(f" for {p}", "")
        cands.append((30, f"Explain {metric}{span}: {why[:200]}", [w["id"] for w in ws][:6]))
    seen, out = set(), []
    for w, q, cid in sorted(cands, key=lambda c: -c[0]):
        norm = q.lower()[:80]
        if norm in seen:
            continue
        seen.add(norm)
        cites = cid if isinstance(cid, list) else [cid]
        out.append({"origin": "top_questions", "kind": "top_question", "module": "recommendation",
                    "key": f"tq_{len(out) + 1}", "text": q, "classification": "unavailable",
                    "attributes": {"rank": len(out) + 1, "weight": w, "cites": cites, "version": QUESTION_VERSION},
                    "sources": [{"title": "Top-questions rule", "location": f"rank {len(out) + 1}",
                                 "quote": "cites " + ", ".join(cites)}]})
        if len(out) == limit:
            break
    return out
