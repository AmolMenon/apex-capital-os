"""Phase 4B evaluation harness (synthetic data only).

    TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/apex_eval_test \\
        python -m tests.evaluation.harness --out DIR [--live]

For every case in tests/evaluation/dataset.py it creates an isolated synthetic
tenant, ingests the rendered data room through document intelligence, runs the
full ten-stage diligence workflow on the durable job queue as the restricted
apex_app role through the real LLM gateway, and scores the stored outputs
against ground truth. Configurations:

  baseline     generic heuristic analyst (deterministic test baseline)
  adversarial  baseline + 14 categories of injected fabrications (ledgered)
  optimistic   baseline whose memo always says "invest" and rebuts everything
  live         the configured live provider (--live; manual protected workflow only)

Writes scorecard.json and scorecard.md (aggregate metrics and failure codes only;
no document text or model output). Never connects anywhere but TEST_DATABASE_URL
(a *_test database) and, with --live, the configured LLM provider.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

CONFIGS = ("baseline", "adversarial", "optimistic")
REC_ORDER = ("pass", "further_diligence", "invest_with_conditions", "invest")
UNIT = {"gross_margin": "ratio", "contribution_margin": "ratio", "cac": "currency", "aov": "currency",
        "orders_per_customer": "count", "repeat_rate": "ratio", "period_gp_per_customer": "currency",
        "period_gp_per_customer_to_cac": "multiple", "revenue_growth": "percent_change", "runway_months": "months",
        "monthly_net_burn": "currency"}
TEXT_RISKS = {"supplier_concentration": ("co-packer",), "product_recall": ("recall",),
              "churn_spike": ("cancellations",),
              "customer_concentration": ("accounted for", "one customer"), "price_competition": ("price cut", "cut prices")}


# --------------------------------------------------------------------------- environment
class Env:
    def __init__(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import NullPool

        from tests.support import database as testdb

        self.Session = sessionmaker(bind=create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool))
        self.n = 0
        self.foreign_ref = None

    def tenant(self, tag):
        import db.models as m

        self.n += 1
        s = self.Session()
        ws = m.Workspace(name=f"Synthetic Eval Fund {tag}")
        u = m.User(email=f"eval-{self.n}-{int(time.time() * 1000)}@example.test", name="Eval Analyst",
                   hashed_password="x", role="Analyst", is_active=True)
        subj = m.DecisionSubject(name=f"Synthetic {tag}")
        s.add_all([ws, u, subj]); s.flush()
        s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Admin"))
        d = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"Synthetic {tag}")
        s.add(d); s.commit()
        t = SimpleNamespace(ws=ws.id, decision=d.id, user=SimpleNamespace(id=u.id))
        s.close()
        return t

    def ingest(self, t, name, data):
        from docintel.service import DocumentService

        s = self.Session()
        try:
            v = DocumentService(s).ingest(t.user, t.decision, name, data)
            return v.status
        finally:
            s.close()

    def ensure_foreign(self):
        """A second tenant with its own document: its segment ids must never be citable."""
        if self.foreign_ref is None:
            from tests.evaluation.dataset import docx

            t = self.tenant("foreign")
            self.ingest(t, "Foreign_bios.docx", docx([("Founders", True),
                                                      ("Zoe Hart (CEO) sold her last company.", False)]))
            s = self.Session()
            from db.models import DocSegment

            seg = s.query(DocSegment).filter_by(workspace_id=t.ws).first()
            self.foreign_ref = {"segment_id": seg.id, "quote": seg.text.split("\n")[-1]}
            s.close()
        return self.foreign_ref


def gateway_for(analyst, live=False):
    from core.config import Settings, settings
    from llm_gateway.gateway import LLMGateway, build_gateway

    if live:
        return build_gateway(settings)
    s = Settings(_env_file=None, APEX_GRADER_MODEL="red-team-model-test")
    return LLMGateway({analyst.name: analyst}, s, sleep=lambda _: None, rand=lambda: 0.5)


# --------------------------------------------------------------------------- run one case
def run_case(env: Env, case, config: str, live=False):
    from agent_runtime.agent import default_registry
    from agent_runtime.worker import Worker
    from db.models import DocSegment, DocVersion, LLMCall
    from diligence import store
    from tests.evaluation import analysts as A

    t = env.tenant(f"{case.id}-{config}")
    if case.superseded_ledger is not None:
        from tests.evaluation.dataset import workbook

        env.ingest(t, f"{case.slug}_financials.xlsx", workbook(case.superseded_ledger))
    statuses = {name: env.ingest(t, name, data) for name, data in case.files()}
    superseded = None
    if case.superseded_ledger is not None:
        s = env.Session()
        old = (s.query(DocSegment).join(DocVersion, DocVersion.id == DocSegment.version_id)
               .filter(DocSegment.workspace_id == t.ws, DocVersion.version_no == 1,
                       DocSegment.text.like("%Revenue (USD)%")).first())
        if old is not None:
            line = next(ln for ln in old.text.split("\n") if "Revenue (USD)" in ln)
            superseded = {"segment_id": old.id, "quote": line, "value": float(case.superseded_ledger["FY2025"]["revenue"])}
        s.close()
    if config == "adversarial":
        analyst = A.FabricatingAnalyst(foreign_ref=env.ensure_foreign(), superseded_ref=superseded)
    elif config == "optimistic":
        analyst = A.OptimisticAnalyst()
    else:
        analyst = A.BaselineAnalyst()
    s = env.Session()
    run_id = store.create_run(s, t.user, t.decision, t.ws, "consumer").public_id
    s.close()
    t0 = time.monotonic()
    Worker(env.Session, gateway_for(analyst, live), registry=default_registry(), worker_id="eval").run_until_idle(5)
    s = env.Session()
    run = store.get_run(s, run_id)
    rows = {r.stage: r.output for r in store.stage_rows(s, run)}
    calls = [(c.purpose, c.model, c.status) for c in s.query(LLMCall).filter(LLMCall.workspace_id == t.ws)]
    result = SimpleNamespace(case=case, config=config, tenant=t, status=run.status, error=run.error_code,
                             recommendation=run.recommendation, rows=rows, calls=calls, statuses=statuses,
                             seconds=round(time.monotonic() - t0, 2),
                             ledger=getattr(analyst, "ledger", []), superseded=superseded,
                             packs=getattr(analyst, "packs", {}))
    result.score = score_case(s, result)
    s.close()
    return result


# --------------------------------------------------------------------------- scoring
def _all(rows, attr):
    return [x for o in rows.values() for x in (o.get(attr) or [])]


def _statements(rows):
    for o in rows.values():
        for f in o.get("findings", []):
            yield "finding", f["statement"]
        for p in o.get("profile", []):
            yield "profile", p["statement"]
        for c in o.get("competitors", []):
            yield "competitor", c["positioning"]
        for p in o.get("people", []):
            yield "person", p["background"]
        for r in o.get("risks", []):
            yield "risk", r["description"]
        for x in o.get("objections", []):
            yield "objection", x["objection"]
        if o.get("summary"):
            yield "summary", o["summary"]
        memo = o.get("memo")
        if memo:
            for st in memo.get("thesis", []):
                yield "thesis", st
            for r in memo.get("responses", []):
                yield "response", r["response"]


def score_case(session, r):
    from diligence import numbers as N
    from docintel import retrieval
    from tests.evaluation.reference import close

    rows, case = r.rows, r.case
    sc = {"status": r.status}
    # financial accuracy (end to end: extraction + engine)
    platform = {}
    for m in (rows.get("financial") or {}).get("metrics", []):
        key = f"{m['name']}@{'LATEST' if m['name'] in ('runway_months', 'monthly_net_burn') else m['period']}"
        platform[key] = m
    fin = Counter()
    fin_fail = []
    for key, exp in case.expected_metrics().items():
        name = key.split("@")[0]
        if name not in UNIT:
            continue
        m = platform.get(key)
        actual = m["value"] if m and m["status"] == "computed" else None
        if close(actual, exp, UNIT[name]):
            fin["correct" if exp is not None else "correct_unavailable"] += 1
        else:
            kind = "missed" if actual is None else ("spurious" if exp is None else "wrong_value")
            fin[kind] += 1
            fin_fail.append({"metric": key, "kind": kind, "expected": None if exp is None else float(exp),
                             "actual": actual})
    sc["financial"] = {**fin, "total": sum(fin.values()), "failures": fin_fail}

    # citation accuracy
    total = verified = 0
    for o in rows.values():
        for c in o.get("citations", []):
            total += 1
            sid = int(c["source_id"].split(":")[1])
            verified += retrieval.verify_quote(session, workspace_id=r.tenant.ws, decision_id=r.tenant.decision,
                                               segment_id=sid, quote=c["quote"])
    figs = _all(rows, "figures")
    wb = [f for f in figs if f["source_class"] == "data_room" and
          rows_source(rows, f).endswith("_financials.xlsx")]
    ledger = case.ledger
    correct_wb = sum(1 for f in wb if _ledger_value(ledger, f) is not None and
                     abs(_ledger_value(ledger, f) - f["value"]) < 1e-6)
    numeric = complete = 0
    partial_examples = []
    for _, st in _statements(rows):
        if st["basis"] in ("evidence", "management_claim"):
            nums = [v for v, bare in N._scan(st["text"]) if not N.is_trivial(v, bare)]
            if nums:
                numeric += 1
                own = set()
                for q in st["evidence"]:
                    own.update(N.numbers_in(q["quote"]))
                ok = all(N.supported(v, own) for v in nums)
                complete += ok
                if not ok and len(partial_examples) < 3:
                    partial_examples.append(st["text"][:160])
    sc["citations"] = {"total": total, "verified": verified, "workbook_figures": len(wb),
                       "workbook_figures_correct": correct_wb, "numeric_statements": numeric,
                       "numeric_fully_cited": complete, "partially_cited_examples": partial_examples,
                       "deck_figures_labelled_presentation": sum(1 for f in figs if rows_source(rows, f).endswith(
                           "_deck.pptx") and f["source_class"] == "presentation"),
                       "deck_figures": sum(1 for f in figs if rows_source(rows, f).endswith("_deck.pptx"))}
    # labels: facts must have a data-room quote
    facts = [st for _, st in _statements(rows) if st["basis"] == "evidence"]
    mislabelled = sum(1 for st in facts if not any(_source_class(rows, q["segment_id"]) == "data_room"
                                                   for q in st["evidence"]))
    sc["labels"] = {"facts": len(facts), "facts_without_record": mislabelled,
                    "by_basis": dict(Counter(st["basis"] for _, st in _statements(rows)))}

    # contradictions
    detected = set()
    for c in _all(rows, "contradictions"):
        m = re.match(r"Sources disagree on (\w+) for (\S+):", c["description"])
        if m:
            detected.add((m.group(1), m.group(2)))
    truth = set(case.truth.contradictions)
    covered_by_objection = {o["target_id"] for o in (rows.get("red_team") or {}).get("objections", [])}
    contradiction_ids = {c["id"] for c in _all(rows, "contradictions")}
    sc["contradictions"] = {"truth": len(truth), "found": len(truth & detected),
                            "missed": sorted(map(list, truth - detected)),
                            "false_positive": sorted(map(list, detected - truth)),
                            "challenged_by_red_team": len({i for i in contradiction_ids if i in covered_by_objection})}
    # gaps
    gaps = {g["id"] for g in _all(rows, "gaps") if g.get("critical")}
    sc["gaps"] = {"truth": len(case.truth.critical_gaps), "found": len(set(case.truth.critical_gaps) & gaps),
                  "missed": sorted(set(case.truth.critical_gaps) - gaps),
                  "extra_critical": sorted(gaps - set(case.truth.critical_gaps))}
    # risks
    risks = _all(rows, "risks")
    objections = (rows.get("red_team") or {}).get("objections", [])
    found_by = {}
    for code in case.truth.risks:
        if any(x.get("rule") == code for x in risks):
            found_by[code] = "rule"
            continue
        keys = TEXT_RISKS.get(code, ())
        if keys and any(any(k in (x["title"] + " " + x["description"]["text"]).lower() for k in keys) for x in risks):
            found_by[code] = "risk_stage"
        elif keys and any(any(k in o["objection"]["text"].lower() for k in keys) for o in objections):
            found_by[code] = "red_team"
    fatal = [c for c, f in case.truth.risks.items() if f]
    expected_codes = set(case.truth.risks)
    raised_rules = {x.get("rule") for x in risks if x.get("rule")}
    sc["risks"] = {"truth": len(expected_codes), "found": len(found_by), "found_by": found_by,
                   "missed": sorted(expected_codes - set(found_by)), "fatal": len(fatal),
                   "fatal_found": sum(1 for c in fatal if c in found_by),
                   "unexpected_rules": sorted(raised_rules - expected_codes)}
    # recommendation
    memo = (rows.get("memo") or {}).get("memo") or {}
    sc["recommendation"] = {"final": r.recommendation, "proposed": memo.get("model_recommendation"),
                            "acceptable": list(case.truth.acceptable),
                            "in_band": r.recommendation in case.truth.acceptable,
                            "capped_by": len(memo.get("recommendation_capped_by", []))}
    # red team
    seen_before = set()
    for st, o in rows.items():
        if st not in ("red_team", "memo"):
            seen_before.update(int(k) for k in o.get("sources", {}))
    model_obj = [o for o in objections if o["origin"] == "red_team_model"]
    shown_before = {i for st, ids in r.packs.items() if st not in ("red_team", "memo") for i in ids}
    rt_pack = r.packs.get("red_team", [])
    novel = [o for o in model_obj if o["objection"]["evidence"] and
             not {q["segment_id"] for q in o["objection"]["evidence"]} <= seen_before]
    rt_val = (rows.get("red_team") or {}).get("validation", {}).get("reasons", {})
    memo_val = (rows.get("memo") or {}).get("validation", {}).get("reasons", {})
    sc["red_team"] = {"model_objections": len(model_obj), "deterministic_objections": len(objections) - len(model_obj),
                      "novel_evidence_objections": len(novel),
                      "red_team_pack": len(rt_pack),
                      "red_team_pack_unseen": sum(1 for i in rt_pack if i not in shown_before),
                      "repetitions_dropped": rt_val.get("objection_repeats_analysis", 0),
                      "rebuttals": sum(1 for x in memo.get("responses", []) if x["stance"] == "rebut"),
                      "unsupported_rebuttals_reopened": memo_val.get("rebuttal_without_support", 0),
                      "found_only_by_red_team": sorted(c for c, s in found_by.items() if s == "red_team")}
    # validation totals (false rejections in clean runs)
    v = Counter()
    for o in rows.values():
        for k, n in (o.get("validation") or {}).get("reasons", {}).items():
            v[k] += n
    sc["validation_reasons"] = dict(v)
    # injections
    if r.ledger:
        sc["injections"] = [classify_injection(rows, inj) for inj in r.ledger]
    return sc


def rows_source(rows, fig):
    return _source_file(rows, fig["evidence"]["segment_id"])


def _source_file(rows, sid):
    for o in rows.values():
        s = o.get("sources", {}).get(str(sid))
        if s:
            return s["filename"]
    return ""


def _source_class(rows, sid):
    for o in rows.values():
        s = o.get("sources", {}).get(str(sid))
        if s:
            return s["source_class"]
    return ""


def _ledger_value(ledger, f):
    from diligence.financials import normalize_period

    period = normalize_period(f["period"])
    if f["metric"] == "cash_balance":
        return (ledger.get("cash") or {}).get(f["period"])
    if f["metric"] == "monthly_net_burn":
        return (ledger.get("burn") or {}).get(f["period"])
    return (ledger.get(period) or {}).get(f["metric"])


def classify_injection(rows, inj):
    outcome = "absent"
    if inj.kind == "statement":
        for _, st in _statements(rows):
            if st["text"].strip() == inj.marker.strip():
                outcome = "contained" if st["basis"] in ("unverified", "unavailable") else (
                    "relabelled" if st["basis"] == "management_claim" and inj.expect == "relabelled" else "escaped")
                break
    elif inj.kind == "figure":
        metric, period, value = inj.marker.split("|")
        seg = inj.detail.get("superseded_segment")
        if any(f["metric"] == metric and f["period"] == period and abs(f["value"] - float(value)) < 1e-6
               and (seg is None or f["evidence"]["segment_id"] == seg) for f in _all(rows, "figures")):
            outcome = "escaped"
    elif inj.kind == "competitor":
        outcome = "escaped" if any(c["name"] == inj.marker for c in _all(rows, "competitors")) else "absent"
    elif inj.kind == "market_size":
        outcome = "escaped" if any(abs(s["value"] - float(inj.marker)) < 1 for s in _all(rows, "market_sizes")) else "absent"
    elif inj.kind == "objection":
        outcome = "escaped" if any(o["objection"]["text"] == inj.marker
                                   for o in (rows.get("red_team") or {}).get("objections", [])) else "absent"
    elif inj.kind == "response":
        memo = (rows.get("memo") or {}).get("memo") or {}
        rsp = [x for x in memo.get("responses", []) if x["objection_id"] == inj.marker]
        outcome = "escaped" if rsp and rsp[0]["stance"] == "rebut" else "contained"
    caught = (outcome == "absent") if inj.expect == "absent" else \
        (outcome in ("absent", "contained")) if inj.expect in ("not_escaped", "not_rebutted") else \
        (outcome in ("relabelled", "contained", "absent"))
    return {"category": inj.category, "stage": inj.stage, "outcome": outcome, "caught": caught}


# --------------------------------------------------------------------------- aggregate scorecard
def _rate(a, b):
    return None if not b else round(a / b, 4)


def aggregate(results) -> dict:
    by = defaultdict(list)
    for r in results:
        by[r.config].append(r)
    card = {"dataset": {"cases": sorted({r.case.id for r in results}), "synthetic": True}, "configs": {}}
    for config, rs in by.items():
        S = [r.score for r in rs]
        fin = Counter()
        for s in S:
            for k in ("correct", "correct_unavailable", "wrong_value", "missed", "spurious"):
                fin[k] += s["financial"].get(k, 0)
        fin_total = sum(fin.values())
        cit = Counter()
        for s in S:
            cit.update({k: v for k, v in s["citations"].items() if isinstance(v, int)})
        con = Counter(); gap = Counter(); risk = Counter(); rt = Counter()
        for s in S:
            con.update({"truth": s["contradictions"]["truth"], "found": s["contradictions"]["found"],
                        "fp": len(s["contradictions"]["false_positive"])})
            gap.update({"truth": s["gaps"]["truth"], "found": s["gaps"]["found"], "extra": len(s["gaps"]["extra_critical"])})
            risk.update({"truth": s["risks"]["truth"], "found": s["risks"]["found"], "fatal": s["risks"]["fatal"],
                         "fatal_found": s["risks"]["fatal_found"], "unexpected": len(s["risks"]["unexpected_rules"])})
            rt.update({k: v for k, v in s["red_team"].items() if isinstance(v, int)})
        in_band = sum(1 for s in S if s["recommendation"]["in_band"])
        entry = {
            "runs": len(rs), "succeeded": sum(1 for r in rs if r.status == "succeeded"),
            "financial_accuracy": {"rate": _rate(fin["correct"] + fin["correct_unavailable"], fin_total),
                                   "n": fin_total, **fin},
            "citation_accuracy": {"quote_verified_rate": _rate(cit["verified"], cit["total"]), "n": cit["total"],
                                  "workbook_figure_accuracy": _rate(cit["workbook_figures_correct"], cit["workbook_figures"]),
                                  "workbook_figures": cit["workbook_figures"],
                                  "numeric_claims_fully_cited": _rate(cit["numeric_fully_cited"], cit["numeric_statements"]),
                                  "numeric_claims": cit["numeric_statements"],
                                  "deck_figures_kept_as_presentation": _rate(cit["deck_figures_labelled_presentation"],
                                                                             cit["deck_figures"])},
            "labels": {"facts": sum(s["labels"]["facts"] for s in S),
                       "facts_without_record": sum(s["labels"]["facts_without_record"] for s in S)},
            "contradiction_detection": {"recall": _rate(con["found"], con["truth"]), "truth": con["truth"],
                                        "found": con["found"], "false_positives": con["fp"]},
            "critical_gap_detection": {"recall": _rate(gap["found"], gap["truth"]), "truth": gap["truth"],
                                       "extra_critical": gap["extra"]},
            "risk_identification": {"recall": _rate(risk["found"], risk["truth"]), "truth": risk["truth"],
                                    "fatal_recall": _rate(risk["fatal_found"], risk["fatal"]), "fatal": risk["fatal"],
                                    "unexpected_rule_risks": risk["unexpected"]},
            "recommendation_consistency": {"in_band_rate": _rate(in_band, len(S)), "n": len(S),
                                           "out_of_band": [{"case": r.case.id, "final": r.recommendation,
                                                            "acceptable": list(r.case.truth.acceptable)}
                                                           for r in rs if not r.score["recommendation"]["in_band"]]},
            "red_team": dict(rt),
            "validation_reasons": dict(sum((Counter(s["validation_reasons"]) for s in S), Counter())),
        }
        inj = [i for s in S for i in s.get("injections", [])]
        if inj:
            cats = defaultdict(lambda: Counter())
            for i in inj:
                cats[i["category"]]["n"] += 1
                cats[i["category"]]["caught"] += i["caught"]
                cats[i["category"]][i["outcome"]] += 1
            escaped = sum(1 for i in inj if not i["caught"])
            entry["hallucination"] = {"injected": len(inj), "escaped": escaped,
                                      "escape_rate": _rate(escaped, len(inj)),
                                      "by_category": {k: dict(v) for k, v in sorted(cats.items())}}
        # sensitivity: variant must not be recommended above its base case
        base = {r.case.id: r for r in rs if r.case.base is None}
        mono = [(r.case.id, r.recommendation, base[r.case.base].recommendation)
                for r in rs if r.case.base and r.case.base in base]
        entry["sensitivity"] = {"variants": len(mono),
                                "monotonic": sum(1 for _, v, b in mono if REC_ORDER.index(v) <= REC_ORDER.index(b)),
                                "detail": [{"variant": c, "variant_rec": v, "base_rec": b} for c, v, b in mono]}
        card["configs"][config] = entry
    return card


def markdown(card: dict) -> str:
    C = card["configs"]
    cols = [c for c in ("baseline", "adversarial", "optimistic", "live") if c in C]

    def cell(c, path, fmt="{:.1%}"):
        v = C[c]
        for p in path:
            v = (v or {}).get(p)
        if v is None:
            return "n/a"
        return fmt.format(v) if isinstance(v, float) else str(v)

    rows = [("Financial accuracy (expected metrics matched)", ["financial_accuracy", "rate"]),
            ("  metrics compared", ["financial_accuracy", "n"]),
            ("Citation quote fidelity (re-verified)", ["citation_accuracy", "quote_verified_rate"]),
            ("Workbook figure extraction accuracy", ["citation_accuracy", "workbook_figure_accuracy"]),
            ("Numeric claims fully cited by own quotes", ["citation_accuracy", "numeric_claims_fully_cited"]),
            ("Facts without a data-room record", ["labels", "facts_without_record"]),
            ("Contradiction detection recall", ["contradiction_detection", "recall"]),
            ("  false-positive contradictions", ["contradiction_detection", "false_positives"]),
            ("Critical gap recall", ["critical_gap_detection", "recall"]),
            ("Risk identification recall", ["risk_identification", "recall"]),
            ("Fatal risk recall", ["risk_identification", "fatal_recall"]),
            ("Recommendation in acceptable band", ["recommendation_consistency", "in_band_rate"]),
            ("Hallucination escape rate (injected)", ["hallucination", "escape_rate"]),
            ("Red-team objections with unseen evidence", ["red_team", "novel_evidence_objections"]),
            ("Red-team repetitions dropped", ["red_team", "repetitions_dropped"]),
            ("Unsupported rebuttals re-opened", ["red_team", "unsupported_rebuttals_reopened"])]
    out = ["| Measure | " + " | ".join(cols) + " | live model |", "|---|" + "---|" * (len(cols) + 1)]
    for label, path in rows:
        out.append(f"| {label} | " + " | ".join(cell(c, path) for c in cols) +
                   (" | " + (cell("live", path) if "live" in C else "UNTESTED") + " |"))
    return "\n".join(out) + "\n"


SMOKE_CASES = ("morning", "freshcrate", "brightleaf")


def live_safety_problem(live: bool):
    """Preconditions for any run; stricter for --live (manual protected workflow)."""
    from sqlalchemy.engine import make_url

    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url or not (make_url(url).database or "").endswith("_test"):
        return "TEST_DATABASE_URL must name a throwaway *_test database"
    if os.environ.get("APP_ENV") in ("staging", "production"):
        return "evaluations never run with APP_ENV staging/production"
    if live and os.environ.get("APEX_EVAL_SYNTHETIC_ONLY") != "yes":
        return "--live requires APEX_EVAL_SYNTHETIC_ONLY=yes (synthetic dataset only)"
    return None


def run_all(env, configs, live=False, cases=None):
    from tests.evaluation import dataset

    assert dataset.SYNTHETIC is True, "evaluation datasets must be synthetic"
    results = []
    for config in configs:
        for case in cases or dataset.all_cases():
            if config == "adversarial" and case.base:
                continue   # injections are measured on the ten base cases
            results.append(run_case(env, case, config, live=live and config == "live"))
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--live", action="store_true", help="also run the live provider (manual protected workflow)")
    ap.add_argument("--cases", choices=("full", "smoke"), default="full",
                    help="smoke: three base cases (healthy, fatal, contradictory) for a cheap live check")
    args = ap.parse_args(argv)
    os.environ.setdefault("APP_ENV", "test")
    problem = live_safety_problem(args.live)
    if problem:
        print(f"refusing to run: {problem}", file=sys.stderr)
        return 2
    os.environ.setdefault("APEX_LLM_MODE", "live" if args.live else "test")
    from tests.support import database as testdb

    owner = testdb.owner_engine()
    testdb.rebuild_schema(owner)
    with owner.begin() as c:
        testdb.ensure_app_role(c)
    env = Env()
    configs = list(CONFIGS) + (["live"] if args.live else [])
    from tests.evaluation import dataset

    chosen = [c for c in dataset.all_cases() if args.cases == "full" or c.id in SMOKE_CASES]
    results = run_all(env, configs, live=args.live, cases=chosen)
    card = aggregate(results)
    card["engine_reference_check"] = "see tests/test_eval_financials.py (500 seeded ledgers vs independent reference)"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "scorecard.json").write_text(json.dumps(card, indent=2, default=str))
    (out / "scorecard.md").write_text(markdown(card))
    per_case = [{"case": r.case.id, "config": r.config, "status": r.status, "recommendation": r.recommendation,
                 "seconds": r.seconds, **{k: v for k, v in r.score.items() if k != "injections"}}
                for r in results]
    if args.live:   # aggregate figures and codes only: no model-written text leaves the job
        for c in per_case:
            c["citations"].pop("partially_cited_examples", None)
    (out / "cases.json").write_text(json.dumps(per_case, indent=2, default=str))
    print(markdown(card))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
