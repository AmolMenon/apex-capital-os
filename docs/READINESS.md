> **Superseded** by `docs/FINAL_READINESS_REPORT.md` (2026-12-08). Kept for history.

# Production readiness assessment (sprint stages 1–6)

**Date:** 2026-12-08.
**Branch:** `claude/loving-albattani-irozvd`. Stages 1–4 are pushed (`4e6a2ad`). Stages 5 and 6 are local commits only:
not pushed, merged or deployed.

**Conditions of this assessment:**
- synthetic data only;
- no live model call, no Apify collection and no paid external call;
- tested in a Linux container with PostgreSQL 16.

## Verdict

The platform is **ready for supervised local use on real deals by an analyst, with the IC report in evidence-only
mode**. Blocker B1 (revenue with unstated GST treatment) was resolved in M1 by a versioned analyst attestation.

It is **not yet ready** for:
- **unsupervised use of LLM-written IC sections.** The semantic support of citations is not checked automatically
  (see limitations), and no live model has been evaluated.
- **live consumer collection.** The pipeline is validated against the mock transport only. One small, approval-gated
  live test is prepared but not run.

The end-to-end acceptance case passes 10 of 10 steps since M1 (9 of 10 at Stage 6; the failing step was B1).

## Status by area

| Area | State | Evidence |
|---|---|---|
| Local run (setup, migrate, preflight, start, stop) | works from a fresh copy | `docs/LOCAL_RUN.md`; fresh instance migrated to `s5f6a7b8c9d0` |
| Real-deal validation framework | built and dry-run on synthetic data | `docs/REAL_DEAL_VALIDATION.md` |
| Profile & team, Evidence explorer, Model inputs screens | built and browser-tested | `docs/ANALYST_SCREENS.md`, `frontend/e2e/deal-screens.spec.ts` |
| Evidence correction | text and value are kept aligned; the original version and audit trail are kept | `test_analyst_correction_keeps_the_original`, `test_evidence_numbers.py`, e2e |
| Scenario funding requirement | definition v2: reported only when the scenario breaks even; otherwise unavailable, with a labelled lower bound | `test_fin_engine_reference.py`, e2e |
| Saved-model assumption order | kept as entered (additive migration `s5f6a7b8c9d0`) | `test_fin_engine_api.py`, `test_s5_…migration.py`, e2e |
| IC report AI path (mock providers) | 31/32 evaluation cases pass; 1 known limitation | `docs/AI_EVALUATION.md`, `docs/evaluation/ic_ai_eval.md` |
| Consumer intelligence pipeline (mock transport) | 36/38 validation cases pass, 2 known limitations; 7 defects fixed | `docs/CONSUMER_VALIDATION.md`, `docs/evaluation/ci_validation.md` |
| Consumer intelligence (live) | **not validated**; a 10-record, 0.05 USD Reddit test is prepared, approval-gated, not run | `docs/LIVE_COLLECTION_TEST_PLAN.md` |
| End-to-end acceptance (synthetic case, API and UI) | 10/10 steps pass; 64/64 API checks (M4); UI review passes |
| Evidence as source of truth (M3) | third-party uploads are their own source class; analyst market models reach diligence and the completeness engine (F9); eighth evidence class `assumption`; figures an analyst rejects are not used by the next run | `test_diligence_m3_evidence.py`; acceptance steps 7, 9 |
| One calculation path (M2) | diligence takes revenue, costs and customers from the normalised finance facts, frozen per run; the memo and the Financials tab agree; held-back facts are held back in both | `test_diligence_ledger.py`; acceptance step 4 | `docs/ACCEPTANCE.md`, `docs/acceptance/` |
| Financial-analysis tab | revenue with unstated GST treatment is held back until an analyst attests it is net of GST (M1); unavailable metrics show their reason | `docs/ACCEPTANCE.md` F1, F4; `test_finance_tax_attestation.py`; `e2e/gst_attestation.spec.ts` |
| Local safety guard | now also refuses `APIFY_AUTH_MODE=proxy` | `test_local_mock_worker.py` |

