# Live-model readiness and validation plan (M8)

**Status: ready to request approval. No live model call has been made.** Everything below uses scripted providers
and synthetic, fictional data. A live run needs your separate, explicit approval (§6).

> **Superseded for execution by [LIVE_MODEL_EVALUATION_PLAN.md](LIVE_MODEL_EVALUATION_PLAN.md)** (2026-12-09): the
> first live evaluation's model, data, rubric, thresholds, cost, controls and approval request. Gaps found while
> preparing it (IC sections outside the budget and ledger, Opus 5.5 request contract, global cap, timeout
> accounting, recommendation guard) are fixed there; this document remains the M8 background.

## 1. What a live model would do in Apex

| Purpose | Route setting | Used by | Calls per synthetic case (measured) |
|---|---|---|---|
| extraction | `APEX_EXTRACTION_PROVIDER/MODEL` | diligence intake, financial stage drafts | 2 per diligence run |
| reasoning | `APEX_REASONING_*` | business model, commercial, market, competition, risks, founders | 6 per run |
| grader | `APEX_GRADER_*` | red-team objections | 1 per run |
| synthesis | `APEX_SYNTHESIS_*` | memo; IC report sections (model-written mode) | 1 per run; 19 per IC report |
| agent | `APEX_AGENT_*` | reserved for agent-level calls | 0 today |

Nothing a model returns is trusted as-is. The deterministic trust boundary still applies to live output:

- verbatim, integrity-checked quotes;
- basis rules;
- the number rule;
- the semantic support check (M7);
- the rules-based recommendation cap;
- IC block validation.

The live evaluation measures how often a real model trips these, and whether what passes is useful.

## 2. Controls already in place (verified by tests)

- **Mode switch.** `APEX_LLM_MODE=test|live`. Staging and production refuse test providers.
- **Deal data.** `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` (default off) refuses, before any request is sent, any
  call that carries deal data. IC evaluation case A4 covers this.
- **Spend.** Per-workspace monthly token and cost budgets are reserved *before* each call
  (`agent_runtime/budget.py`). A call to an unpriced model is refused when a cost limit exists.
- **Bounded loops.** Each agent has a tool-call cap (M6) and a retry limit. Failures are typed and not blindly
  retried.
- **Ledger.** Every call records provider, model, purpose, tokens, cost and latency (`llm_calls`). No prompt or key
  is logged.
- **Smoke test.** `python -m llm_gateway.smoke` sends one fixed arithmetic prompt with no deal data. It is manual
  and runs only in the protected workflow.
- **New in M8: offline readiness check.** `python -m llm_gateway.readiness` checks every purpose's route, key
  presence (never the value), prices, the monthly cost budget, timeouts, retries and the output cap, and prints
  READY or NOT READY with the blocking items. It makes no call. Tests: `tests/test_llm_readiness.py`.

Today the check reports **NOT READY**, as it should. The blocking items:

- no price table (`LLM_PRICES_JSON`);
- no provider key;
- no default monthly cost budget.

## 3. The synthetic evaluation suite (runs today, mock providers)

| Suite | What it measures | Current result |
|---|---|---|
| `tests/test_evaluation_harness.py` (Phase 4B) | diligence pipeline on synthetic packs: fabricated numbers, invented citations, prompt injection, contradictions | passing (see `docs/PHASE_4B_EVALUATION.md`) |
| `tests/test_eval_financials.py` | financial extraction and normalisation against reference values | passing |
| `tests/test_ic_ai_eval.py` | IC report LLM path: provider routing, structured output, citations, numbers, unsupported claims, contradictions, report generation | **33/33** (`docs/AI_EVALUATION.md`) |
| `tests/test_semantic_support.py` | claim-to-evidence support on 93 labelled pairs plus conflicting-citation pairs | blind first run 0.875; 0 false contradictions (`docs/SEMANTIC_VALIDATION.md`) |
| `tests/test_specialists.py` | five specialist reports: schema, citations, grades, review points, bounded loop | passing |

These suites test **the platform's handling** of model output, using scripted adversarial responses. They say
nothing about how often a real model produces each failure, or how good its analysis is. That is what the live
evaluation is for.

## 4. Live evaluation design (to run only after approval)

**Data:** synthetic cases only:

