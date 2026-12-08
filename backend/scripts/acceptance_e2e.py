"""Stage 6 acceptance test: one synthetic consumer-company diligence case, end to end, over the HTTP API the UI uses.

SYNTHETIC ONLY: the fictional Brightleaf Oat Co. data room (tests/support/synthetic_dataroom.py) and the MOCK Apify
transport. No live model, no live collection, no paid call. Needs a running local instance (API + local mock worker),
started with `scripts/apex_local.sh start`.

    python -m scripts.acceptance_e2e --api http://127.0.0.1:8000 --out ../docs/acceptance [--raw DIR]

The ten mandated steps run in order. Every step records its checks (expected / observed / pass) and the run carries
on after a failure, so one report lists every failure. Ground truth comes from the data room's documented
properties: deck revenue 4.2M vs workbook 3,600,000; repeat 45% claimed vs 17,980 / 58,000 = 31%; SAM 6.5B claimed
vs a third-party 5.1B; no cash balance anywhere (runway must stay unavailable, never invented).

Writes acceptance_results.json and acceptance_results.md, the IC report (PDF, DOCX, Markdown) and the consumer
report into --out; the login for the UI review (step 10) is written to --session (not into the repository).
"""
from __future__ import annotations

import argparse
import io
import json
import pathlib
import sys
import time
import traceback
import uuid
from decimal import Decimal

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

BRAND = "Brightleaf Oat Co"
PROVENANCE = {"pitch_deck": "presentation", "financials": "record", "founder_bios": "company_narrative",
              "customer_research": "company_narrative"}
TERMINAL = ("succeeded", "failed", "cancelled", "partial", "blocked_config", "blocked_policy")


class Acceptance:
    def __init__(self, api: str, raw: pathlib.Path | None):
        self.api, self.raw = api.rstrip("/"), raw
        self.s = requests.Session()
        self.steps: list[dict] = []
        self.cur: dict | None = None
        self.ctx: dict = {}

    # ------------------------------------------------------------------ plumbing
    def call(self, method, path, expect=(200, 201, 202), **kw):
        r = self.s.request(method, self.api + path, timeout=180, **kw)
        if r.status_code not in expect:
            raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:400]}")
        return r

    def j(self, method, path, name=None, **kw):
        body = self.call(method, path, **kw).json()
        if self.raw and name:
            (self.raw / f"{name}.json").write_text(json.dumps(body, indent=1, default=str))
        return body

    def wait(self, path, done, timeout=300, name=None):
        t0 = time.time()
        while True:
            body = self.j("GET", path)
            if done(body) or time.time() - t0 > timeout:
                if self.raw and name:
                    (self.raw / f"{name}.json").write_text(json.dumps(body, indent=1, default=str))
                return body
            time.sleep(1)

    def check(self, name, ok, observed, expected=""):
        self.cur["checks"].append({"check": name, "expected": expected, "observed": str(observed)[:600],
                                   "passed": bool(ok)})
        return bool(ok)

    def step(self, num, title):
        def deco(fn):
            self.cur = {"step": num, "title": title, "checks": [], "error": None, "notes": []}
            t0 = time.time()
            try:
                fn()
            except Exception as e:                  # recorded; the run continues with the next step
                self.cur["error"] = f"{type(e).__name__}: {e}"[:800]
                self.cur["trace"] = traceback.format_exc()[-1500:]
            self.cur["seconds"] = round(time.time() - t0, 1)
            self.cur["passed"] = not self.cur["error"] and all(c["passed"] for c in self.cur["checks"])
            self.steps.append(self.cur)
            print(f"[{num:>2}] {'PASS' if self.cur['passed'] else 'FAIL'} {title} "
                  f"({sum(c['passed'] for c in self.cur['checks'])}/{len(self.cur['checks'])} checks)"
                  + (f" ERROR {self.cur['error']}" if self.cur["error"] else ""))
            for c in self.cur["checks"]:
                if not c["passed"]:
                    print(f"       x {c['check']}: expected {c['expected']}; observed {c['observed'][:300]}")
            return fn
        return deco

    def note(self, text):
        self.cur["notes"].append(text)


