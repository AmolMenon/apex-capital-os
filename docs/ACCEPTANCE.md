# Stage 6: end-to-end acceptance test (synthetic consumer-company case)

**Date:** 2026-12-08.

**Case:** Brightleaf Oat Co., a fictional oat-snack brand. The data room is `backend/tests/support/synthetic_dataroom.py`:
- pitch deck;
- financial workbook;
- founder bios;
- customer research.

**Conditions:**
- a fresh local instance (`scripts/apex_local.sh`, native PostgreSQL);
- `APP_ENV=development`;
- local mock worker, with `APEX_LLM_MODE=test`, so there is no model call;
- mock Apify transport;
- no Apify credential in the instance.

There was no live AI, no live collection and no paid call.

**Reproduce:**

```bash
cd backend
python -m scripts.acceptance_e2e --api http://127.0.0.1:8000 --out ../docs/acceptance --raw <dir> --session <file>
```

Keep `--raw` and `--session` outside the repository. Then run the UI review from `frontend/`:

```bash
ACCEPTANCE_SESSION=<file> ACCEPTANCE_SHOTS=<dir> npx playwright test e2e/acceptance.spec.ts --trace off
```

**Outputs** are in `docs/acceptance/`:
- `acceptance_results.{md,json}`: every check, with what was expected and what was observed;
- the IC report: `ic_report.{pdf,docx,md}`;
- the Consumer Intelligence Report: `consumer_intelligence_report.{pdf,docx,md}`;
- `screens/`: 12 screenshots from the UI review.

## Result

**Steps 1–9 (API): 9 of 9 pass, 64 of 64 checks. Step 10 (UI review): passes.** (Re-run after M4, 2026-12-08.)

At Stage 6, step 3 failed 3 checks, all caused by F1. Since M1 the analyst attests the GST treatment in step 3, so
the step now checks both the hold-back before attestation and the computed metrics after it. The outputs in
`docs/acceptance/` are from the re-run. Because CM1–CM3 are now computed, the IC report also carries an engine
red-team point (contribution after marketing is negative in FY2025). Since M2, step 4 also checks that the
diligence memo's revenue growth equals the Financials tab's and is computed from the same ledger facts. Since M3,
steps 7 and 9 check that the analyst's market model closes the "independent market source" gap (F9).

| # | Step | Result | What was checked |
|---|---|---|---|
| 1 | Create a deal | PASS | Deal created by an Analyst and readable by them |
| 2 | Upload documents | PASS | 4 documents, each with its provenance (presentation, record, company narrative); all processed to `ready` by the worker |
| 3 | Extract and reconstruct financials | PASS (14/14; 9/12 at Stage 6) | Revenue, COGS, gross profit, active and repeat customers were extracted with exact values and cell references (`P&L!C2` = 3,600,000). The repeat rate was recomputed as 31%, against the deck's 45%. Runway is `unavailable` ("no monthly cash flow data"), not invented. Revenue is first held back as `incomplete` (tax treatment unknown). After the analyst's attestation and re-ingestion it is `normalised` and flagged `TAX_ATTESTED`; growth is 1.40 and CM1 FY2025 is 1,620,000. At Stage 6 this step failed here, as there was no way to attest. |
| 4 | Build the evidence register | PASS | First ten-stage diligence run; 10 of 10 stages completed; 115 classified statements. Contradictions recorded: revenue 4.2M vs 3.6M, repeat rate 45% vs 17,980/58,000, SAM $6.5B vs third-party $5.1B. The cash balance is recorded as a gap. |
| 5 | Market and competitor diligence | PASS | Bottom-up TAM of 100,800,000 from sourced drivers, with every input's source shown. The deck's SAM is shown as 161x the bottom-up SAM and flagged as unsupported. The competitor register works. |
| 6 | Consumer intelligence | PASS | A live run is refused (`blocked_config`). The mock run succeeded: 70 retrieved, 41 duplicates, 60 accepted. Coverage: 6 collected, 1 inaccessible, 1 not supported. Brand sentiment excludes competitor-listing reviews. The report is labelled synthetic. PDF, DOCX and Markdown were exported. |
| 7 | Thesis and counter-thesis | PASS | Second diligence run, after the market and consumer evidence. Thesis points; 13 red-team objections in memo section 11: 2 have a response (1 accepted, 1 left open with an *Unverified* answer), and the other 11 are shown as open. The recommendation is *Further diligence*: drafted as *Invest*, then capped by the decision gates (cash missing, 7 high-severity issues). The consumer evidence is used in memo section 9a. |
| 8 | Risk register and diligence questions | PASS | The rule suggestion ("claimed market size not supported") was adopted. An analyst risk was added (single co-packer). The diligence risk register (memo section 10) includes the co-packer risk. Open questions and information requests are in memo section 12. |
| 9 | Final IC report, PDF and DOCX | PASS | Evidence-only report, `complete`. The recommendation follows the gates. The IC pack includes consumer evidence. The PDF and DOCX are valid, and each states the revenue contradiction, the synthetic label and the missing cash balance, and has every section heading. |
| 10 | Analyst-interface review | PASS | Logged in as the same Analyst and opened every tab: Overview, Profile & team, Data room, Financials, Model inputs, Market, Risks, Evidence, Diligence & IC report, the consumer panel and the IC report panel. Each shows what the API produced. Submit for review works. Approve is refused for an Analyst ("Only a Partner or Admin"). |

