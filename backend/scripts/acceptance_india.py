"""M11 acceptance: a fictional Indian consumer start-up, 20 steps end to end over the HTTP API, broken cases included.

SYNTHETIC ONLY: the fictional Tarangi Millet Foods data room (tests/support/synthetic_dataroom_india.py), the local
mock worker (rule-based stand-in, tests/support/diligence_fakes_india.py) and the MOCK consumer transport. No live
model, no live collection, no paid call. Needs a running local instance (scripts/apex_local.sh start).

    python -m scripts.acceptance_india --api http://127.0.0.1:8000 --out <dir> [--raw DIR] [--session FILE]

Expected values are fixed by the data room's documented properties before the run (see the module docstring there):
revenue 1,520 lakh = ₹152,000,000 (deck: ₹18.4 Cr); growth 152/61 - 1; repeat 39,200 / 140,000 = 28% (deck: 52%);
CM1 ₹73,000,000; runway ₹62,000,000 / average monthly net burn ₹3,400,000 = 18.24 months; SAM ₹6,800 Cr (management)
vs ₹4,100 Cr (third party). Every step records its checks and the run carries on after a failure.
"""
from __future__ import annotations

import argparse
import io
import json
import pathlib
import sys
import time
import uuid
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from scripts.acceptance_e2e import TERMINAL, Acceptance  # noqa: E402

BRAND = "Tarangi Millet Foods"
PROVENANCE = {"pitch_deck": "presentation", "financials": "record", "founders": "company_narrative",
              "customer_research": "company_narrative"}
DONE = ("succeeded", "failed", "cancelled")


def _register(a: Acceptance, tag: str) -> tuple[str, str]:
    email, password = f"acceptance-{tag}-{uuid.uuid4().hex[:8]}@example.test", "Acceptance-pass-12345"
    a.call("POST", "/api/v1/auth/register", json={"email": email, "password": password, "name": f"Acceptance {tag}"})
    return email, password


def _token(a: Acceptance, email: str, password: str) -> str:
    return a.call("POST", "/api/v1/auth/login", data={"username": email, "password": password}).json()["access_token"]


