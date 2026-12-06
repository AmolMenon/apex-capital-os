# Phase 4: First complete diligence workflow (consumer vertical)

Status: implemented on branch `claude/cool-franklin-fot8zk-phase-2`. Not merged, not deployed. Synthetic data only.

## Workflow

`POST /api/v2/decisions/{id}/diligence-runs` creates a `diligence_runs` row and a `diligence_workflow` job in
one transaction. The job runs on the existing durable queue, so it inherits leases, crash recovery, retries,
cancellation, per-workspace budgets and the LLM ledger. The worker executes ten stages in order:

| # | Stage (`diligence_<id>` specialist) | Model purpose | Deterministic additions |
|---|---|---|---|
| 1 | `intake`: company profile | extraction | profile and round figures; playbook gaps |
| 2 | `business_model` | reasoning | channel-mix gap |
| 3 | `market` | reasoning | market sizes only from cited quotes; management vs third party |
| 4 | `competition` | reasoning | competitors only if named in a cited quote |
| 5 | `commercial` | reasoning | figures, metrics, figure conflicts |
| 6 | `financial` | extraction | figures, **all metrics computed in code**, conflicts, cash and burn gaps |
| 7 | `founders` | reasoning | people only if named in a cited quote |
| 8 | `risks` | reasoning | risks for every unresolved contradiction and critical gap |
| 9 | `red_team` | **grader** (a separately routable model) | objections to single-source facts, uncorroborated thesis claims, contradictions, critical gaps, management market sizes |
| 10 | `memo` | synthesis | the recommendation is capped by open issues; the memo itself is rendered by code |

**Durability and resume.** After each stage, its validated output is checkpointed to `diligence_stage_results`.
That table is insert-only: `UPDATE` and `DELETE` are revoked from `apex_app`, and a trigger also refuses updates.
A retried, recovered or resumed run (`POST /diligence-runs/{id}/resume`) skips the stages it has already completed.

**Standalone specialists.** Each specialist can also run as a standalone agent through `/api/v2/.../jobs`. It is
scoped to its own decision and, optionally, a run of that decision.

## Trust boundary (diligence/validate.py)

Model output is a draft. Nothing a model writes is stored until it passes these checks:

- **Citations.** A citation must reference a segment of the same decision whose integrity hash still verifies, and
  its quote must appear verbatim in that segment. Citations that fail are dropped.
- **Labels.**
  - `evidence` needs a verified quote from a data-room record. If the only support is a company presentation, the
    label becomes `management_claim`. With no verified quote at all, it becomes `unverified`.
  - `inference` needs cited evidence or ids of earlier validated items.
- **Numbers.** Every number in a statement must appear in its verified quotes, in the items it derives from, or
  among validated figures and computed metrics. Close roundings are accepted (two or three significant figures).
  Otherwise the statement is **rejected**. Years and small counts are exempt; percentages and amounts never are.
- **Structured items.** Figures are kept only if their value appears in the quote. Market sizes are kept only if
  the value appears in the quote; otherwise they are never estimated and become a gap. Competitors and people are
  kept only if their name appears in the quote.
- **Ids.** All ids are assigned by the platform. Objections and responses must target existing ids.
- **Rebuttals.** A rebuttal without support is downgraded to "open".

## Deterministic finance (diligence/financials.py)

All calculations use Decimal arithmetic with the formula recorded, and every input figure is traceable to a
cited quote. Metrics:
- gross margin, contribution margin, blended CAC, AOV, orders per customer, repeat rate, marketing/revenue;
- in-period gross-margin LTV, LTV/CAC, CAC payback (in orders);
- revenue growth, runway.

Rules:
- Data-room records take precedence over the pitch deck.
- Records that conflict block a metric rather than letting one figure be picked.
- A metric with missing inputs is reported as unavailable, never estimated.

## Playbooks

`backend/diligence/playbooks/consumer.json` defines, for each stage, the retrieval queries, instructions and
required information, plus the figure vocabulary, risk taxonomy and which sources count as presentations. A new
sector is a new JSON file with the same ten stages.

## Demonstration

`python -m tests.support.diligence_demo --out DIR` needs a throwaway database whose name ends in `_test`, set as
`TEST_DATABASE_URL`.

The model is a rule-based **test stand-in** behind the real gateway. It also emits deliberately faulty drafts, so
that the gates can be seen removing them. The demo therefore shows the platform's mechanics, not model judgement.

The output for the synthetic company is in `docs/examples/brightleaf_ic_memo_synthetic.md`.

## Not done / activation prerequisites

- **Live model quality is unmeasured.** It needs an approved provider key in a non-production environment, and an
  evaluation set built from synthetic data rooms.
- **Live runs send excerpts to the provider.** Running live sends synthetic document excerpts to the configured LLM
  provider through the existing gateway. That is not activated, and it is subject to G-DATA for real data.
- **No API RBAC beyond the existing membership model.** There are no role-specific permissions (for example, who
  may start a run). That comes with Phase 1 Stage 1.6.
- **Worker deployment and budget limits** are the same prerequisites as in Phase 2b and 3B.