## Test results (exact)

| Run | Result |
|---|---|
| Backend suite at committed HEAD `65bc7ef` (clean worktree, before this pass) | 1409 passed, 7 skipped, 0 failed (19 min 31 s) |
| Backend suite on the working tree, first run | 1426 passed, **9 failed**. All 9 failures were in `tests/migrations/test_migration_classification.py`: the new migration lacked the required `classification` module attribute. Fixed. |
| Backend suite on the working tree, after the fix | **1435 passed, 0 failed, 0 skipped** (19 min 0 s). The 19 extra tests are the new tests from this pass. |
| IC report and risk-register tests, plus the AI evaluation (`test_ic_reports.py`, `test_risk_register_ic_review.py`, `test_ic_ai_eval.py`) | 19 passed; two evaluation runs identical case by case |
| Playwright against a freshly migrated local instance | 3 passed, 1 failed (see below) |
| Frontend `tsc --noEmit`, `eslint`, `next build` | clean, clean, build succeeded |

**Why the skips differ between runs.** The 7 skips in the clean-worktree run are the live-evidence tests in
`test_ci_evidence_registry.py`. They read a local, gitignored evidence file, which a clean worktree does not have.
In the main checkout the file is present, so they run and pass; they only read the file.

**Playwright detail:**
- `deal-screens.spec.ts`, `workspace.spec.ts` and the "dashboard requires authentication" test in
  `smoke.spec.ts` passed.
- The first `smoke.spec.ts` test failed waiting for "Extracted N claims". It needs CI/test mode, where claim
  extraction runs synchronously. The local instance runs extraction in the background worker. This is known, and
  is unchanged by this pass. The test passes in CI.

## Fixed in this pass

1. **Evidence correction could leave the text stating the old value.** The server now refuses such a correction
   (422 `TEXT_VALUE_MISMATCH`), and the UI warns and offers to replace the number. The original version and the
   audit events are kept.
2. **Misleading bear-case funding requirement.** The old formula added the full buffer whenever cash dipped,
   ignored the depth of the trough, and gave a figure even when a scenario never broke even. Definition v2 is
   documented in `docs/ANALYST_SCREENS.md`.
   - One reference test expectation was changed deliberately. It had encoded the old, wrong definition
     (buffer only). It now expects buffer minus trough, and three new checks were added.
3. **Assumption order on reopening a saved model.** Entered order is now stored in a plain JSON column and shown
   on reopening.
4. **IC report AI path.** The evaluation found 10 failing cases on first run (22/32). Seven defects were fixed in
   `reports/ic/compose.py`:
   - a structure crash;
   - malformed blocks being kept;
   - overclaimed classifications;
   - recommendation prose contradicting the rules, including prose induced by a prompt injection;
   - contradictions omitted by the model;
   - one-sided contested figures;
   - unchecked scaled numbers.

   Five harness errors were also corrected; see `docs/AI_EVALUATION.md`.
5. **Migration lint failure** found by the full suite (above).

## Unresolved limitations

- **Citation semantics (evaluation case C4):** a real, same-section citation that does not support a non-numerical
  claim is not detected. Analyst review at IC remains the control.
- **Recommendation guard:** it matches explicit phrasings only. Paraphrases are not caught, and negated phrasings
  are also removed (the conservative choice). The recommendation label itself is always rules-based.
- **Text/value check:** it recognises common written forms only. Numbers in words, or rounded restatements, are
  not recognised.
- **Funding requirement:** undefined for scenarios that do not break even within the horizon, by design.
- **Old saved models:** models saved before `s5f6a7b8c9d0` reopen in database key order until saved again.
- **No live evaluation:** no live model has been evaluated. Mock tests measure how the platform handles bad output,
  not how often a real model produces it.