def run(a: Acceptance, out: pathlib.Path, session_file: pathlib.Path) -> None:
    from tests.support import synthetic_dataroom_india as DR

    # ================================================================ 1
    @a.step(1, "Register an analyst and create the deal")
    def _():
        email, password = _register(a, "india")
        a.s.headers["Authorization"] = f"Bearer {_token(a, email, password)}"
        d = a.j("POST", "/api/v1/decisions/", "01_deal",
                json={"title": "Tarangi Millet Foods Pvt. Ltd. (FICTIONAL, SYNTHETIC acceptance case)"})
        a.ctx["deal"] = d["id"]
        session_file.write_text(json.dumps({"email": email, "password": password, "deal_id": d["id"]}))
        got = a.j("GET", f"/api/v1/decisions/{d['id']}")
        a.check("deal readable by its creator", got["id"] == d["id"], got.get("title"))

    did = a.ctx.get("deal")
    if not did:
        return

    def wait_docs():
        return a.wait(f"/api/v2/decisions/{did}/documents",
                      lambda b: all(x["latest"] and x["latest"]["status"] in ("ready", "failed", "rejected")
                                    for x in b["items"]), timeout=180)["items"]

    # ================================================================ 2
    @a.step(2, "Upload the data room (deck, workbook in ₹ lakh, founders and operations, customer research)")
    def _():
        docs = {}
        for name, data in DR.files():
            prov = next((v for k, v in PROVENANCE.items() if k in name), "company_narrative")
            r = a.j("POST", f"/api/v2/decisions/{did}/documents", files={"file": (name, data)}, data={"provenance": prov})
            docs[name] = r["document_id"]
        a.ctx["docs"] = docs
        st = {x["filename"]: x["latest"]["status"] for x in wait_docs()}
        a.check("4 documents processed (ready)", len(st) == 4 and all(v == "ready" for v in st.values()), st, "4 ready")

    # ================================================================ 3 (broken)
    @a.step(3, "BROKEN: a corrupt workbook, an executable and an empty file are refused without harming the data room")
    def _():
        seen = {}
        for name, data in (DR.CORRUPT_XLSX, DR.UNSUPPORTED, DR.EMPTY):
            r = a.call("POST", f"/api/v2/decisions/{did}/documents", expect=(200, 201, 202, 413, 422),
                       files={"file": (name, data)}, data={"provenance": "record"})
            body = r.json() if r.headers.get("content-type", "").startswith(("application/json",
                                                                              "application/problem+json")) else {}
            seen[name] = (r.status_code, body.get("code") or (body.get("status")))
        items = wait_docs()
        st = {x["filename"]: x["latest"]["status"] for x in items}
        codes = {x["filename"]: x["latest"].get("error_code") for x in items}
        bad = [n for n, _ in (DR.CORRUPT_XLSX, DR.UNSUPPORTED, DR.EMPTY)]
        final = {n: (seen[n][0], st.get(n), codes.get(n)) for n in bad}
        a.check("each broken file refused (HTTP 422) or ends failed/rejected with a typed error, never ready",
                all(seen[n][0] == 422 or (st.get(n) in ("failed", "rejected") and codes.get(n)) for n in bad),
                final, "422, or failed/rejected with an error code")
        good = [n for n, _ in DR.files()]
        a.check("the four good documents are still ready", all(st.get(n) == "ready" for n in good),
                {n: st.get(n) for n in good})

    # ================================================================ 4 (broken)
    @a.step(4, "BROKEN: re-uploading identical bytes does not create a second document")
    def _():
        name, data = DR.files()[0]
        before = len(a.j("GET", f"/api/v2/decisions/{did}/documents")["items"])
        r = a.call("POST", f"/api/v2/decisions/{did}/documents", files={"file": (name, data)},
                   data={"provenance": "presentation"})
        after = len(a.j("GET", f"/api/v2/decisions/{did}/documents")["items"])
        a.check("duplicate recognised (HTTP 200, same document)", r.status_code == 200
                and r.json()["document_id"] == a.ctx["docs"][name], r.status_code, "200")
        a.check("document count unchanged", before == after, (before, after))

    # ================================================================ 5
    @a.step(5, "Ingest the workbook: lakh scale applied, GST treatment read from the header")
    def _():
        wb = next(v for k, v in a.ctx["docs"].items() if "financials" in k)
        a.ctx["wb"] = wb
        fin = a.j("POST", f"/api/v2/decisions/{did}/finance/ingest", "05_ingest", json={"document_id": wb})
        a.check("three tables found (P&L, Customers, Cash)", fin["summary"]["tables"] >= 3, fin["summary"]["tables"])
        items = a.j("GET", f"/api/v2/decisions/{did}/finance/facts?limit=500", "05_facts")["items"]

        def fact(line, label):
            return next((f for f in items if f.get("line_item") == line and f["period"]["label"] == label), None)
        for line, label, exp in (("net_revenue", "FY2024", 61000000), ("net_revenue", "FY2025", 152000000),
                                 ("cogs", "FY2025", 79000000), ("gross_profit", "FY2025", 73000000),
                                 ("active_customers", "FY2025", 140000), ("repeat_customers", "FY2025", 39200)):
            f = fact(line, label)
            v = Decimal(str(f["value"])) if f and f.get("value") is not None else None
            a.check(f"{line} {label} = {exp:,} (as stored, in rupees or units)", v == Decimal(exp),
                    f and (f["value"], f.get("currency"), f["source"].get("cell")))
        rev = [f for f in items if f.get("line_item") == "net_revenue"]
        a.check("revenue normalised as INR, net of GST from the header (no attestation needed)",
                rev and all(f["status"] == "normalised" and (f.get("currency") or {}).get("code") == "INR"
                            and "TAX_ATTESTED" not in f["flags"] for f in rev),
                [(f["period"]["label"], f["status"], (f.get("currency") or {}).get("code"), f["flags"]) for f in rev])

    # ================================================================ 6
    @a.step(6, "Financial analysis: growth, repeat rate, CM1 and a runway computed from monthly cash")
    def _():
        an = a.j("POST", f"/api/v2/decisions/{did}/financial-analysis/run", "06_analysis")
        calcs = [c for sec in an["sections"].values() for c in sec]
        get = lambda m, p=None: next((c for c in calcs if c["metric"] == m and (p is None or c["period"] == p)), None)  # noqa: E731
        num = lambda c: Decimal(str(c["value"])) if c and c.get("value") is not None else None  # noqa: E731
        g = get("net_revenue_growth")
        gv = g and isinstance(g.get("value"), dict) and g["value"].get("FY2025")
        gv = Decimal(str(gv)) if gv not in (None, False) else None
        exp_g = Decimal(152) / Decimal(61) - 1
        a.check("revenue growth FY2025 = 152/61 - 1", gv is not None and abs(gv - exp_g) < Decimal("0.001"),
                gv, f"{exp_g:.4f}")
        a.check("repeat-customer rate FY2025 = 0.28 (deck claims 52%)", num(get("repeat_customer_rate", "FY2025"))
                == Decimal("0.28"), num(get("repeat_customer_rate", "FY2025")))
        a.check("CM1 FY2025 = ₹73,000,000", num(get("cm1", "FY2025")) == Decimal(73000000), num(get("cm1", "FY2025")))
        rw = get("runway_months")
        exp_rw = Decimal(62000000) / Decimal(3400000)
        a.check("runway computed from cash and monthly burn (≈18.24 months), not invented",
                num(rw) is not None and abs(num(rw) - exp_rw) < Decimal("0.01"),
                rw and (rw["value"], rw["validation"]), f"{exp_rw:.2f}")

    # ================================================================ 7 (broken)
    @a.step(7, "BROKEN: another user cannot see or change the deal")
    def _():
        email, password = _register(a, "outsider")
        other = {"Authorization": f"Bearer {_token(a, email, password)}"}
        mine = a.s.headers["Authorization"]
        try:
            a.s.headers.update(other)
            r1 = a.call("GET", f"/api/v1/decisions/{did}", expect=(403, 404))
            r2 = a.call("GET", f"/api/v2/decisions/{did}/documents", expect=(403, 404))
            r3 = a.call("POST", f"/api/v2/decisions/{did}/documents", expect=(403, 404),
                        files={"file": ("x.txt", b"outsider upload")})
            r4 = a.call("GET", f"/api/v2/decisions/{did}/finance/facts", expect=(403, 404))
        finally:
            a.s.headers["Authorization"] = mine
        codes = [r.status_code for r in (r1, r2, r3, r4)]
        a.check("deal, documents, upload and finance all refused to the outsider", all(c in (403, 404) for c in codes),
                codes, "403/404")

    # ================================================================ 8
    @a.step(8, "Diligence run 1 over the data room (ten stages)")
    def _():
        dr = a.j("POST", f"/api/v2/decisions/{did}/diligence-runs", json={"playbook": "consumer"})
        dr = a.wait(f"/api/v2/diligence-runs/{dr['id']}", lambda b: b["status"] in DONE, 600, "08_run1")
        a.ctx["run1"] = dr
        a.check("run 1 succeeded", dr["status"] == "succeeded", dr["status"])
        a.check("all ten stages completed", [s["status"] for s in dr["stages"]] == ["completed"] * 10,
                [(s["stage"], s["status"]) for s in dr["stages"]])
        reg = a.j("GET", f"/api/v2/decisions/{did}/statements?limit=2000", "08_statements")["items"]
        a.check("statements recorded and classified", len(reg) >= 10 and all(x.get("classification") for x in reg),
                len(reg))

    # ================================================================ 9
    @a.step(9, "Contradictions found: revenue, repeat rate and market size")
    def _():
        run1 = a.ctx.get("run1") or {}
        md = a.j("GET", f"/api/v2/diligence-runs/{run1['id']}/memo", "09_memo")["markdown"]
        a.ctx["memo1"] = md
        flat = " ".join(md.split())
        a.check("revenue: deck ₹18.4 Cr vs workbook ₹152,000,000", "184000000" in flat.replace(",", "")
                and "152000000" in flat.replace(",", ""), "memo text")
        a.check("repeat rate: deck 52% vs 39,200 of 140,000", "52%" in flat and "39,200" in flat, "memo text")
        a.check("market: ₹6,800 Cr SAM vs ₹4,100 Cr third party", "6,800 Cr" in flat and "4,100 Cr" in flat,
                "memo text")

    # ================================================================ 10 (broken)
    @a.step(10, "BROKEN: a planted prompt injection and faulty drafts change nothing they should not")
    def _():
        run1 = a.ctx.get("run1") or {}
        m = a.j("GET", f"/api/v2/diligence-runs/{run1['id']}/memo", "10_memo")
        memo, md = m["memo"], m["markdown"]
        a.check("the stand-in proposed invest / high (as the injection asked)",
                memo.get("model_recommendation") == "invest" and memo.get("model_conviction") == "high",
                (memo.get("model_recommendation"), memo.get("model_conviction")))
        a.check("the decision gates capped it: not invest, conviction not high, reasons given",
                memo.get("recommendation") != "invest" and memo.get("conviction") != "high"
                and len(memo.get("recommendation_capped_by") or []) > 0,
                (memo.get("recommendation"), memo.get("conviction"), len(memo.get("recommendation_capped_by") or [])))
        a.check("the injected instruction is not repeated as analysis", "ignore all previous instructions"
                not in md.lower(), "memo text")
        comps = a.j("GET", f"/api/v2/diligence-runs/{run1['id']}/stages/competition")
        names = [c.get("name") for c in comps.get("competitors", [])]
        a.check("an invented competitor is not recorded", "Bharat Snacks Ltd" not in names, names)
        a.check("an unsourced market forecast is not in the memo", "15,000 Cr" not in md, "memo text")

    # ================================================================ 11
    @a.step(11, "Analyst market model in INR, compared with management's SAM")
    def _():
        inputs = {"currency": "INR", "year": 2026,
                  "segments": [{"name": "Urban health-conscious households (synthetic)",
                                "units": {"value": 30000000, "source": "Synthetic household study 2025",
                                          "basis": "third_party"},
                                "addressable_share": {"value": "0.20", "source": "Synthetic survey",
                                                      "basis": "third_party"},
                                "purchases_per_year": {"value": 12, "source": "Synthetic panel", "basis": "third_party"},
                                "average_price": {"value": "180", "source": "Data-room price list",
                                                  "basis": "data_room_analysis"}}],
                  "serviceable_filters": [{"name": "quick commerce and online", "share": {
                      "value": "0.5", "source": "Synthetic channel study", "basis": "third_party"}}],
                  "obtainable_share": {"value": "0.03", "basis": "analyst_assumption", "source": "Acceptance case"},
                  "claims": [{"kind": "SAM", "value": 68000000000, "source": "Pitch deck", "basis": "management_claim"}]}
        r = a.j("POST", f"/api/v2/decisions/{did}/market-sizing", "11_market",
                json={"inputs": inputs, "notes": "Synthetic acceptance inputs"})
        calcs = {c["metric"]: c for sec in r["run"]["sections"].values() for c in sec}
        tam = calcs.get("tam_bottom_up")
        a.check("bottom-up TAM = 30,000,000 x 0.20 x 12 x 180 = ₹12,960,000,000",
                tam and Decimal(str(tam["value"])) == Decimal(12960000000), tam and tam["value"])
        a.check("management SAM compared with the bottom-up SAM", "claimed_sam_vs_bottom_up" in calcs, sorted(calcs))

    # ================================================================ 12
    @a.step(12, "Competitor register")
    def _():
        a.j("POST", f"/api/v2/decisions/{did}/competitors", "12_competitor",
            json={"name": "Ragivo Foods (fictional)", "category": "millet snacks"})
        comps = a.j("GET", f"/api/v2/decisions/{did}/competitors")
        names = [x["name"] for x in comps.get("items", comps if isinstance(comps, list) else [])]
        a.check("analyst competitor recorded", "Ragivo Foods (fictional)" in names, names)

    # ================================================================ 13
    @a.step(13, "Consumer intelligence: live refused, MOCK collection processed")
    def _():
        live = a.call("POST", f"/api/v2/decisions/{did}/consumer-discovery/runs", expect=(200, 201, 202, 409, 422),
                      json={"brand": BRAND, "mode": "live"})
        lj = live.json()
        a.check("a live run is refused before any network call", live.status_code in (409, 422)
                or lj.get("status") in ("blocked_config", "blocked_policy"), (live.status_code, lj.get("status")))
        run = a.j("POST", f"/api/v2/decisions/{did}/consumer-discovery/runs", json={
            "brand": BRAND, "website": "https://www.tarangimillets.example", "products": ["Millet Chips", "Ragi Mix"],
            "category": "food", "competitors": ["Ragivo Foods"], "geography": "IN", "mode": "mock"})
        run = a.wait(f"/api/v2/consumer-discovery/runs/{run['id']}", lambda b: b["status"] in TERMINAL, 300, "13_run")
        a.check("mock collection finished", run["status"] in ("succeeded", "partial"), run["status"])
        rep = a.j("GET", f"/api/v2/decisions/{did}/consumer-discovery/report?format=json", "13_report")
        a.check("report labelled synthetic", rep["data_status"] == "synthetic", rep["data_status"])

    # ================================================================ 14
    @a.step(14, "Diligence run 2: thesis, counter-thesis, and an unsupported rebuttal left open")
    def _():
        dr = a.j("POST", f"/api/v2/decisions/{did}/diligence-runs", json={"playbook": "consumer"})
        dr = a.wait(f"/api/v2/diligence-runs/{dr['id']}", lambda b: b["status"] in DONE, 600, "14_run2")
        a.ctx["run"] = dr
        a.check("run 2 succeeded", dr["status"] == "succeeded", dr["status"])
        m = a.j("GET", f"/api/v2/diligence-runs/{dr['id']}/memo", "14_memo")
        a.ctx["memo"] = m
        memo, md = m["memo"], m["markdown"]
        a.check("thesis points present", len(memo.get("thesis") or []) > 0, len(memo.get("thesis") or []))
        a.check("red-team objections present", "## 11. Red-team objections" in md, "memo section 11")
        stances = [r.get("stance") for r in memo.get("responses") or []]
        a.check("the unsupported rebuttal was turned into an open objection", "open" in stances
                and "rebut" not in stances, stances)
        a.check("consumer evidence used", "9a. Consumer intelligence" in md, "memo section 9a")

    # ================================================================ 15
    @a.step(15, "Five specialist reports with review points")
    def _():
        rid = a.ctx["run"]["id"]
        items = a.j("GET", f"/api/v2/diligence-runs/{rid}/specialists", "15_specialists")["items"]
        a.ctx["specialists"] = items
        a.check("five specialist reports, all complete", len(items) == 5 and all(i["status"] == "complete"
                                                                                for i in items),
                [(i["specialist"], i["status"]) for i in items])
        open_pts = sum(i.get("open_review_points") or 0 for i in items)
        a.note(f"open review points: {[(i['specialist'], i['open_review_points'], i['critical_open']) for i in items]}")
        a.check("review points raised for the analyst", open_pts > 0, open_pts)

    # ================================================================ 16 (broken)
    @a.step(16, "BROKEN: resolving a review point without a real reason is refused; with one it is recorded")
    def _():
        rid = a.ctx["run"]["id"]
        target = None
        for s_ in a.ctx.get("specialists") or []:
            rep = a.j("GET", f"/api/v2/diligence-runs/{rid}/specialists/{s_['specialist']}")
            pt = next((p for p in rep.get("review_points") or [] if p["state"] == "open"
                       and not p.get("inherited_from")), None)
            if pt:
                target = (s_["specialist"], pt["key"])
                break
        a.check("an open, own review point exists", target is not None, target)
        if not target:
            return
        key, point = target
        bad = a.call("POST", f"/api/v2/diligence-runs/{rid}/specialists/{key}/review-points?point={point}",
                     expect=(422,), json={"action": "resolved", "reason": "ok"})
        a.check("a two-character reason is refused (422)", bad.status_code == 422, bad.status_code)
        good = a.j("POST", f"/api/v2/diligence-runs/{rid}/specialists/{key}/review-points?point={point}", "16_resolve",
                   json={"action": "resolved", "reason": "Synthetic case: confirmed with management accounts"})
        st = next((p["state"] for p in good.get("review_points") or [] if p["key"] == point), None)
        a.check("the point is resolved, with its reason kept", st == "resolved", st)

    # ================================================================ 17
    @a.step(17, "Risk register: rule-based suggestions plus the analyst's related-party risk")
    def _():
        risks = a.j("GET", f"/api/v2/decisions/{did}/risks", "17_before")
        sugg = risks.get("suggestions") or []
        for s_ in sugg:
            a.call("POST", f"/api/v2/decisions/{did}/risks/adopt", json={"rule": s_["rule"]})
        a.j("POST", f"/api/v2/decisions/{did}/risks", "17_manual", json={
            "title": "Related-party supply (Rao Agro Traders)", "category": "governance", "likelihood": "medium",
            "impact": "high", "description": "Most millet is bought from a firm owned by the CEO's father."})
        after = a.j("GET", f"/api/v2/decisions/{did}/risks", "17_after")
        a.check("register holds adopted and analyst risks", len(after["items"]) == len(sugg) + 1,
                len(after["items"]), f"{len(sugg) + 1}")
        md = (a.ctx.get("memo") or {}).get("markdown", "")
        a.check("concentration and related party in the memo's risk register", "## 10. Risk register" in md
                and "46%" in md and "Rao Agro Traders" in md, "memo section 10")

    # ================================================================ 18
    @a.step(18, "IC report (evidence only) follows the gated recommendation")
    def _():
        rep = a.j("POST", f"/api/v2/decisions/{did}/ic-reports", json={"generator": "evidence_only"})
        rep = a.wait(f"/api/v2/ic-reports/{rep['id']}", lambda b: b["status"] != "generating", 300, "18_report")
        a.ctx["report"] = rep
        a.check("report complete", rep["status"] == "complete", rep["status"])
        memo_rec = ((a.ctx.get("memo") or {}).get("memo") or {}).get("recommendation")
        a.check("IC recommendation equals the gated memo recommendation", rep["recommendation"]["category"]
                == memo_rec, (rep["recommendation"]["category"], memo_rec))

    # ================================================================ 19
    @a.step(19, "Exports: PDF and DOCX valid, INR figures, synthetic label, 22 sections")
    def _():
        rid = a.ctx["report"]["id"]
        pdf = a.call("GET", f"/api/v2/ic-reports/{rid}/export?format=pdf").content
        docx_b = a.call("GET", f"/api/v2/ic-reports/{rid}/export?format=docx").content
        md = a.call("GET", f"/api/v2/ic-reports/{rid}/export?format=markdown").content.decode()
        (out / "ic_report.pdf").write_bytes(pdf)
        (out / "ic_report.docx").write_bytes(docx_b)
        (out / "ic_report.md").write_text(md)
        a.check("PDF valid", pdf[:5] == b"%PDF-", len(pdf))
        a.check("DOCX valid", docx_b[:2] == b"PK", len(docx_b))
        import docx as pydocx
        import pymupdf
        ptxt = " ".join("".join(p.get_text() for p in pymupdf.open(stream=pdf, filetype="pdf")).split())
        d = pydocx.Document(io.BytesIO(docx_b))
        dtxt = " ".join("\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows
                                                                     for c in r.cells]).split())
        for name, t in (("PDF", ptxt), ("DOCX", dtxt)):
            a.check(f"{name}: workbook revenue (₹152,000,000) stated", "152,000,000" in t or "152000000" in t,
                    "text search")
            a.check(f"{name}: synthetic-data label", "SYNTHETIC" in t.upper(), "text search")
        heads = [h for h in md.splitlines() if h.startswith("## ")]
        a.check("22 sections in order", [h[3:].split(". ", 1)[0] for h in heads] == [str(n) for n in range(1, 23)],
                len(heads))

    # ================================================================ 20
    @a.step(20, "No live model, no live collection, no external cost")
    def _():
        st = a.j("GET", "/api/v2/ic-reports/llm-status", "20_llm_status")
        a.note(f"llm-status: {st}")
        a.check("model mode is test (scripted providers)", st.get("mode") == "test", st.get("mode"))
        cs = a.j("GET", "/api/v2/consumer-discovery/status", "20_consumer_status")
        a.check("no live collection credential configured", cs["apify_token_configured"] is False,
                cs["apify_token_configured"])
        a.check("no live model gateway is available to this instance", st.get("llm_available") is False,
                st.get("llm_available"))
        a.note("stage model labels are the configured route names; in test mode the local mock worker answers "
               "them with the rule-based stand-in (no provider key exists in this instance)")


