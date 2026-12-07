"""Risk register per deal: analyst risks, risks adopted from deterministic rules over the financial engine,
market sizing, the competitor register and consumer evidence, and risks imported from the evidence store.

Rule suggestions are computed on read and never stored until an analyst adopts one; each carries the calculation
or count that triggered it. Nothing here decides that a risk is real: it flags what the evidence shows.
"""
from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Optional

from agent_runtime.common import utcnow
from db import models as m
from deals.service import DealError, record

FIELDS = ("title", "category", "description", "likelihood", "impact", "mitigation", "owner_user_id", "evidence")
SCORE = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def risk_view(r: m.DealRisk) -> dict:
    return {"id": r.public_id, "risk_key": r.risk_key, "title": r.title, "category": r.category,
            "description": r.description, "likelihood": r.likelihood, "impact": r.impact,
            "rating": SCORE[r.likelihood] * SCORE[r.impact], "status": r.status, "status_reason": r.status_reason,
            "mitigation": r.mitigation, "owner_user_id": r.owner_user_id, "origin": r.origin, "evidence": r.evidence,
            "version_no": r.version_no, "created_at": r.created_at.isoformat(), "updated_at": r.updated_at.isoformat()}


def _validate(db, decision, values: dict, creating: bool) -> dict:
    out = {}
    for k, v in values.items():
        if k not in FIELDS:
            raise DealError(422, "UNKNOWN_FIELD", "Unknown field", k)
        if isinstance(v, str):
            v = v.strip() or None
        if k == "title" and (not v or len(v) > 300):
            raise DealError(422, "TITLE_REQUIRED", "A risk needs a title (at most 300 characters)")
        if k == "category" and v not in m.RISK_CATEGORIES:
            raise DealError(422, "INVALID_CATEGORY", "Unknown category", ", ".join(m.RISK_CATEGORIES))
        if k == "likelihood" and v not in m.RISK_LEVELS:
            raise DealError(422, "INVALID_LIKELIHOOD", "Likelihood is low, medium or high")
        if k == "impact" and v not in m.RISK_IMPACTS:
            raise DealError(422, "INVALID_IMPACT", "Impact is low, medium, high or critical")
        if k == "owner_user_id" and v is not None:
            if not db.query(m.WorkspaceMembership).filter_by(workspace_id=decision.workspace_id, user_id=v).first():
                raise DealError(422, "OWNER_NOT_MEMBER", "The owner must be a member of the workspace")
        if k == "evidence":
            v = v or []
            if not isinstance(v, list) or not all(isinstance(e, dict) and e.get("type") for e in v):
                raise DealError(422, "INVALID_EVIDENCE", "Evidence is a list of references with a type")
        out[k] = v
    if creating:
        for req in ("title", "category", "likelihood", "impact"):
            if not out.get(req):
                raise DealError(422, f"{req.upper()}_REQUIRED", f"A risk needs a {req}")
        out.setdefault("evidence", [])
    return out


def add_risk(db, decision: m.Decision, actor_id: Optional[int], values: dict, *, origin: str = "analyst",
             risk_key: Optional[str] = None) -> m.DealRisk:
    vals = _validate(db, decision, values, creating=True)
    key = risk_key or f"analyst:{uuid.uuid4()}"
    if db.query(m.DealRisk).filter_by(decision_id=decision.id, risk_key=key).first():
        raise DealError(409, "RISK_EXISTS", "This risk is already in the register", key)
    now = utcnow()
    r = m.DealRisk(public_id=str(uuid.uuid4()), workspace_id=decision.workspace_id, decision_id=decision.id,
                   risk_key=key[:120], status="open", origin=origin, version_no=1, created_by=actor_id,
                   created_at=now, updated_at=now, **vals)
    db.add(r)
    db.flush()
    record(db, decision, actor_id, "risk_added", f"Risk added: {r.title}",
           {"risk_id": r.public_id, "origin": origin, "rating": SCORE[r.likelihood] * SCORE[r.impact]})
    return r


def update_risk(db, decision, actor_id, r: m.DealRisk, values: dict, expected_version: Optional[int]) -> m.DealRisk:
    if expected_version is not None and expected_version != r.version_no:
        raise DealError(409, "VERSION_CONFLICT", "The risk was changed by someone else",
                        f"current version is {r.version_no}")
    vals = _validate(db, decision, values, creating=False)
    changes = {}
    for k, v in vals.items():
        if getattr(r, k) != v:
            changes[k] = {"from": getattr(r, k), "to": v}
            setattr(r, k, v)
    if changes:
        r.version_no += 1
        r.updated_at = utcnow()
        record(db, decision, actor_id, "risk_updated", f"Risk updated: {r.title}",
               {"risk_id": r.public_id, "changes": changes})
    return r