- **Smoke test:** the first smoke test needs CI/test mode and does not run against a local worker-mode instance.
- **Not built:** Portfolio and Memory, removed from the navigation (see `docs/ANALYST_SCREENS.md`).
- **Consumer intelligence:** sarcasm, cue-less complaints, negation reaching across a comma, and earlier items
  keeping their old duplicate hash; see `docs/CONSUMER_VALIDATION.md`.
- **Acceptance findings F3–F9** (UI and consistency issues); see `docs/ACCEPTANCE.md`.

## Stage 5 and 6 test results (exact)

| Run | Result |
|---|---|
| Stage 5 validation harness (`tests/test_ci_validation.py`) | 36/38 pass (2 known limitations); 29/38 on the code before the fixes |
| Existing consumer-intelligence tests, plus IC report and diligence tests, after the Stage 5 fixes | 238 CI tests pass; 527 in the affected areas |
| Stage 6 acceptance, API (`backend/scripts/acceptance_e2e.py`) | 8/9 steps, 53/56 checks at Stage 6 (the 3 failures were all B1); **9/9, 58/58 after M1** |
| Stage 6 acceptance, UI (`frontend/e2e/acceptance.spec.ts`) | passed |
| `test_local_mock_worker.py`, `test_ci_validation.py`, `test_apify_auth_modes.py` after the guard fix | 32 passed |
| Production boundary guard; `tsc --noEmit`; `eslint` on the new spec | clean |

The full backend suite was **not** re-run after Stages 5 and 6. Stage 6 changed no application code. Stage 5's
changes were covered by the 527 related tests.

## Remaining blockers, in priority order

1. ~~**B1 (high): stating the GST treatment of revenue.**~~ **Resolved in M1.** An Analyst attests, per workbook
   and with a reason, that revenue is stated net of GST; the attestation is a policy version, applies at
   re-ingestion, flags the facts `TAX_ATTESTED` and can be withdrawn. Revenue stated *including* GST cannot be
   attested (its correct handling is part of M2). Since M2 the diligence memo uses the same facts. Net revenue stated *including* GST is held back
   (`NET_REVENUE_INCLUDES_GST`), never converted with a guessed rate.
2. **B2 (high): live model evaluation.** No live model has been evaluated. This needs approval, including what
   deal data may go to which provider.
3. **B3 (high): live consumer collection.** Never run live through the governed pipeline (one live Reddit Actor
   run, 7 records, was made by script outside it on 2026-12-06). The prepared Reddit test needs approval, a
   credential in the operator's shell and a filled approval file. Every other Actor still needs a pricing review.
4. ~~**B4 (medium): the market model does not feed diligence.**~~ **Resolved in M3.** The analyst's sourced market model does not close
   the diligence "independent market source" gap, so the IC report contradicts itself (F9).
5. **B5 (medium): citation semantics.** Unsupported non-numerical citations are not detected (evaluation case C4).
   Analyst review is the control.
6. ~~**B6 (medium): workflow status and explanations.**~~ **Resolved.** The deal stage follows the workflow (F3, M4);
   unavailable metrics show their reason (F4, M1).
7. **B7 (low): UI polish.** (The raw-Markdown memo, F5, was fixed in M4.) The consumer panel defaults to live mode, and
   simulated spend is shown (F6); test-provider stages show production model names (F7).
8. **B8 (low): real-deal validation.** The framework is built but has not been run on a real data room. That
   needs the deal owner's approval to use real data.

## Approvals still needed

- **Push:** pushing the Stage 5 and Stage 6 commits to `claude/loving-albattani-irozvd`.
- **Live model evaluation:** any live LLM evaluation, including what data may be sent to which provider.
- **Live collection:** the prepared Reddit test (`docs/LIVE_COLLECTION_TEST_PLAN.md`), or any other live Apify run.
- **Real data:** running the real-deal validation framework on a real data room.