def run(a: Acceptance, out: pathlib.Path, session_file: pathlib.Path) -> None:
    from tests.support import synthetic_dataroom as DR

    email, password = f"acceptance-{uuid.uuid4().hex[:8]}@example.test", "Acceptance-pass-12345"

    # ================================================================ 1. create a deal
    @a.step(1, "Create a deal")
    def _():
        a.call("POST", "/api/v1/auth/register", json={"email": email, "password": password, "name": "Acceptance Analyst"})
        tok = a.call("POST", "/api/v1/auth/login", data={"username": email, "password": password}).json()
        a.s.headers["Authorization"] = f"Bearer {tok['access_token']}"
        d = a.j("POST", "/api/v1/decisions/", "01_deal", json={"title": "Brightleaf Oat Co. (SYNTHETIC acceptance case)"})
        a.ctx["deal"] = d["id"]
        session_file.write_text(json.dumps({"email": email, "password": password, "deal_id": d["id"]}))
        got = a.j("GET", f"/api/v1/decisions/{d['id']}")
        a.check("deal readable by its creator", got["id"] == d["id"], got.get("title"))

    did = a.ctx.get("deal")
    if not did:
        return

    # ================================================================ 2. upload documents
    @a.step(2, "Upload the data room (deck, financial workbook, founder bios, customer research)")
    def _():
        docs = {}
        for name, data in DR.files():
            prov = next((v for k, v in PROVENANCE.items() if k in name), "company_narrative")
            r = a.j("POST", f"/api/v2/decisions/{did}/documents", files={"file": (name, data)}, data={"provenance": prov})
            docs[name] = r["document_id"]
        a.ctx["docs"] = docs
        items = a.wait(f"/api/v2/decisions/{did}/documents",
                       lambda b: all(x["latest"] and x["latest"]["status"] in ("ready", "failed", "rejected")
                                     for x in b["items"]), timeout=180, name="02_documents")["items"]
        st = {x["filename"]: x["latest"]["status"] for x in items}
        a.check("4 documents uploaded", len(items) == 4, list(st), "4")
        a.check("every document processed (ready)", all(v == "ready" for v in st.values()), st, "all ready")

    # ================================================================ 3. financials
    @a.step(3, "Extract and reconstruct financial information")
    def _():
        wb = next(v for k, v in a.ctx["docs"].items() if "financials" in k)
        fin = a.j("POST", f"/api/v2/decisions/{did}/finance/ingest", "03_finance_ingest", json={"document_id": wb})
        a.check("workbook tables found", fin["summary"]["tables"] >= 2, fin["summary"]["tables"], ">= 2 (P&L, Customers)")
        items = a.j("GET", f"/api/v2/decisions/{did}/finance/facts?limit=500", "03_facts")["items"]

        def fact(line, label):
            return next((f for f in items if f.get("line_item") == line and f["period"]["label"] == label), None)
        val = lambda f: Decimal(str(f["value"])) if f and f.get("value") is not None else None  # noqa: E731
        for line, label, exp in (("net_revenue", "FY2024", 1500000), ("net_revenue", "FY2025", 3600000),
                                 ("cogs", "FY2025", 1980000), ("gross_profit", "FY2025", 1620000),
                                 ("active_customers", "FY2025", 58000), ("repeat_customers", "FY2025", 17980)):
            f = fact(line, label)
            a.check(f"{line} {label} extracted with its cell reference", val(f) == Decimal(exp) and f["source"].get("cell"),
                    f and (f["value"], f["source"].get("cell")), f"{exp:,}")
        rev = [f for f in items if f.get("line_item") == "net_revenue"]
        # The workbook does not say whether revenue includes GST: revenue is held back, never assumed net.
        a.check("revenue with unstated GST treatment held back (incomplete, tax_treatment missing)",
                rev and all(f["status"] == "incomplete" and "tax_treatment" in f["missing"] for f in rev),
                [(f["period"]["label"], f["status"], f["missing"]) for f in rev], "incomplete, tax_treatment")
        # The analyst confirms with management that the accounts are net of GST, and attests it (versioned, reasoned).
        pol = a.j("POST", f"/api/v2/decisions/{did}/finance/policy", "03_tax_attestation",
                  json={"tax_attestation": {"document_id": wb, "treatment": "excl_gst"},
                        "reason": "Synthetic case: management confirms the P&L is stated net of GST"})
        a.check("tax attestation recorded as a new policy version", pol["body"].get("tax_attestations") == {wb: "excl_gst"},
                pol["body"].get("tax_attestations"), "{workbook: excl_gst}")
        a.j("POST", f"/api/v2/decisions/{did}/finance/ingest", "03_finance_reingest", json={"document_id": wb})
        items = a.j("GET", f"/api/v2/decisions/{did}/finance/facts?limit=500", "03_facts_attested")["items"]
        rev = [f for f in items if f.get("line_item") == "net_revenue"]
        a.check("after attestation, revenue facts normalised and flagged TAX_ATTESTED",
                rev and all(f["status"] == "normalised" and "TAX_ATTESTED" in f["flags"] for f in rev),
                [(f["period"]["label"], f["status"], f["flags"]) for f in rev], "normalised, TAX_ATTESTED")
        an = a.j("POST", f"/api/v2/decisions/{did}/financial-analysis/run", "03_analysis")
        calcs = [c for sec in an["sections"].values() for c in sec]
        get = lambda m, p=None: next((c for c in calcs if c["metric"] == m and (p is None or c["period"] == p)), None)  # noqa: E731
        num = lambda c: Decimal(str(c["value"])) if c and c.get("value") is not None else None  # noqa: E731
        g, rr, run = get("net_revenue_growth"), get("repeat_customer_rate", "FY2025"), get("runway_months")
        a.check("repeat-customer rate FY2025 recomputed from the workbook (deck claims 45%)", num(rr) == Decimal("0.31"),
                num(rr), "0.31")
        gv = g and isinstance(g.get("value"), dict) and g["value"].get("FY2025")   # growth is reported per period
        gv = Decimal(str(gv)) if gv is not None and gv is not False else None
        a.check("revenue growth FY2024 -> FY2025 computed", gv is not None and abs(gv - Decimal("1.4")) < Decimal("0.001"),
                f"{gv}; {g and g['validation']}", "1.40")
        cm1 = get("cm1", "FY2025")
        a.check("CM1 FY2025 (net revenue - COGS) computed", num(cm1) == Decimal(1620000), f"{num(cm1)}; {cm1 and cm1['validation']}",
                "1,620,000")
        a.check("runway not invented (no cash data in the data room)", run and run["value"] is None
                and run["validation"]["status"] == "unavailable", run and run["validation"], "unavailable")

    # ================================================================ 4. evidence register
    @a.step(4, "Build the evidence register (ten-stage diligence run over the data room)")
    def _():
        before = a.j("GET", f"/api/v2/decisions/{did}/statements?limit=2000")["total"]
        a.note(f"statements before the diligence run: {before} (the register is built by the diligence run, not at upload)")
        dr = a.j("POST", f"/api/v2/decisions/{did}/diligence-runs", json={"playbook": "consumer"})
        dr = a.wait(f"/api/v2/diligence-runs/{dr['id']}", lambda b: b["status"] in ("succeeded", "failed", "cancelled"),
                    600, "04_diligence_run_1")
        a.check("diligence run 1 succeeded", dr["status"] == "succeeded", dr["status"])
        a.check("all ten stages completed", [s["status"] for s in dr["stages"]] == ["completed"] * 10,
                [(s["stage"], s["status"]) for s in dr["stages"]])
        a.note("stage model labels: " + ", ".join(sorted({s.get("model") or "-" for s in dr["stages"]}))
               + " (APEX_LLM_MODE=test: scripted test provider, no external call)")
        # One calculation path (M2): the memo's revenue growth is the Financials tab's, computed from ledger facts.
        fin = a.j("GET", f"/api/v2/diligence-runs/{dr['id']}/stages/financial", "04_financial_stage")
        figs = {f["id"]: f for f in fin["figures"]}
        figs.update({f["id"]: f for st in ("intake", "commercial") for f in
                     a.j("GET", f"/api/v2/diligence-runs/{dr['id']}/stages/{st}")["figures"]})
        g = next((m for m in fin["metrics"] if m["name"] == "revenue_growth" and m["period"] == "FY2025"), None)
        eng = a.j("GET", f"/api/v2/decisions/{did}/financial-analysis")["run"]
        eg = next(c for sec in eng["sections"].values() for c in sec if c["metric"] == "net_revenue_growth")
        ev = Decimal(str(eg["value"]["FY2025"])).quantize(Decimal("0.0001")) if eg.get("value") else None
        a.check("memo revenue growth equals the Financials tab (same ledger facts)",
                g is not None and g["status"] == "computed" and ev is not None and Decimal(g["value"]) == ev
                and all(figs.get(i, {}).get("ledger_fact") for i in g["inputs"]),
                g and (g["value"], [figs.get(i, {}).get("ledger_fact") is not None for i in g["inputs"]], str(ev)),
                "equal; inputs are ledger facts")
        reg = a.j("GET", f"/api/v2/decisions/{did}/statements?limit=2000", "04_statements")
        items = reg["items"]
        a.check("statements recorded", len(items) >= 10, len(items), ">= 10")
        a.check("every statement classified", all(x.get("classification") for x in items),
                sum(1 for x in items if not x.get("classification")), "0 unclassified")
        mem = a.j("GET", f"/api/v2/diligence-runs/{dr['id']}/memo")["markdown"]
        a.check("revenue contradiction recorded (deck 4.2M vs workbook 3.6M)", "4200000" in mem and "3600000" in mem, "memo text")
        a.check("repeat-rate contradiction recorded (45% vs 17,980/58,000)", "45%" in mem and "17,980" in mem, "memo text")
        a.check("SAM contradiction recorded ($6.5B vs third-party $5.1B)", "6.5B" in mem and "5.1B" in mem, "memo text")
        a.check("cash balance recorded as missing, not estimated", "GAP-financial-cash" in mem, "memo text")

    # ================================================================ 5. market and competitors
    @a.step(5, "Run market and competitor diligence (analyst market model, competitor register)")
    def _():
        inputs = {"currency": "USD", "year": 2026,
                  "segments": [{"name": "Urban plant-milk households (synthetic)",
                                "units": {"value": 4000000, "source": "Synthetic category study 2025", "basis": "third_party"},
                                "addressable_share": {"value": "0.30", "source": "Synthetic survey", "basis": "third_party"},
                                "purchases_per_year": {"value": 24, "source": "Synthetic panel", "basis": "third_party"},
                                "average_price": {"value": "3.5", "source": "Data-room price list", "basis": "data_room_analysis"}}],
                  "serviceable_filters": [{"name": "online channel", "share": {"value": "0.4", "source": "Synthetic channel study",
                                                                               "basis": "third_party"}}],
                  "obtainable_share": {"value": "0.05", "basis": "analyst_assumption", "source": "Acceptance case assumption"},
                  "claims": [{"kind": "SAM", "value": 6500000000, "source": "Pitch deck", "basis": "management_claim"}]}
        r = a.j("POST", f"/api/v2/decisions/{did}/market-sizing", "05_market",
                json={"inputs": inputs, "notes": "Synthetic acceptance inputs"})
        calcs = {c["metric"]: c for sec in r["run"]["sections"].values() for c in sec}
        tam = calcs.get("tam_bottom_up")
        a.check("bottom-up TAM from sourced drivers", tam and Decimal(str(tam["value"])) == Decimal(100800000),
                tam and tam["value"], "4,000,000 x 0.30 x 24 x 3.5 = 100,800,000")
        a.check("every TAM input carries its source", tam and all(i.get("source") for i in tam["inputs"]),
                tam and len(tam["inputs"]))
        a.check("deck SAM compared with the bottom-up SAM", "claimed_sam_vs_bottom_up" in calcs, sorted(calcs))
        a.j("POST", f"/api/v2/decisions/{did}/competitors", "05_competitor",
            json={"name": "Competitor Alpha Oats (synthetic)", "category": "oat milk"})
        comps = a.j("GET", f"/api/v2/decisions/{did}/competitors")
        names = [x["name"] for x in comps.get("items", comps if isinstance(comps, list) else [])]
        a.check("competitor register", "Competitor Alpha Oats (synthetic)" in names, names)

    # ================================================================ 6. consumer intelligence
    @a.step(6, "Process consumer intelligence (MOCK collection, synthetic records)")
    def _():
        st = a.j("GET", "/api/v2/consumer-discovery/status", "06_status")
        a.check("no live collection credential in this instance", st["apify_token_configured"] is False,
                (st["apify_token_configured"], st["apify_auth_mode"]), "False")
        live = a.call("POST", f"/api/v2/decisions/{did}/consumer-discovery/runs", expect=(200, 201, 202, 409, 422),
                      json={"brand": BRAND, "mode": "live"})
        lj = live.json()
        a.check("a live run is refused before any network call", live.status_code in (409, 422) or lj.get("status") in
                ("blocked_config", "blocked_policy"), (live.status_code, lj.get("status") or lj.get("code")))
        run = a.j("POST", f"/api/v2/decisions/{did}/consumer-discovery/runs", json={
            "brand": BRAND, "website": "https://www.brightleafoats.example", "products": ["Oat Milk", "Oat Bites"],
            "category": "food", "competitors": ["Competitor Alpha Oats"], "geography": "IN", "mode": "mock"})
        run = a.wait(f"/api/v2/consumer-discovery/runs/{run['id']}", lambda b: b["status"] in TERMINAL, 300, "06_run")
        a.check("mock collection finished", run["status"] in ("succeeded", "partial"), run["status"])
        a.check("records accepted", (run.get("summary") or {}).get("records_accepted", 0) > 0,
                {k: v for k, v in (run.get("summary") or {}).items() if not isinstance(v, (dict, list))})
        rep = a.j("GET", f"/api/v2/decisions/{did}/consumer-discovery/report?format=json", "06_report")
        sec = rep["sections"]
        comp = sum(v["records"] for v in sec["19_competitor_comparisons"]["competitor_listing_reviews"].values())
        brand = sum(sec["10_sentiment"]["counts"].values())
        a.check("brand sentiment excludes competitor-listing reviews", brand + comp == sec["6_total_reviews"]["unique_records"],
                f"brand={brand} competitor={comp} unique={sec['6_total_reviews']['unique_records']}")
        a.check("report labelled synthetic", rep["data_status"] == "synthetic", rep["data_status"])
        for fmt, ext in (("pdf", "pdf"), ("docx", "docx"), ("markdown", "md")):
            (out / f"consumer_intelligence_report.{ext}").write_bytes(
                a.call("GET", f"/api/v2/decisions/{did}/consumer-discovery/report?format={fmt}").content)
        a.note("the consumer evidence reaches the diligence memo and the IC pack through the deal's linked consumer "
               "company; there is no separate publish step (checked in steps 7 and 9)")

    # ================================================================ 7. thesis and counter-thesis
    @a.step(7, "Generate the thesis and counter-thesis (diligence re-run with market and consumer evidence)")
    def _():
        dr = a.j("POST", f"/api/v2/decisions/{did}/diligence-runs", json={"playbook": "consumer"})
        dr = a.wait(f"/api/v2/diligence-runs/{dr['id']}", lambda b: b["status"] in ("succeeded", "failed", "cancelled"),
                    600, "07_diligence_run_2")
        a.ctx["run"] = dr
        a.check("diligence run 2 succeeded", dr["status"] == "succeeded", dr["status"])
        m = a.j("GET", f"/api/v2/diligence-runs/{dr['id']}/memo", "07_memo")
        a.ctx["memo"] = m
        memo, md = m["memo"], m["markdown"]
        a.check("thesis points present", len(memo.get("thesis") or []) > 0, len(memo.get("thesis") or []))
        red = next((s for s in dr["stages"] if s["stage"] == "red_team"), {})
        a.check("red-team objections (counter-thesis) present", (red.get("counts") or {}).get("objections", 0) > 0
                and "## 11. Red-team objections" in md, red.get("counts"))
        a.check("each objection answered or left open explicitly", len(memo.get("responses") or []) > 0,
                len(memo.get("responses") or []))
        a.check("recommendation capped by decision gates", dr["recommendation"] == "further_diligence"
                and len(memo.get("recommendation_capped_by") or []) > 0,
                (dr["recommendation"], len(memo.get("recommendation_capped_by") or [])), "further_diligence (cash missing)")
        a.check("consumer evidence used in the memo", "9a. Consumer intelligence" in md and "No consumer intelligence collected"
                not in md, "memo section 9a")
        # F9 / M3: the analyst's sourced market model reaches diligence.
        mkt = a.j("GET", f"/api/v2/diligence-runs/{dr['id']}/stages/market", "07_market_stage")
        a.check("analyst bottom-up model closes the 'independent market source' gap (F9)",
                "GAP-market-independent_market_source" not in {g["id"] for g in mkt["gaps"]}
                and "Analyst bottom-up model 'default' v1: TAM 100,800,000" in md,
                [g["id"] for g in mkt["gaps"]], "gap absent; model in memo section 8")

    # ================================================================ 8. risks and diligence questions
    @a.step(8, "Generate the risk register and diligence questions")
    def _():
        risks = a.j("GET", f"/api/v2/decisions/{did}/risks", "08_risks_before")
        sugg = risks.get("suggestions") or []
        a.check("rule-based risk suggestions offered", len(sugg) > 0, [s_["rule"] for s_ in sugg])
        for s_ in sugg:
            a.call("POST", f"/api/v2/decisions/{did}/risks/adopt", json={"rule": s_["rule"]})
        a.j("POST", f"/api/v2/decisions/{did}/risks", "08_manual_risk", json={
            "title": "Single co-packer dependency (PackRight Foods)", "category": "operations", "likelihood": "medium",
            "impact": "high", "description": "All production depends on one co-packer under an annually renewing contract."})
        risks = a.j("GET", f"/api/v2/decisions/{did}/risks", "08_risks_after")
        a.check("register holds the adopted and analyst risks", len(risks["items"]) == len(sugg) + 1,
                f"{len(risks['items'])} items", f"{len(sugg) + 1}")
        md = a.ctx.get("memo", {}).get("markdown", "")
        a.check("diligence risk register in the memo (incl. co-packer)", "## 10. Risk register" in md and "co-packer" in md,
                "memo section 10")
        qs = a.ctx.get("memo", {}).get("memo", {}).get("open_questions") or []
        a.check("diligence questions and information requests", len(qs) > 0 and "## 12. Information gaps" in md, len(qs))

    # ================================================================ 9. IC report
    @a.step(9, "Produce the final IC report in PDF and DOCX")
    def _():
        rep = a.j("POST", f"/api/v2/decisions/{did}/ic-reports", json={"generator": "evidence_only"})
        rep = a.wait(f"/api/v2/ic-reports/{rep['id']}", lambda b: b["status"] != "generating", 300, "09_ic_report")
        a.ctx["report"] = rep["id"]
        a.check("report complete", rep["status"] == "complete", rep["status"])
        a.check("recommendation follows the diligence gates", rep["recommendation"]["category"] == "further_diligence",
                rep["recommendation"]["label"])
        pc = rep.get("pack_counts") or {}
        a.check("consumer evidence included in the IC pack", pc.get("consumer", 0) > 0, pc)
        pdf = a.call("GET", f"/api/v2/ic-reports/{rep['id']}/export?format=pdf").content
        docx_b = a.call("GET", f"/api/v2/ic-reports/{rep['id']}/export?format=docx").content
        md = a.call("GET", f"/api/v2/ic-reports/{rep['id']}/export?format=markdown").content.decode()
        (out / "ic_report.pdf").write_bytes(pdf)
        (out / "ic_report.docx").write_bytes(docx_b)
        (out / "ic_report.md").write_text(md)
        a.check("PDF valid", pdf[:5] == b"%PDF-", len(pdf))
        a.check("DOCX valid", docx_b[:2] == b"PK", len(docx_b))
        a.check("IC report does not ask for an independent market source the analyst model provides (F9)",
                "Market size from a source other than management" not in md and "Bottom-up TAM (market model" in md,
                "text search", "no request; bottom-up TAM listed")
        import pymupdf
        import docx as pydocx
        ptxt = "".join(p.get_text() for p in pymupdf.open(stream=pdf, filetype="pdf"))
        d = pydocx.Document(io.BytesIO(docx_b))
        dtxt = "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
        for name, t in (("PDF", ptxt), ("DOCX", dtxt)):
            flat = " ".join(t.split())
            a.check(f"{name}: revenue contradiction stated", ("4,200,000" in flat or "4200000" in flat) and
                    ("3,600,000" in flat or "3600000" in flat), "text search")
            a.check(f"{name}: synthetic-data label", "SYNTHETIC" in flat.upper(), "text search")
            a.check(f"{name}: cash balance stated as missing", "cash balance" in flat.lower(), "text search")
        heads = [l[3:].strip() for l in md.splitlines() if l.startswith("## ")]
        flatp, flatd = " ".join(ptxt.split()), " ".join(dtxt.split())
        miss_p = [h for h in heads if " ".join(h.split())[:30] not in flatp]
        miss_d = [h for h in heads if " ".join(h.split())[:30] not in flatd]
        a.check("IC report has the 22 mandated sections in order (M4)",
                [h.split(". ", 1)[0] for h in heads] == [str(n) for n in range(1, 23)]
                and heads[10] == "11. Financial Projections" and heads[21] == "22. Financial Calculations Appendix",
                len(heads), "22")
        calc = md.split("## 22. Financial Calculations Appendix", 1)[-1]
        a.check("calculations appendix gives formula and inputs for each computed metric (M4)",
                "formula `" in calc and "inputs: [" in calc, "text search")
        prof = a.j("GET", f"/api/v2/decisions/{did}/profile")
        a.check("deal stage follows the workflow (F3)", prof["stage"] in ("diligence", "ic_review"), prof["stage"],
                "diligence or ic_review")
        a.check("PDF carries every section heading", not miss_p, miss_p or len(heads))
        a.check("DOCX carries every section heading", not miss_d, miss_d or len(heads))

    a.ctx["ui_review"] = "frontend/e2e/acceptance.spec.ts"