def set_status(db, decision, actor_id, r: m.DealRisk, status: str, reason: Optional[str],
               expected_version: Optional[int] = None) -> m.DealRisk:
    if status not in m.RISK_STATUS:
        raise DealError(422, "INVALID_STATUS", "Unknown status", ", ".join(m.RISK_STATUS))
    if expected_version is not None and expected_version != r.version_no:
        raise DealError(409, "VERSION_CONFLICT", "The risk was changed by someone else")
    if status in ("closed", "accepted") and not (reason or "").strip():
        raise DealError(422, "REASON_REQUIRED", f"Give a reason for marking the risk {status}")
    if status == "mitigating" and not (r.mitigation or "").strip():
        raise DealError(422, "MITIGATION_REQUIRED", "Record the mitigation before marking the risk as mitigating")
    if r.status != status:
        old = r.status
        r.status, r.status_reason, r.version_no, r.updated_at = status, reason, r.version_no + 1, utcnow()
        record(db, decision, actor_id, "risk_status", f"Risk {status}: {r.title}",
               {"risk_id": r.public_id, "from": old, "to": status, "reason": reason})
    return r


# ------------------------------------------------------------------------------------------- rule suggestions
def _latest_fact_run(db, decision_id):
    return (db.query(m.FinCalcRun).filter_by(decision_id=decision_id, kind="fact_analysis")
            .order_by(m.FinCalcRun.id.desc()).first())


def _calcs(db, run) -> list[m.FinCalculation]:
    return db.query(m.FinCalculation).filter_by(run_id=run.id).order_by(m.FinCalculation.id).all() if run else []


def _ref(c: m.FinCalculation) -> dict:
    return {"type": "calculation", "calc_id": c.public_id, "metric": c.metric, "period": c.period,
            "value": c.result.get("value") if not isinstance(c.result.get("value"), (dict, list)) else None}


