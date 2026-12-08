"""Financial engine service: run the fact analysis, save versioned analyst models, compute and persist calculations.

Nothing here invents a number: the fact analysis reads ingested facts; models compute only from the inputs the
analyst saved (each input may cite a fin_fact, which must belong to the same deal). A model save that the engine
cannot compute is rejected and not stored.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from typing import Optional

from agent_runtime.common import utcnow
from db import models as m
from finance.engine import analysis as AN
from finance.engine import captable as CT
from finance.engine import cash as CASH
from finance.engine import exits as EX
from finance.engine import market as MK
from finance.engine import returns as R
from finance.engine import scenarios as SC
from finance.engine import unit_economics as UE
from finance.engine import waterfall as W
from finance.engine.core import ENGINE_VERSION, Calc, D, EngineInputError, plain
from finance.ingest_store import FinanceIngestStore


def _uid() -> str:
    return str(uuid.uuid4())


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(plain(obj), sort_keys=True, default=str).encode()).hexdigest()


def _date(v, name: str) -> date:
    try:
        return v if isinstance(v, date) else date.fromisoformat(str(v))
    except ValueError:
        raise EngineInputError(f"{name} must be a date (YYYY-MM-DD)")


# ------------------------------------------------------------------------------------------------ model kinds
def _round_from_inputs(inputs: dict) -> tuple[CT.CapTable, Optional[CT.RoundResult]]:
    table = CT.parse_cap_table(inputs.get("cap_table") or {})
    r = inputs.get("round")
    if not r:
        return table, None
    nc = r.get("new_class") or {}
    new_class = CT.ShareClass(name=nc.get("name") or r.get("name") or "New preferred",
                              seniority=int(nc.get("seniority", 1)),
                              liq_pref_multiple=D(nc.get("liq_pref_multiple", 1), "liq_pref_multiple"),
                              participating=bool(nc.get("participating", False)),
                              participation_cap=D(nc["participation_cap"]) if nc.get("participation_cap") else None)
    convs = tuple(CT.Convertible(holder=c["holder"], kind=c["kind"], amount=D(c["amount"], "convertible amount"),
                                 valuation_cap=D(c["valuation_cap"]) if c.get("valuation_cap") else None,
                                 discount=D(c.get("discount") or 0), interest_rate=D(c.get("interest_rate") or 0),
                                 issue_date=_date(c["issue_date"], "issue_date") if c.get("issue_date") else None)
                  for c in r.get("convertibles") or [])
    res = CT.priced_round(table, pre_money=r.get("pre_money"), investments=r.get("investments") or {},
                          new_class=new_class, pool_target_post_pct=r.get("pool_target_post_pct"),
                          convertibles=convs,
                          close_date=_date(r["close_date"], "close_date") if r.get("close_date") else None)
    return table, res


def compute_model(kind: str, inputs: dict, resolve_model=None) -> list[tuple[str, Calc]]:
    """Returns [(section, Calc)]. resolve_model(kind, name) -> inputs of another saved model (latest version).
    Malformed inputs (missing keys, wrong types) are reported as EngineInputError, never as a server error."""
    if not isinstance(inputs, dict):
        raise EngineInputError("inputs must be an object")
    try:
        return _compute(kind, inputs, resolve_model)
    except EngineInputError:
        raise
    except KeyError as e:
        raise EngineInputError(f"missing input {e}")
    except (TypeError, ValueError, ArithmeticError, AttributeError) as e:
        raise EngineInputError(f"malformed input: {e}")


def _compute(kind: str, inputs: dict, resolve_model) -> list[tuple[str, Calc]]:
    out: list[tuple[str, Calc]] = []
    if kind == "cap_table_round":
        table, res = _round_from_inputs(inputs)
        out.append(("cap_table", Calc("pre_round_ownership", table.ownership(), "table", "holder shares / FD shares",
                                      assumptions=["fully diluted = issued + granted options + unallocated pool"])))
        if res:
            out += [("round", c) for c in res.calcs]
            for holder in inputs.get("pro_rata_holders") or []:
                out.append(("round", CT.pro_rata_entitlement(table, holder,
                                                             sum(D(v) for v in inputs["round"]["investments"].values()))))
            final = res.table
        else:
            final = table
        for ev in inputs.get("waterfall_exit_values") or []:
            out.append(("waterfall", W.waterfall(final, ev)))
    elif kind == "exit_returns":
        invs = [{"date": _date(i["date"], "investment date"), "amount": i["amount"]} for i in inputs.get("investments") or []]
        scen = [dict(s, exit_date=_date(s["exit_date"], "exit date")) for s in inputs.get("exit_scenarios") or []]
        if not scen:
            raise EngineInputError("at least one exit scenario is required")
        if inputs.get("cap_table_model"):
            if resolve_model is None:
                raise EngineInputError("cap table models cannot be resolved here")
            ref = resolve_model("cap_table_round", inputs["cap_table_model"])
            if ref is None:
                raise EngineInputError(f"no saved cap table model named {inputs['cap_table_model']!r}")
            table, res = _round_from_inputs(ref)
            final = res.table if res else table
            out += [("returns", c) for c in EX.scenario_returns(investments=invs, exit_scenarios=scen, cap_table=final,
                                                                fund_holder=inputs.get("fund_holder"),
                                                                currency=inputs.get("currency"))]
        else:
            path = EX.ownership_after_dilution(inputs.get("entry_ownership"), inputs.get("future_rounds") or [])
            out.append(("returns", path))
            out += [("returns", c) for c in EX.scenario_returns(
                investments=invs, exit_scenarios=scen, ownership_at_exit=path.value[-1]["ownership"],
                currency=inputs.get("currency"))]
        flows = inputs.get("irr_cash_flows")
        if flows:
            out.append(("returns", R.irr(flows)))
    elif kind == "scenarios":
        out += [("scenarios", c) for c in SC.run_scenarios(inputs.get("scenarios") or {},
                                                            buffer_months=int(inputs.get("buffer_months", 6)),
                                                            currency=inputs.get("currency"))]
        sens = inputs.get("sensitivity")
        if sens:
            out.append(("scenarios", SC.sensitivity(inputs["scenarios"]["base"], **sens)))
    elif kind == "cohorts":
        cohorts = inputs.get("cohorts") or []
        if not cohorts:
            raise EngineInputError("at least one cohort is required")
        if any(c.get("active_by_month") for c in cohorts):
            out.append(("cohorts", UE.retention_matrix([c for c in cohorts if c.get("active_by_month")])))
        for c in cohorts:
            if c.get("revenue_by_month"):
                out += [("cohorts", x) for x in UE.cohort_ltv(
                    c, cac=inputs.get("cac"), contribution_margin_pct=inputs.get("contribution_margin_pct"),
                    horizon_months=int(inputs.get("horizon_months", 24)),
                    monthly_retention_decay=inputs.get("monthly_retention_decay"), currency=inputs.get("currency"),
                    source=inputs.get("source"))]
    elif kind == "inventory_ageing":
        out.append(("working_capital", CASH.inventory_ageing(inputs.get("buckets") or {})))
    elif kind == "fx":
        for c in inputs.get("conversions") or []:
            out.append(("fx", R.fx_convert(c.get("amount"), c.get("rate"), c.get("from", ""), c.get("to", ""),
                                           _date(c["rate_date"], "rate_date") if c.get("rate_date") else None,
                                           c.get("rate_source"))))
    elif kind == "market_sizing":
        out += [("market", c) for c in MK.bottom_up(inputs)]
    elif kind == "analysis_config":
        cm = inputs.get("cm_definition")
        if cm and cm not in UE.DEFINITIONS:
            raise EngineInputError(f"unknown contribution-margin definition {cm}; one of {', '.join(UE.DEFINITIONS)}")
        unknown = set(inputs) - {"cm_definition"}
        if unknown:
            raise EngineInputError(f"unknown setting(s): {', '.join(sorted(unknown))}")
    else:
        raise EngineInputError(f"unknown model kind {kind}")
    return out


def _check_fact_refs(db, decision_id: int, obj) -> None:
    """Every {"type": "fin_fact", "id": ...} cited in the inputs must be a fact of this deal."""
    refs = set()

    def walk(o):
        if isinstance(o, dict):
            if o.get("type") == "fin_fact" and o.get("id"):
                refs.add(str(o["id"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    if refs:
        found = {p for (p,) in db.query(m.FinFact.public_id).filter(m.FinFact.public_id.in_(refs),
                                                                   m.FinFact.decision_id == decision_id)}
        missing = refs - found
        if missing:
            raise EngineInputError(f"cited financial fact(s) not found in this deal: {', '.join(sorted(missing))}")


# ----------------------------------------------------------------------------------------------- persistence
def _counts(rows: list[tuple[str, dict]]) -> dict:
    st = [d["validation"]["status"] for _, d in rows]
    return {"calculations": len(st), "warnings": sum(s in ("warning", "invalid") for s in st),
            "unavailable": sum(s == "unavailable" for s in st)}


def _store_run(db, decision, user_id, kind, model, rows: list[tuple[str, dict]], inputs_sha, summary) -> m.FinCalcRun:
    """rows: [(section, Calc.as_dict())]."""
    now = utcnow()
    run = m.FinCalcRun(public_id=_uid(), workspace_id=decision.workspace_id, decision_id=decision.id, kind=kind,
                       model_id=model.id if model else None, engine_version=ENGINE_VERSION, inputs_sha256=inputs_sha,
                       status="complete", summary=summary, created_by=user_id, created_at=now)
    db.add(run)
    db.flush()
    for section, d in rows:
        period = d.get("period")
        db.add(m.FinCalculation(public_id=_uid(), workspace_id=decision.workspace_id, decision_id=decision.id,
                                run_id=run.id, section=section, metric=d["metric"][:80],
                                period=str(period)[:80] if period else None, status=d["validation"]["status"],
                                result=plain(d), created_at=now))
    return run


def latest_model(db, decision_id: int, kind: str, name: str) -> Optional[m.FinModel]:
    return (db.query(m.FinModel).filter_by(decision_id=decision_id, kind=kind, name=name)
            .order_by(m.FinModel.version_no.desc()).first())


def save_model(db, decision, user_id, kind: str, name: str, inputs: dict, notes: Optional[str]) -> tuple:
    if kind not in m.FIN_MODEL_KINDS:
        raise EngineInputError(f"unknown model kind {kind}")
    name = (name or "").strip() or "default"
    _check_fact_refs(db, decision.id, inputs)

    def resolve(k, n):
        mm = latest_model(db, decision.id, k, n)
        return mm.inputs if mm else None
    calcs = compute_model(kind, inputs, resolve)          # raises EngineInputError -> nothing stored
    prev = latest_model(db, decision.id, kind, name)
    sha = _sha(inputs)
    model = m.FinModel(public_id=_uid(), workspace_id=decision.workspace_id, decision_id=decision.id, kind=kind,
                       name=name[:120], version_no=(prev.version_no + 1) if prev else 1, inputs=plain(inputs),
                       inputs_ordered=plain(inputs), inputs_sha256=sha, notes=notes, created_by=user_id, created_at=utcnow())
    db.add(model)
    db.flush()
    rows = [(sec, c.as_dict()) for sec, c in calcs]
    run = _store_run(db, decision, user_id, "model", model, rows, sha,
                     {"model_kind": kind, "model_name": model.name, "version_no": model.version_no} | _counts(rows))
    return model, run


def run_fact_analysis(db, decision, user_id) -> m.FinCalcRun:
    store = FinanceIngestStore(db, decision.workspace_id, decision.id)
    facts = store.current_facts()
    profile = db.query(m.DealProfile).filter_by(decision_id=decision.id).first()
    cfg = latest_model(db, decision.id, "analysis_config", "default")
    override = (cfg.inputs or {}).get("cm_definition") if cfg else None
    docs = {d.id: d.filename for d in db.query(m.DocDocument).filter_by(decision_id=decision.id)}
    result = AN.analyse(facts, business_model=profile.business_model if profile else None,
                        definition_override=override, doc_names=docs)
    rows = [(section, d) for section, items in result["sections"].items() for d in items]
    sha = _sha([f.public_id for f in facts] + [override, profile.business_model if profile else None])
    summary = {"facts_used": len(facts), "periods": result["periods"], "conflicts": result["conflicts"],
               "projections": result["projections"], "definition": result["definition"]} | _counts(rows)
    return _store_run(db, decision, user_id, "fact_analysis", None, rows, sha, plain(summary))


def run_view(db, run: m.FinCalcRun) -> dict:
    calcs = db.query(m.FinCalculation).filter_by(run_id=run.id).order_by(m.FinCalculation.id).all()
    sections: dict[str, list] = {}
    for c in calcs:
        sections.setdefault(c.section, []).append(c.result | {"id": c.public_id})
    model = db.get(m.FinModel, run.model_id) if run.model_id else None
    return {"id": run.public_id, "kind": run.kind, "engine_version": run.engine_version, "status": run.status,
            "created_at": run.created_at.isoformat(), "summary": run.summary, "sections": sections,
            "model": model_view(model) if model else None}


def model_view(mm: m.FinModel) -> dict:
    # inputs_ordered keeps the order the analyst entered (JSONB does not); older rows fall back to inputs
    inputs = mm.inputs_ordered if mm.inputs_ordered is not None else mm.inputs
    return {"id": mm.public_id, "kind": mm.kind, "name": mm.name, "version_no": mm.version_no, "inputs": inputs,
            "notes": mm.notes, "created_at": mm.created_at.isoformat(), "created_by": mm.created_by}


def calculation_view(db, workspace_ids, calc_id: str) -> Optional[dict]:
    c = db.query(m.FinCalculation).filter_by(public_id=calc_id).first()
    if c is None or c.workspace_id not in workspace_ids:
        return None
    return c.result | {"id": c.public_id, "section": c.section, "decision_id": c.decision_id,
                       "run": db.get(m.FinCalcRun, c.run_id).public_id}
