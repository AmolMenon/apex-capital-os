# Specialists (M6)

Five specialists turn a diligence run into role-specific reports. Each report has a versioned schema, citations that
resolve to stored data-room segments, a confidence grade with its reason on every item, a build log and review points
an analyst must resolve, accept or reopen with a reason. Code: `backend/specialists/`,
`backend/agent_runtime/agents/specialists.py`, routes in `backend/routes/v2_diligence.py`. UI: the deal's
**Diligence & IC report** tab, panel *Specialist reports*. Tests: `backend/tests/test_specialists.py`,
`backend/tests/migrations/test_w9_specialist_review_actions_migration.py`, `frontend/e2e/specialists.spec.ts`.

All validation uses the **scripted test model and synthetic data**. No live model call has been made.

## The five specialists

| Specialist | Built from | Produces |
|---|---|---|
| Deal | stages `intake`, `founders` | company profile, people (with citations), deal-level findings and gaps |
| Financial | `business_model`, `commercial`, `financial` | figures by source class, computed metrics, contradictions between sources, critical gaps (for example cash) |
| Market Intelligence | `market`, `competition` | market sizes (third-party vs management), competitors, contradictions |
| Consumer Intelligence | the deal's consumer-intelligence snapshot | the analysed sample, consumer risk signals with their quotes, coverage gaps |
| Investment Analyst | `risks`, `red_team`, `memo` **and the other four reports** | inputs synthesised, risks, objections, the recommendation |

A report is built from the run's **validated, checkpointed stage outputs**: specialists never re-read raw documents
or call a model themselves, so a report cannot contain anything the stage validation removed. A stage that is
missing makes the report `partial` and raises a `stage_missing` point; the consumer report is `unavailable` when no
consumer evidence is linked to the deal.

## Confidence grades

| Grade | When |
|---|---|
| high | a statement quoted from the data room with no validation issue; a figure from a company record |
| medium | cited with issues; a third-party figure; an analyst inference resting on cited evidence |
| low | anything self-reported by the company (always, whatever the citation); public consumer content; a statement without support |
| none | information not in the data room |

A computed metric is never graded above its weakest input. Each report's overall grade is the mean of its graded
items, capped at **medium** while a critical review point exists.

## Review points

Raised by fixed rules, most severe first:

- **critical:** `critical_gap`, `stage_missing`, inherited critical points;
- **high:** `contradiction`, `unextracted_evidence`, `unmitigated_risk`, `open_objection`, `no_consumer_evidence`,
  `consumer_sample_small`, `specialist_incomplete`, `recommendation_capped`;
- **medium:** `management_market_size`, `unverified_statement`, `material_low_confidence`,
  `validation_removed_output`, `consumer_signal_uncited`.

Each point has a stable key (`rule:item ids`), so actions survive a rebuild of the same run. Actions are
`resolved`, `accepted` (a known risk the IC takes) and `reopened`. Each needs a reason of at least 5 characters, and
each is stored append-only in `specialist_review_actions` and recorded in the run's audit trail. Repeating the
current state returns 409 `NO_CHANGE`.

The Investment Analyst inherits every open critical point of the other four. An inherited point follows its source:
it is resolved where it was raised (409 `INHERITED_POINT` otherwise), and resolving it there clears it from the
synthesis. The recommendation is capped by the rules ("further diligence" while critical points are open) and a
`recommendation_capped` point is raised when the model proposed more.

## API

- `GET /api/v2/diligence-runs/{run}/specialists`: summaries (status, overall grade, counts, open and critical points).
- `GET /api/v2/diligence-runs/{run}/specialists/{key}`: the full report (`specialist-report/1`).
- `POST /api/v2/diligence-runs/{run}/specialists/{key}/review-points?point=<key>` with `{action, reason}`: 201 with the
  updated report.

## Standalone agents and the bounded loop

Each specialist is also an agent job (`specialist_deal`, `specialist_financial`, `specialist_market`,
`specialist_consumer`, `specialist_investment`). The first three can run standalone, from the data room alone; the
consumer and investment specialists need a `run_id`.

Every agent has a tool-call cap (`max_tool_calls`: 500 by default, 400 for specialists). Over the cap the job records
`step_limit_reached` and fails with `STEP_LIMIT`. That failure is not retryable, and the checkpoints already written
are kept. Every tool call is logged as a `tool_called` event with the tool, call number, outcome, duration and the
**names** of its arguments, never their values.

## Not done here

- No live model has produced a specialist report; the model's part (stage drafts) is still validated by the existing
  stage validators. Live-model readiness is M8.
- Claim-to-evidence checks are textual (the quote must occur in the cited segment); semantic checks for negation,
  paraphrase and misleading citations are M7.
