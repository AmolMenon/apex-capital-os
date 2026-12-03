"""End-to-end demonstration of the Phase 4 diligence workflow on synthetic data.

    TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/apex_demo_test \\
        python -m tests.support.diligence_demo --out /path/to/output_dir

Rebuilds the schema of the (throwaway, synthetic) TEST_DATABASE_URL database,
creates a synthetic fund workspace and deal, ingests the synthetic Brightleaf
data room through document intelligence, runs the ten-stage workflow on the
durable job queue as the restricted apex_app role (real LLM gateway; the model
is the rule-based test stand-in, so no data leaves the machine), and writes the
IC memo plus a JSON summary of findings, citations, red-team objections and
validation. Test-support only: never imported by application code.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APEX_LLM_MODE", "test")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool

    import db.models as m
    from agent_runtime.agent import default_registry
    from agent_runtime.worker import Worker
    from diligence import store
    from docintel.service import DocumentService
    from tests.support import database as testdb
    from tests.support import synthetic_dataroom as DR
    from tests.support.diligence_fakes import analyst_gateway as gateway

    owner = testdb.owner_engine()
    testdb.rebuild_schema(owner)
    with owner.begin() as c:
        testdb.ensure_app_role(c)
    Session = sessionmaker(bind=create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool))

    s = Session()
    ws = m.Workspace(name="Synthetic Growth Fund I")
    u = m.User(email="analyst@example.test", name="Demo Analyst", hashed_password="x", role="Analyst", is_active=True)
    subj = m.DecisionSubject(name=DR.COMPANY)
    s.add_all([ws, u, subj]); s.flush()
    s.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=u.id, role="Admin"))
    d = m.Decision(workspace_id=ws.id, subject_id=subj.id, title=f"{DR.COMPANY} Series A")
    s.add(d); s.commit()
    user = type("U", (), {"id": u.id})()
    ws_id, decision_id = ws.id, d.id
    s.close()

    for name, data in DR.files():
        s = Session()
        v = DocumentService(s).ingest(user, decision_id, name, data)
        print(f"ingested {name}: {v.status}, {v.segment_count} segments", file=sys.stderr)
        s.close()

    s = Session()
    run_id = store.create_run(s, user, decision_id, ws_id, "consumer").public_id
    s.close()
    gw, provider = gateway()
    Worker(Session, gw, registry=default_registry(), worker_id="demo").run_until_idle(5)

    s = Session()
    run = store.get_run(s, run_id)
    rows = {r.stage: r.output for r in store.stage_rows(s, run)}
    calls = [(c.purpose, c.model, c.input_tokens, c.output_tokens) for c in s.query(m.LLMCall).order_by(m.LLMCall.id)]
    summary = {
        "run": {"id": run.public_id, "status": run.status, "recommendation": run.recommendation,
                "company": run.company_name},
        "llm_calls": calls,
        "stages": {k: {"model": v["model"], "findings": len(v["findings"]), "sources": len(v["sources"]),
                       "validation": v["validation"]} for k, v in rows.items()},
        "findings": [{"id": f["id"], "basis": f["statement"]["basis"], "text": f["statement"]["text"],
                      "citations": [{**q, **{k: v["sources"][str(q["segment_id"])][k]
                                             for k in ("filename", "anchor_label", "source_class")}}
                                    for q in f["statement"]["evidence"]]}
                     for v in rows.values() for f in v["findings"]],
        "metrics": rows["financial"]["metrics"],
        "contradictions": [c for v in rows.values() for c in v["contradictions"]],
        "risks": rows["risks"]["risks"],
        "objections": rows["red_team"]["objections"],
        "memo": rows["memo"]["memo"],
    }
    s.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "brightleaf_ic_memo.md").write_text(rows["memo"]["memo_markdown"])
    (out / "brightleaf_run_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(f"run {run_id}: {run.status}; memo written to {out / 'brightleaf_ic_memo.md'}", file=sys.stderr)
    return 0 if run.status == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
