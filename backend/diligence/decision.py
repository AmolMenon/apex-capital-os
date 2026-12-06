"""Decision gates: how far a drafted recommendation may go, given the open issues.

The drafting model (and, later, the analyst) proposes a recommendation and a
conviction. These gates only ever LOWER them; they identify deal-breakers, missing
decision-critical evidence and conditions. They do not decide an investment.

Issues are counted once per root cause: a source conflict, the risk that wraps it and
the red-team objection that restates it are one issue, not three.

Gates (most conservative wins):
* blocking information missing (playbook `blocks_investment`, or a deal-breaker check
  that could not be performed)                                  -> further diligence
* an open critical issue                                         -> further diligence
* more distinct unresolved high-severity issues than the playbook's
  `max_high_issues_for_conditions`                               -> further diligence
* any unresolved high-severity issue or critical information gap -> invest, subject to conditions
* consumer-derived signals (public comments) never limit the recommendation by
  themselves; they become hypotheses and information requests.

Conviction follows the open issues: limited to "low" when the recommendation is limited
to further diligence, and at most "medium" while any high-severity issue is open.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from diligence.playbook import DecisionPolicy
from diligence.schemas import RECOMMENDATION_ORDER, ObjectionResponse
from diligence.state import RunState

_SEV = {"low": 0, "medium": 1, "high": 2, "critical": 3}
_LEVEL = ("low", "medium", "high")


@dataclass
class Decision:
    recommendation: str
    conviction: str
    reasons: list[str] = field(default_factory=list)       # plain language; empty if not limited
    conditions: list[str] = field(default_factory=list)    # deterministic conditions precedent
    questions: list[str] = field(default_factory=list)     # hypotheses to verify
    issues: dict[str, tuple[str, str]] = field(default_factory=dict)   # root -> (severity, text)


def _short(text: str, n: int = 160) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def decide(proposed: str, model_conviction: str, state: RunState, responses: list[ObjectionResponse],
           policy: DecisionPolicy | None = None) -> Decision:
    policy = policy or DecisionPolicy()
    contradictions = {c.id: c for c in state.all("contradictions")}
    gaps = {g.id: g for g in state.all("gaps")}
    risks = state.all("risks")
    consumer_risk_ids = {r.id for r in risks if (r.rule or "").startswith("ci_")}
    issues: dict[str, tuple[str, str]] = {}

    def add(root: str, severity: str, text: str) -> None:
        cur = issues.get(root)
        if cur is None or _SEV[severity] > _SEV[cur[0]]:
            issues[root] = (severity, text if cur is None else cur[1])

    def describe(root: str, fallback: str) -> str:
        if root in contradictions:
            return f"Unresolved source conflict: {_short(contradictions[root].description)} ({root})"
        if root in gaps:
            return f"Missing: {gaps[root].item} ({root})"
        return f"{_short(fallback)} ({root})"

    # risks: wrappers of a conflict, gap or metric share that item's root
    for r in risks:
        if r.id in consumer_risk_ids or r.severity not in ("high", "critical"):
            continue
        if r.origin != "deterministic" and not r.description.evidence and r.severity != "critical":
            continue   # an unevidenced high model risk prompts analysis; a critical one still gates
        root = r.linked_ids[0] if r.origin == "deterministic" and r.linked_ids else r.id
        text = r.description.text if r.description.text.startswith(r.title) else f"{r.title}: {r.description.text}"
        add(root, r.severity, describe(root, text))
    # open (not rebutted) objections, rooted at what they challenge
    rebutted = {x.objection_id for x in responses if x.stance == "rebut"}
    for o in state.all("objections"):
        if o.id in rebutted or o.severity not in ("high", "critical") or o.target_id in consumer_risk_ids:
            continue
        root = o.target_id if o.target_id != "thesis" else o.id
        add(root, o.severity, describe(root, f"Red-team objection: {o.objection.text}"))
    # critical information gaps (blocking ones are handled as a separate gate below)
    for g in gaps.values():
        if g.critical and not g.blocking and g.origin != "consumer":
            add(g.id, "high", describe(g.id, g.item))

    limit, reasons = "invest", []

    def lower(to: str, why: str) -> None:
        nonlocal limit
        if RECOMMENDATION_ORDER.index(to) < RECOMMENDATION_ORDER.index(limit):
            limit = to
        reasons.append(why)

    for g in gaps.values():
        if g.blocking:
            note = " — possible evidence found in the data room but not extracted; analyst review required" \
                if g.search_status == "found_unextracted" else ""
            lower("further_diligence", f"Decision-critical information missing: {g.item}{note} ({g.id})")
    blocking = {g.id for g in gaps.values() if g.blocking}      # already a gate of their own
    critical = [t for r, (s, t) in issues.items() if s == "critical" and r not in blocking]
    high = [t for r, (s, t) in issues.items() if s == "high" and r not in blocking]
    for t in critical:
        lower("further_diligence", f"Critical issue: {t}")
    if len(high) > policy.max_high_issues_for_conditions:
        lower("further_diligence", f"{len(high)} distinct unresolved high-severity issues; more than "
                                   f"{policy.max_high_issues_for_conditions} cannot credibly be handled as "
                                   "investment conditions")
    for t in high:
        lower("invest_with_conditions", f"High-severity issue: {t}")

    capped = RECOMMENDATION_ORDER.index(proposed) > RECOMMENDATION_ORDER.index(limit)
    recommendation = limit if capped else proposed
    conviction = model_conviction
    if recommendation == "further_diligence" and capped:
        conviction = "low"
    elif high or critical:
        conviction = _LEVEL[min(_LEVEL.index(model_conviction), _LEVEL.index("medium"))]

    figure_metric = {f.id: f.metric for f in state.figures()}
    conditions = []
    for c in contradictions.values():
        if any(figure_metric.get(i) in policy.core_metrics for i in c.related):
            conditions.append(f"Reconcile the conflicting figures before closing: {_short(c.description, 240)} "
                              f"({c.id})")
    for g in gaps.values():
        if (g.blocking or g.critical) and g.origin != "consumer":
            conditions.append(f"{g.request} ({g.id})")
    questions = [f"{g.item}: {g.request} ({g.id})" for g in gaps.values() if g.origin == "consumer"]
    return Decision(recommendation=recommendation, conviction=conviction, reasons=reasons if capped else [],
                    conditions=conditions, questions=questions, issues=issues)
