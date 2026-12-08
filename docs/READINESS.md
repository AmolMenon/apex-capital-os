# Production readiness assessment (sprint stages 1–4)

**Date:** 2026-12-08.
**Branch:** `claude/loving-albattani-irozvd`. Local commits only: not pushed, merged or deployed.

**Conditions of this assessment:**
- synthetic data only;
- no live model call, no Apify collection and no paid external call;
- tested in a Linux container with PostgreSQL 16.

## Verdict

The platform is **ready for supervised local use on real deals by an analyst, with the IC report in evidence-only
mode**. It is **not yet ready for unsupervised use of LLM-written IC sections**: the semantic support of citations
is not checked automatically (see limitations), and no live model has been evaluated. Stages 5 (consumer
intelligence validation) and 6 (end-to-end acceptance) have not been started.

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
| Consumer intelligence (live) | not validated in this sprint | Stage 5, pending |
| End-to-end acceptance | not run | Stage 6, pending |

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
- **Not started:** stages 5 and 6.

## Approvals still needed

- **Push:** pushing the local commits to `claude/loving-albattani-irozvd`.
- **Live model evaluation:** any live LLM evaluation, including what data may be sent to which provider.
- **Live collection:** any live Apify collection for Stage 5, within the existing spending limits.