def render(res: dict) -> str:
    L = ["# Stage 6 acceptance test: synthetic consumer-company case", "",
         f"Run {res['started_at']} against `{res['api']}` (local instance, mock worker, mock Apify transport). "
         f"**{res['passed_steps']}/{res['total_steps']} API steps pass; {res['passed_checks']}/{res['total_checks']} checks.**", ""]
    for s in res["steps"]:
        L += [f"## Step {s['step']}: {s['title']} — {'PASS' if s['passed'] else 'FAIL'}", ""]
        if s["error"]:
            L += [f"**Error:** `{s['error']}`", ""]
        L += ["| Check | Expected | Observed | Result |", "|---|---|---|---|"]
        for c in s["checks"]:
            L.append(f"| {c['check']} | {c['expected']} | {c['observed'].replace('|', '/')[:200]} | "
                     f"{'PASS' if c['passed'] else '**FAIL**'} |")
        for n in s["notes"]:
            L.append(f"\n- Note: {n}")
        L.append("")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="../docs/acceptance")
    ap.add_argument("--raw", default=None, help="directory for raw API responses (keep outside the repository)")
    ap.add_argument("--session", default=None, help="file for the UI-review login (keep outside the repository)")
    args = ap.parse_args()
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    raw = pathlib.Path(args.raw) if args.raw else None
    if raw:
        raw.mkdir(parents=True, exist_ok=True)
    session = pathlib.Path(args.session or (pathlib.Path.home() / ".apex-acceptance-session.json"))
    a = Acceptance(args.api, raw)
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    run(a, out, session)
    res = {"started_at": started, "api": args.api, "deal_id": a.ctx.get("deal"), "steps": a.steps,
           "total_steps": len(a.steps), "passed_steps": sum(s["passed"] for s in a.steps),
           "total_checks": sum(len(s["checks"]) for s in a.steps),
           "passed_checks": sum(c["passed"] for s in a.steps for c in s["checks"])}
    for s in res["steps"]:
        s.pop("trace", None) if s["passed"] else None
    (out / "acceptance_results.json").write_text(json.dumps(res, indent=1, default=str))
    (out / "acceptance_results.md").write_text(render(res))
    print(f"{res['passed_steps']}/{res['total_steps']} steps, {res['passed_checks']}/{res['total_checks']} checks. "
          f"Deal {res['deal_id']}. Session file: {session}")
    return 0 if res["passed_steps"] == res["total_steps"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
