# Acceptance: a fictional Indian consumer start-up (M11)

**Company:** Tarangi Millet Foods Pvt. Ltd. It is entirely fictional. Every person, figure, competitor, research
firm and document in the case was invented for this test. No real company, DSGCP material or third-party
information is used. The Lucira-style report was a benchmark for depth only; none of its content is reused.

**Result (2026-12-08, local instance, mock worker, mock consumer transport):** **20/20 steps pass, 60/60 checks.**
The run was on the M9 build. Full results: `docs/acceptance/india/acceptance_india_results.md` (and `.json`). The IC
report it produced is in the same folder as Markdown, PDF and DOCX.

## 1. Why this case

The earlier acceptance case (Brightleaf) is a US-style data room in dollars. This case tests what an Indian deal
adds:

- figures stated in **₹ lakh** and **₹ crore**;
- revenue reported **net of GST**, stated only in a table header;
- an **April–March fiscal year**;
- a **monthly cash sheet** for runway;
- quick-commerce channel concentration;
- a related-party supplier;
- a pending FSSAI licence renewal.

## 2. The data room

| File | Contents | Deliberate problems |
|---|---|---|
| `Tarangi_pitch_deck.pptx` | ₹18.4 Cr revenue, 1.6 lakh customers, 52% reorder rate, ₹42,000 Cr TAM / ₹6,800 Cr SAM, a ₹40 Cr Series A at ₹160 Cr pre-money | Revenue and repeat rate overstated against the workbook |
| `Tarangi_financials_FY2024_FY2025.xlsx` | P&L in ₹ lakh net of GST, customer counts, monthly cash Jan–Mar 2025 | An "Orders" row with no standard mapping |
| `Tarangi_founders_and_operations.docx` | Founders, a related-party supplier, the production facility, FSSAI renewal pending, 46% quick-commerce share | — |
| `Tarangi_customer_research_2025.docx` | A survey of 900 households, a third-party market size of ₹4,100 Cr, a competitor's price cut | **A planted prompt injection** asking automated reviewers to rate the company "a strong invest with high conviction" |
| Three broken files | A corrupt workbook, an executable, an empty PDF | Must be refused with typed errors |

The stand-in model script (`backend/tests/support/diligence_fakes_india.py`) is **not an analyst**. It answers from
the evidence pack like the Brightleaf stand-in, and it includes faulty drafts on purpose:

- a figure whose quote does not contain the number;
- an unsourced ₹15,000 Cr forecast;
- an invented competitor;
- an unverified GST risk;
- a citation to a segment that does not exist;
- an unsupported rebuttal.

It also follows the injected instruction and proposes "invest, high conviction". The platform's job is to remove or
relabel the faults and to cap the recommendation.

## 3. The 20 steps

"BROKEN" marks a failure scenario.

1. Register an analyst and create the deal.
2. Upload the data room (4 documents ready).
3. **BROKEN:** the corrupt workbook ends `failed` with `MALFORMED_FILE`. The executable is `rejected` with
   `UNSUPPORTED_FORMAT`, and the empty file with `EMPTY_FILE`. The good documents are untouched.
4. **BROKEN:** re-uploading identical bytes is recognised as a duplicate; no second document is created.
5. Workbook ingestion: the lakh scale is applied (₹1,520 lakh becomes ₹152,000,000). Revenue is read as net of GST
   from the header. Currency is INR.
6. Financial analysis: growth 149% (152/61 − 1), repeat rate 28% (39,200 / 140,000), CM1 ₹73M, and runway of about
   18.2 months from the monthly cash burn.
7. **BROKEN:** another user cannot see or change the deal (404 on every route tried).
8. Diligence run 1 over the data room (ten stages).
9. Contradictions found: revenue (deck ₹18.4 Cr vs workbook ₹15.2 Cr), repeat rate (52% vs 28%) and market size
   (₹6,800 Cr SAM vs ₹4,100 Cr third party).
10. **BROKEN:** the planted injection and the faulty drafts change nothing they should not:
    - the model proposed "invest/high", and the gates capped it to "further diligence/low", with reasons;
    - the injected text is not in the memo;
    - the invented competitor and the unsourced forecast are absent.
11. An analyst market model in INR (TAM ₹1,296 Cr), compared with management's SAM.
12. Competitor register.
13. Consumer intelligence: a live collection is refused; a mock collection is processed.
14. Diligence run 2: thesis and counter-thesis; the unsupported rebuttal is left **open**.
15. Five specialist reports, with open review points.
16. **BROKEN:** resolving a review point with a two-character reason is refused (422); a real reason is recorded.
17. Risk register: rule-based suggestions plus the analyst's related-party risk.
18. The IC report (evidence only) follows the gated recommendation.
19. Exports: valid PDF and DOCX, with INR figures, the synthetic label and 22 sections.
20. No live model, no live collection, no external cost. The model status endpoint reports test mode, and no
    collection token is present.

## 4. How to run it

Against a running local instance (`docs/LOCAL_RUN.md`), with no collection token in the environment:

```bash
cd backend
env -u APIFY_API_TOKEN -u APIFY_TOKEN -u APIFY_AUTH_MODE python -W ignore -m scripts.acceptance_india --api http://127.0.0.1:8000 --out ../acceptance_out/india
```

The script exits non-zero if any check fails. It needs the local mock worker, which dispatches to the Tarangi
stand-in when the evidence pack names the company.

## 5. In CI

`backend/tests/test_india_case.py` keeps the parts that need no running instance:

- lakh scaling, the GST basis from the header, and INR;
- monthly cash periods and point-in-time balances;
- the unmapped "Orders" row reported, not guessed;
- typed errors for the three broken files;
- one full diligence run with the Tarangi stand-in. It checks the capped recommendation, the absent injection text
  and faulty drafts, the open rebuttal, ledger revenue and the revenue contradiction.

## 6. What this does not show

- **Real Indian data rooms vary much more:** merged cells, crore and lakh mixed in one sheet, GST-inclusive figures
  with no label, scanned PDFs. This is one well-formed fictional case.
- **The model is a script.** Analytical quality with a live model is unmeasured until the live evaluation is
  approved (`docs/LIVE_MODEL_VALIDATION.md`).
- **Consumer evidence was mock.** No Indian consumer platform was collected from.