def suggestions(db, decision: m.Decision) -> list[dict]:
    from decimal import Decimal, InvalidOperation

    out = []

    def add(rule, title, category, likelihood, impact, why, evidence):
        out.append({"rule": rule, "risk_key": f"rule:{rule}", "title": title, "category": category,
                    "likelihood": likelihood, "impact": impact, "why": why, "evidence": evidence})

    calcs = _calcs(db, _latest_fact_run(db, decision.id))
    by_metric: dict[str, list] = {}
    for c in calcs:
        by_metric.setdefault(c.metric, []).append(c)
    for c in by_metric.get("runway_months", []):
        v = c.result.get("value")
        if v is not None and Decimal(str(v)) < 12:
            months = Decimal(str(v))
            add("runway_short", f"Runway of {months:.1f} months at the recent burn", "financial",
                "high", "critical" if months < 6 else "high",
                "Cash runs out before a typical next round can close; dilution or a bridge is likely.", [_ref(c)])
    cm3 = [c for c in by_metric.get("cm3", []) if c.result.get("value") is not None]
    if cm3:
        last = cm3[-1]
        if Decimal(str(last.result["value"])) < 0:
            add("cm3_negative", f"Negative contribution after marketing (CM3) in {last.period}", "unit_economics",
                "high", "high", "Growth consumes cash at the contribution level; scale alone does not fix it.",
                [_ref(last)])
    for c in by_metric.get("channel_concentration", []):
        if c.status == "warning":
            add(f"concentration_{c.period}", f"Channel concentration in {c.period}", "operations", "medium", "high",
                "; ".join(c.result["validation"]["issues"]), [_ref(c)])
            break
    for c in by_metric.get("cash_bridge", []):
        if c.status == "warning":
            add("cash_unreconciled", f"Cash does not reconcile in {c.period}", "governance", "medium", "high",
                "Unexplained cash movements point to reporting gaps or omitted flows.", [_ref(c)])
            break
    for c in by_metric.get("gross_to_net_bridge", []):
        if c.status == "warning":
            add("gross_to_net_gap", f"Gross-to-net gap not explained in {c.period}", "financial", "medium", "medium",
                "; ".join(c.result["validation"]["issues"]), [_ref(c)])
            break
    run = _latest_fact_run(db, decision.id)
    if run and (run.summary or {}).get("conflicts"):
        n = len(run.summary["conflicts"])
        add("financial_conflicts", f"{n} conflicting reported financial figure(s)", "financial", "medium", "high",
            "Different documents report different values for the same line and period; the figures of record are "
            "not settled.", [{"type": "calculation_run", "run_id": run.public_id, "conflicts": n}])
    material = db.query(m.FinIngestIssue).filter_by(decision_id=decision.id, severity="material").count()
    if material:
        add("material_ingestion_issues", f"{material} material data-quality issue(s) in ingested financials",
            "financial", "medium", "medium", "Formula errors, merged cells, unit or period problems were found in the "
            "company's workbooks.", [{"type": "ingestion_issues", "severity": "material", "count": material}])
    # market sizing claims
    mm = (db.query(m.FinModel).filter_by(decision_id=decision.id, kind="market_sizing")
          .order_by(m.FinModel.version_no.desc()).first())
    if mm:
        mrun = db.query(m.FinCalcRun).filter_by(model_id=mm.id).order_by(m.FinCalcRun.id.desc()).first()
        for c in _calcs(db, mrun):
            if c.metric.startswith("claimed_") and c.status == "warning":
                ratio = (c.result.get("value") or {}).get("ratio")
                add("market_claim_unsupported", "Claimed market size is not supported by the bottom-up estimate",
                    "market", "medium", "medium",
                    f"The claimed market is {_fmt_ratio(ratio)}x the bottom-up estimate; the opportunity may be "
                    "overstated.", [_ref(c)])
                break
    else:
        add("market_unsized", "Market size not independently estimated", "market", "medium", "medium",
            "No bottom-up market sizing is recorded; any TAM in the materials is unchallenged.", [])
    if not db.query(m.MarketCompetitor).filter_by(decision_id=decision.id, active=True).count():
        add("competition_unassessed", "Competitive landscape not assessed", "competition", "medium", "medium",
            "No competitor is recorded in the register.", [])
    co = db.query(m.CICompany).filter_by(decision_id=decision.id).order_by(m.CICompany.id).first()
    if co is not None:
        from consumer_intel import analysis as A
        ins = A.insights(db, co)
        qs = {q["key"]: q for q in ins.get("questions") or []}
        h = qs.get("safety_health")
        if h and h["supporting_items"]:
            add("consumer_health_complaints", f"Health or safety complaints in {h['supporting_items']} consumer item(s)",
                "product", "medium", "critical" if h["supporting_items"] >= 5 else "high",
                f"{h['independent_authors']} independent author(s); support {h['support']}. Verify with the "
                "company's complaint log and regulatory filings.",
                [{"type": "consumer_question", "key": "safety_health", "items": h["supporting_items"]}])
        sw = qs.get("switching")
        if sw and sw["supporting_items"] and (sw["share_of_sample"] or 0) >= 0.1:
            add("consumer_switching", "Consumers report switching away", "consumer", "medium", "high",
                f"{sw['supporting_items']} items ({sw['share_of_sample']:.0%} of the sample).",
                [{"type": "consumer_question", "key": "switching", "items": sw["supporting_items"]}])
    adopted = {k for (k,) in db.query(m.DealRisk.risk_key).filter_by(decision_id=decision.id)}
    for s in out:
        s["adopted"] = s["risk_key"] in adopted
    return out


def adopt(db, decision, actor_id, rule: str) -> m.DealRisk:
    s = next((x for x in suggestions(db, decision) if x["rule"] == rule), None)
    if s is None:
        raise DealError(404, "NO_SUCH_SUGGESTION", "The rule does not currently flag this deal", rule)
    if s["adopted"]:
        raise DealError(409, "RISK_EXISTS", "This suggestion is already in the register")
    origin = "consumer_rule" if rule.startswith("consumer_") else "engine_rule"
    return add_risk(db, decision, actor_id, {"title": s["title"], "category": s["category"],
                                             "likelihood": s["likelihood"], "impact": s["impact"],
                                             "description": s["why"], "evidence": s["evidence"]},
                    origin=origin, risk_key=s["risk_key"])


def register(db, decision, include_closed: bool = True) -> dict:
    q = db.query(m.DealRisk).filter_by(decision_id=decision.id)
    if not include_closed:
        q = q.filter(m.DealRisk.status != "closed")
    risks = sorted(q.all(), key=lambda r: (-(SCORE[r.likelihood] * SCORE[r.impact]), r.created_at))
    open_ = [r for r in risks if r.status in ("open", "mitigating")]
    return {"items": [risk_view(r) for r in risks],
            "summary": {"open": len(open_), "critical_or_high_open": sum(1 for r in open_ if r.impact in ("critical", "high")),
                        "without_mitigation": sum(1 for r in open_ if not r.mitigation),
                        "by_category": {c: sum(1 for r in open_ if r.category == c) for c in
                                        sorted({r.category for r in open_})}},
            "suggestions": suggestions(db, decision)}


def _fmt_ratio(v) -> str:
    """Two decimals for display; the exact ratio stays in the cited calculation."""
    try:
        return f"{Decimal(str(v)):.2f}"
    except (InvalidOperation, ValueError, TypeError):
        return str(v)