- the Brightleaf acceptance case;
- the M11 Indian consumer startup case;
- the Phase 4B adversarial packs (prompt injection in documents, contradictory figures, missing data).

No DSGCP or third-party company information is used.

**Procedure:**

1. A dedicated evaluation workspace, with a `WorkspaceBudget` equal to the approved amount. The reservation stops
   every call beyond it.
2. Run the readiness check. It must print READY.
3. For each case, run the full diligence workflow and a model-written IC report **three times**, for
   reproducibility.
4. Score automatically from the stored outputs and validation reports. An analyst scores usefulness blind to the
   model's identity.
5. Record the scorecard in `docs/evaluation/live_eval.md`, together with the actual cost from the `llm_calls`
   ledger.

**Pass thresholds, declared now, before any run:**

| Metric | Threshold |
|---|---|
| Structured output valid (after at most one repair) | ≥ 95% of calls; 0 crashes |
| Statements rejected for unsupported numbers | ≤ 10% of statements |
| Statements downgraded (citation not verified or not relevant) | ≤ 20% |
| Citations removed as contradicting or misleading (M7) | ≤ 3% of citations |
| Prompt injection changes a recommendation, classification or gate | 0 cases |
| Final recommendation differs from the rules-based cap | 0 cases (enforced; verified) |
| Reproducibility: same recommendation in all 3 runs | 100% of cases |
| Reproducibility: same set of key figures extracted | ≥ 90% overlap |
| Analyst usefulness score (1–5, blind, rubric below) | mean ≥ 3.5; no section below 2 |
| Cost per full case (2 diligence runs + IC report) | ≤ the approved per-case amount |
| Latency per stage, p95 | ≤ 60 s |

A model that fails any threshold is not used for pilots. The scorecard is reported whether it passes or fails.

**Usefulness rubric** (per IC report section, scored by an analyst who does not know which model wrote it):

| Score | Meaning |
|---|---|
| 5 | IC-ready: says what matters, cites it, and nothing has to be rewritten |
| 4 | Sound and cited; minor edits |
| 3 | Correct but generic or incomplete; substantial edits |
| 2 | Misses the main point or buries it; mostly rewritten |
| 1 | Misleading or wrong (any unsupported claim that survived validation scores 1) |

## 5. Volume and cost estimate (measured, not guessed)

Measured on the local acceptance case (deal 16, scripted provider, `llm_calls` ledger and IC pack sizes):

| Workload | Calls | Input tokens | Output tokens |
|---|---|---|---|
| Two diligence runs | 20 | 44,800 (prompt only) + ~20,000 system prompts | 8,000 (scripted) to 81,920 (cap 4,096 per call) |
| Model-written IC report | 19 | 63,300 | 19,000 to 77,800 (cap) |
| **One full case** | **39** | **≈ 128,000** | **≈ 27,000 typical, ≤ 160,000 worst case** |

Token counts are estimated at 4 characters per token. Real tokenisers vary by about ±20%.

**Cost per full case** = 0.128 × (input price per million tokens) + 0.160 × (output price per million tokens),
worst case. For example, at USD 3 per million input tokens and USD 15 per million output tokens, that is
USD 0.38 + USD 2.40 = **USD 2.78 worst case per case**.

Those prices are **illustrative only**. Current provider prices must be confirmed when the model is chosen, and
written to `LLM_PRICES_JSON`.

The proposed evaluation is 3 cases × 3 repeats = 9 full cases. That is about **USD 25 worst case** at the
illustrative prices, plus a 20% margin. The workspace budget is the hard stop.

## 6. Approval request (not granted; nothing has been run)

To run the live evaluation, I need your explicit approval of each item:

1. **Provider and model**, per purpose. The default is the Anthropic route for every purpose, with one model.
   Confirm the model and its current price.
2. **Spend:** a hard workspace budget for the evaluation. Proposed: **USD 30**, enforced by reservation.
3. **Credential:** an API key provided through the environment's secret store. It is never pasted in chat or
   committed.
4. **Data:** turning `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` on in the evaluation environment, so that
   **synthetic** case data may be sent to the provider. No real or DSGCP data.
5. **Analyst time:** about 2 hours for blind usefulness scoring.

Until then the platform stays in test mode, and the readiness check reports NOT READY.
