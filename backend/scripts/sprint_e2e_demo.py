"""End-to-end demonstration of the company -> IC report workflow over the HTTP API (as the UI does).

SYNTHETIC ONLY: the fictional Brightleaf Oat Co. data room and the MOCK Apify transport (every consumer
record is labelled synthetic). Requires a running API (uvicorn) and the local mock worker
(scripts/local_mock_worker.py) against a local development database.

    python -m scripts.sprint_e2e_demo --api http://127.0.0.1:8000 --out ../docs/sprint_demo

Steps: register -> create deal -> upload documents -> wait for extraction -> ingest financial workbook ->
discover consumer reviews (mock mode) -> run ten-stage diligence -> generate IC report (evidence-only) ->
regenerate one section -> export PDF / DOCX / Markdown -> write a JSON log of every step.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
import uuid

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

PROVENANCE = {"pitch_deck": "presentation", "financials": "record", "founder_bios": "company_narrative",
              "customer_research": "company_narrative"}


def main() -> int:
    from tests.support import synthetic_dataroom as DR

    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="../docs/sprint_demo")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    log: list[dict] = []
    s = requests.Session()

    def step(name, **detail):
        log.append({"step": name, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **detail})
        print(f"[{len(log):02d}] {name}: {json.dumps(detail, default=str)[:300]}")

    def call(method, path, **kw):
        r = s.request(method, a.api + path, timeout=120, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        return r

    email = f"demo-{uuid.uuid4().hex[:8]}@example.test"
    call("POST", "/api/v1/auth/register", json={"email": email, "password": "Demo-pass-12345", "name": "Demo Analyst"})
    tok = call("POST", "/api/v1/auth/login", data={"username": email, "password": "Demo-pass-12345"}).json()
    s.headers["Authorization"] = f"Bearer {tok['access_token']}"
    step("1 company/deal created", deal=(did := call("POST", "/api/v1/decisions/", json={
        "title": "Brightleaf Oat Co. — Series A (SYNTHETIC)"}).json()["id"]))

    docs = {}
    for name, data in DR.files():
        prov = next((v for k, v in PROVENANCE.items() if k in name), "company_narrative")
        r = call("POST", f"/api/v2/decisions/{did}/documents", files={"file": (name, data)}, data={"provenance": prov}).json()
        docs[name] = r["document_id"]
    step("2 documents uploaded", files=list(docs))
    for _ in range(120):
        items = call("GET", f"/api/v2/decisions/{did}/documents").json()["items"]
        if all(x["latest"] and x["latest"]["status"] in ("ready", "failed", "rejected") for x in items):
            break
        time.sleep(1)
    step("3 documents extracted", statuses={x["filename"]: x["latest"]["status"] for x in items})

    fin = call("POST", f"/api/v2/decisions/{did}/finance/ingest",
               json={"document_id": docs["Brightleaf_financials_FY2024_FY2025.xlsx"]}).json()
    step("4 financial workbook ingested", summary={k: fin["summary"][k] for k in ("tables", "facts", "facts_by_status",
                                                                                  "unresolved_labels")})

    st = call("GET", "/api/v2/consumer-discovery/status").json()
    live = call("POST", f"/api/v2/decisions/{did}/consumer-discovery/runs",
                json={"brand": "Brightleaf Oat Co", "mode": "live"}).json()
    step("5a live discovery attempted", token_configured=st["apify_token_configured"], status=live["status"],
         error=live["error"])
    run = call("POST", f"/api/v2/decisions/{did}/consumer-discovery/runs", json={
        "brand": "Brightleaf Oat Co", "website": "https://www.brightleafoats.example", "products": ["Oat Milk", "Oat Bites"],
        "category": "food", "competitors": ["Competitor Alpha Oats"], "geography": "IN", "mode": "mock"}).json()
    for _ in range(120):
        run = call("GET", f"/api/v2/consumer-discovery/runs/{run['id']}").json()
        if run["status"] not in ("queued", "discovering", "collecting", "analysing"):
            break
        time.sleep(1)
    step("5b consumer discovery (MOCK, synthetic)", status=run["status"], summary=run["summary"],
         jobs=[(j["source"], j["status"], j["retrieved"], j["accepted"]) for j in run["jobs"]])
    rv = call("GET", f"/api/v2/decisions/{did}/consumer-discovery/reviews?limit=5").json()
    step("6 reviews collected and analysed", total=rv["total"], sample=[(x["platform"], x["sentiment"],
                                                                          x["collection_method"]) for x in rv["items"]])
    for fmt in ("pdf", "docx", "markdown"):
        r = call("GET", f"/api/v2/decisions/{did}/consumer-discovery/report?format={fmt}")
        (out / f"consumer_intelligence_report.{ 'md' if fmt == 'markdown' else fmt}").write_bytes(r.content)
    step("7 consumer intelligence report exported", files=["consumer_intelligence_report.pdf/.docx/.md"])

    dr = call("POST", f"/api/v2/decisions/{did}/diligence-runs", json={"playbook": "consumer"}).json()
    for _ in range(300):
        dr = call("GET", f"/api/v2/diligence-runs/{dr['id']}").json()
        if dr["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(1)
    step("8 ten-stage diligence run (rule-based stand-in)", status=dr["status"], recommendation=dr["recommendation"])

    rep = call("POST", f"/api/v2/decisions/{did}/ic-reports", json={"generator": "evidence_only"}).json()
    for _ in range(120):
        rep = call("GET", f"/api/v2/ic-reports/{rep['id']}").json()
        if rep["status"] != "generating":
            break
        time.sleep(1)
    step("9 IC report generated (evidence-only)", status=rep["status"], recommendation=rep["recommendation"]["label"],
         counts=rep["pack_counts"], sections=[(x["key"], x["status"], (x["validation"] or {}).get("citations"))
                                             for x in rep["sections"]])
    item = call("GET", f"/api/v2/ic-reports/{rep['id']}/evidence/E1").json()
    step("10 evidence inspected for citation E1", classification=item["classification"],
         source=(item["sources"] or [{}])[0])
    call("POST", f"/api/v2/ic-reports/{rep['id']}/sections/risks/regenerate")
    hist = call("GET", f"/api/v2/ic-reports/{rep['id']}/sections/risks/versions").json()["items"]
    step("11 one section regenerated (previous version kept)", versions=[x["version"] for x in hist])
    llm = call("POST", f"/api/v2/decisions/{did}/ic-reports", json={"generator": "llm"}).json()
    for _ in range(60):
        llm = call("GET", f"/api/v2/ic-reports/{llm['id']}").json()
        if llm["status"] != "generating":
            break
        time.sleep(1)
    step("12 LLM report attempted without a configured model", status=llm["status"],
         first_error=next((x["error"] for x in llm["sections"] if x["error"]), None))
    for fmt in ("pdf", "docx", "markdown"):
        r = call("GET", f"/api/v2/ic-reports/{rep['id']}/export?format={fmt}")
        (out / f"ic_report_v{rep['version']}.{'md' if fmt == 'markdown' else fmt}").write_bytes(r.content)
    step("13 IC report exported", files=[f"ic_report_v{rep['version']}.pdf/.docx/.md"])
    (out / "demo_log.json").write_text(json.dumps({"deal_id": did, "steps": log}, indent=1, default=str))
    print(f"Deal id {did}. Artefacts in {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