## Failures and defects found

| ID | Severity | Finding | Fixed? |
|---|---|---|---|
| **F1** | **High** | **Revenue with unstated GST treatment blocks the financial analysis, and the analyst cannot unblock it.** The workbook's "Revenue (USD)" does not say whether GST is included, so ingestion marks both revenue facts `incomplete` (`TAX_TREATMENT_UNKNOWN`). The financial-analysis engine then reports revenue growth, CM1–CM3, AOV and the gross-to-net bridge as `unavailable`. The normalisation policy and the label mappings cannot state the treatment. The only workaround is re-uploading a relabelled workbook, which alters the evidence. Meanwhile the diligence workflow computes a 45% gross margin and 140% growth from the same figures through its own metric path. So the Financials tab and the memo disagree about what can be computed. | **Yes (M1).** An Analyst (not a Viewer) attests per document, with a reason, that revenue is net of GST. It is a new normalisation-policy version, applied at re-ingestion, and withdrawable. Only `excl_gst` can be attested. Tests: `test_finance_tax_attestation.py` (6), `e2e/gst_attestation.spec.ts`. |
| **F2** | **High (safety)** | **The local launcher accepted `APIFY_AUTH_MODE=proxy`.** The mock worker and preflight refused Apify tokens but not proxy mode, which is also a credential path. In this container the variable was inherited from the environment, so the first acceptance run's instance reported "Apify token configured: true" (proxy mode). **No live call was made:** the only live request was refused with `SPEND_NOT_CONFIRMED` (HTTP 422, 10 ms, no run created, no Apify traffic in the logs). | **Yes.** `local_mock_worker.py` and `apex_local.sh preflight` now refuse proxy mode, with a new test. The instance was restarted without it, and the reported acceptance run used no Apify credential path. |
| F3 | Medium | The deal stays at status **Framing** after diligence, a complete IC report and submission for review. The pipeline status does not follow the workflow. | Yes (M4: the stage follows diligence start, IC submission and the recorded IC decision; forward only; logged) |
| F4 | Medium | **Financials tab:** an `unavailable` metric does not show why. The reason (for example "net revenue is not available for FY2025") is only in the provenance view. | **Yes (M1):** shown under the metric |
| F5 | Low | The diligence panel shows the memo as raw Markdown (`**Recommendation:**`). The IC report panel and the exports render correctly. | Yes (M4: one shared renderer for the memo and IC sections; builds elements, no HTML injection) |
| F6 | Low | **Consumer panel defaults.** It defaults to "Live Apify collection" even when no credential is configured; the live run is then refused (`blocked_config`). A mock run shows "Spend: 0.23 / cap 2.00 USD": the spend is simulated, and is not counted against the live budgets. | No |
| F7 | Low | In test mode, diligence stages show the configured model's name (`anthropic/claude-sonnet-5-5`) although a scripted test provider ran. The red-team stage shows `…-test`. The labels should say "test provider". | No |
| F9 | Medium | **The analyst's market model does not close the diligence market gap.** The sourced bottom-up TAM (100,800,000, third-party drivers) appears in the IC report as an analyst calculation. The same report still lists "market size from a source other than management" as unavailable (E20, Q7), and red-team objections O11–O13 say the TAM and SAM have no independent source. The diligence workflow does not read the Market tab's model; only the IC report pack does. | **Yes (M3):** the model is frozen with each run; the gap and Q7 are gone; the red team compares the deck's TAM/SAM with the bottom-up |
| F8 | Low | The workbook's "Orders" row is unmapped, so AOV is unavailable. The analyst can map it with a label mapping. This is working as designed, but it was not done in this run. | n/a |

**Script errors I made and corrected, not app defects:**
- wrong response shapes for facts, analysis and market sizing;
- an invalid risk category;
- an "evidence-pack publish" endpoint that does not exist.

The consumer evidence reaches the memo and the IC pack through the deal's linked consumer company. The UI spec's
"Submit for review" check also accepts an already-submitted report, so it can be re-run.

## Limitations of this acceptance test

- **Synthetic only.** One fictional company, with defects planted by design. It shows that the workflow runs and
  catches those defects. It says nothing about accuracy on real data rooms; see `docs/REAL_DEAL_VALIDATION.md`.
- **No live model.** Every stage ran on the scripted test provider. The quality of real-model output is not tested
  here; see `docs/AI_EVALUATION.md`.
- **No live collection.** All consumer evidence is mock and labelled synthetic. The live path is prepared and
  approval-gated (`docs/LIVE_COLLECTION_TEST_PLAN.md`).
- **Order of steps 4 and 7.** The evidence register is built by the diligence run, not at upload: before the first
  run the register is empty. So step 4 runs diligence once over the data room, and step 7 runs it again after the
  market and consumer evidence. This is how the app works, and an analyst must know to re-run diligence.
- **Partner approval** was not exercised: only the Analyst's refusal was. The IC tests cover the Partner path.
- **Screenshots** show the visible viewport of each tab. The workspace scrolls inside its own container, so
  full-page capture shows only the top.