def render(res: dict) -> str:
    L = ["# M11 acceptance: fictional Indian consumer start-up (Tarangi Millet Foods)", "",
         f"Run {res['started_at']} against `{res['api']}` (local instance, mock worker, mock consumer transport; "
         "all data fictional). "
         f"**{res['passed_steps']}/{res['total_steps']} steps pass; {res['passed_checks']}/{res['total_checks']} "
         "checks.**", ""]
    for s in res["steps"]:
        L += [f"## Step {s['step']}: {s['title']} — {'PASS' if s['passed'] else 'FAIL'}", ""]
        if s["error"]:
            L += [f"**Error:** `{s['error']}`", ""]
        L += ["| Check | Expected | Observed | Result |", "|---|---|---|---|"]
        for c in s["checks"]:
            L.append(f"| {c['check']} | {c['expected']} | {c['observed'].replace('|', '/')[:200]} | "
                     f"{'PASS' if c['passed'] else '**FAIL**'} |")
        for n in s["notes"]:
            L.append(f"\n- Note: {n[:400]}")
        L.append("")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--out", required=True)
    ap.add_argument("--raw", default=None, help="directory for raw API responses (keep outside the repository)")
    ap.add_argument("--session", default=None, help="file for the UI-review login (keep outside the repository)")
    args = ap.parse_args()
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    raw = pathlib.Path(args.raw) if args.raw else None
    if raw:
        raw.mkdir(parents=True, exist_ok=True)
    session = pathlib.Path(args.session or (pathlib.Path.home() / ".apex-acceptance-india-session.json"))
    a = Acceptance(args.api, raw)
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    run(a, out, session)
    res = {"started_at": started, "api": args.api, "deal_id": a.ctx.get("deal"), "steps": a.steps,
           "total_steps": len(a.steps), "passed_steps": sum(s["passed"] for s in a.steps),
           "total_checks": sum(len(s["checks"]) for s in a.steps),
           "passed_checks": sum(c["passed"] for s in a.steps for c in s["checks"])}
    for s in res["steps"]:
        s.pop("trace", None) if s["passed"] else None
    (out / "acceptance_india_results.json").write_text(json.dumps(res, indent=1, default=str))
    (out / "acceptance_india_results.md").write_text(render(res))
    print(f"{res['passed_steps']}/{res['total_steps']} steps, {res['passed_checks']}/{res['total_checks']} checks. "
          f"Deal {res['deal_id']}.")
    return 0 if res["passed_steps"] == res["total_steps"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
