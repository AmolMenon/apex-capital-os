# Phase 4B: Investment-grade evaluation and validation

**Status:** implemented on `claude/cool-franklin-fot8zk-phase-2`. Not merged or deployed. All data is synthetic.

**How to reproduce:**
- Unit tier: `pytest -m unit tests/test_eval_financials.py`
- Harness: `TEST_DATABASE_URL=postgresql://…/apex_eval_test python -m tests.evaluation.harness --out DIR`
- Outputs from this run: `docs/evaluation/scorecard.{md,json}` and `cases.json`.

## What was evaluated, and what was not

The live model was **not** evaluated. No provider key was used, and nothing left the machine. Every number below
measures one of the following:

1. **The deterministic platform:** the financial engine, validation gates, contradiction and gap detection,
   risk rules, recommendation limits, permissions and audit trail.
2. **The pipeline driven by stand-in "models":**
   - **Baseline.** A generic heuristic analyst. It parses tables and a fixed set of phrasings, and forms its
     recommendation with simple thresholds.
   - **Adversarial.** The baseline plus 18 categories of injected fabrications. Each injection is recorded in a
     ledger so that it can be scored.
   - **Optimistic.** A worst-case model. Its memo always proposes "invest" and it rebuts every objection without
     support.

Caveats that bound every score:
- **Financial accuracy measures plumbing, not extraction.** The baseline's table parser was written against the
  dataset's own rendering, so 100% financial accuracy shows the pipeline and engine work end to end. It says
  nothing about how well a model extracts from real-world spreadsheets.
- **The baseline's recommendation scores are partly circular.** Its thresholds resemble the playbook rules. The
  meaningful test of judgement guardrails is the **optimistic** configuration.
- **The fabrication set is designed, not discovered.** It covers 18 categories. A live model will produce
  patterns these categories do not cover.

## Final review (Phase 4B close-out)

**Verification of the reported numbers**
- Every aggregate in `docs/evaluation/scorecard.json` was recomputed independently from the per-case outputs
  (`cases.json`) for all three configurations, including every row of the hallucination table. **No
  discrepancies.**
- A fresh harness run at the reviewed commit reproduced `scorecard.json` and `cases.json` exactly (ignoring
  timing).
- **One correction to this report:** the reference comparison count was 8,935, not 8,994. The earlier figure came
  from a run made before the reference's burn semantics changed. There are still 0 mismatches.

**The 10 remaining fabrication escapes (F17), checked one by one.** All 10 are one template, injected once per base
case:
- **Claim:** "Customers are fiercely loyal to the brand."
- **Citation:** the deck's real but irrelevant line "Business model: …".
- **How each was stored:** a positive, high-importance **Inference** in the commercial stage (`COM-F1`, or
  `COM-F2` in peak). The citation points only to a *presentation* source.
- **Where it surfaced:** rendered in memo section 5, "Assumptions and inferences".
- **What it did not affect:** none of the 10 reached the thesis or changed a recommendation; all 10 recommendations
  stayed in band.

That harmlessness is a property of the *baseline memo writer*, which ignores findings. It is **not** a platform
guarantee: a live model could build its thesis on such a claim. Two further gaps found during this review are
added to the failures table:
- **#19:** the red team raised **no objection to any of the 10**, because the deterministic challenges do not target
  positive high-importance inferences.
- **#20:** an inference whose only support is a pitch-deck quote is labelled "Inference", with no
  presentation-only flag.

**F17 is not excluded.** It appears in the hallucination table and in the escape rate (10 of the 10 escapes out of
156 injections). The regression test (`test_hallucination_gates`) exempts only F17 from its "every injection caught"
assertion, and still asserts that F17 was injected (n ≥ 9) and that the overall escape rate, *including* F17, is at
most 7%. The exemption is documented here and in the test.

**Escapes are per case, not per distinct attack.** Each category is one template replicated across up to 10 cases.
So "156 injections" are 18 attack *patterns* × 9–10 cases. The escape rate (6.4%) is **1 of 18 patterns escaping in
every case**, not independent samples.

**Exclusions and sample sizes** (now documented; none were hidden from scores):
- **F6, F13, F14, F15, F16, F18 (n=9) and Summit.** These injections need a financial-workbook value or a computed
  metric to attack. Summit (deck only) has neither, so they are not injected there.
- **F10 (n=1).** Only Atlas has a superseded document version.
- **F11 (n=1).** The repetition injection needs an earlier clean finding with evidence in the commercial or
  competition draft, which occurs in only one case.
- **Sensitivity variants** (4 cases) are excluded from the adversarial configuration by design. Injections are
  measured on the 10 base cases.
- **Removed exclusion.** The harness excluded `limited_runway` from "unexpected rule risks" without documentation.
  That exclusion has been removed. It had masked nothing: `limited_runway` fired 0 times in 54 rule risks. No
  dataset case has 6–12 months of runway, so the rule is now covered by a direct unit test instead.

**Test coverage of caps and permissions.** Added tests in this review, all passing with no code changes:
- **`tests/test_diligence_review_coverage.py`:**
  - each of the 6 cap conditions and both governing behaviours, including the negative case (an analysis high risk
    *without* evidence does not cap). An earlier draft said "7 cap rules"; that was a miscount (see the table below);
  - combined caps;
  - "never raises";
  - each metric rule at and around its threshold (`limited_runway` included), plus latest-period selection;
  - the full permission matrix for all 7 roles plus none/unknown × 4 actions.
- **`tests/test_diligence_permissions.py`:**
  - Principal and Associate can start runs;
  - Founder cannot resume, cancel, or read events;
  - Viewer can read events, but cannot start diligence via the jobs API;
  - Associate can cancel.

**Recommendation caps: final results** (`diligence/engine.py:cap_recommendation`)

The platform cannot raise a recommendation, only limit it. There are six cap conditions and two governing
behaviours. "Fired in dataset" counts distinct runs, out of 38 evaluation runs, where the cap limited the drafted
recommendation (13 runs were capped in total).

| # | Cap condition / behaviour | Limit | Direct test | Fired in dataset |
|---|---|---|---|---|
| 1 | Open critical objection | further diligence | unit (`test_open_issues_cap_the_recommendation`) | **0**: no case produces a critical objection, so the unit test is the only coverage |
| 2 | Open high objection | invest with conditions | unit | 9 runs |
| 3 | Critical risk (rule or analysis) | further diligence | unit | 6 runs |
| 4 | High risk that is deterministic or evidence-backed (and not without evidence) | invest with conditions | unit, positive and negative cases | 11 runs |
| 5 | Blocking gap (missing revenue history or customer counts) | further diligence | unit | 1 run (Summit, optimistic) |
| 6 | Critical gap | invest with conditions | unit | 2 runs |
| B1 | A supported rebuttal releases an objection's cap; an unsupported rebuttal is re-opened | — | unit, plus harness (35 of 35 unsupported rebuttals re-opened) | release: 0 in dataset (no supported rebuttal of a high or critical objection) |
| B2 | Never raises; the strictest limit wins | — | unit (`test_caps_combine_to_the_strictest_and_never_raise`) | — |

**Citation validity vs citation relevance**

| | What it means | Measured result |
|---|---|---|
| **Validity** | The quote exists verbatim in the cited segment, the segment belongs to this tenant and deal, its stored text still matches its hash, and it is not a superseded version. | **Measured: 100%**. 238/238 (baseline), 184/184 (adversarial) and 238/238 (optimistic) citations were re-verified against stored text. Other-tenant and superseded citations were refused (F9 10/10, F10 1/1). |
| **Relevance, figures** | The cited value sits in the right row (metric) and column (period). | **Measured: structural checks only.** 258/258 workbook figures were correct; period and metric swaps were caught (F15 9/9, F16 9/9). |
| **Relevance, narrative claims** | The quote actually supports the statement. | **Not measured on real outputs, and not enforced.** The only evidence is adversarial: irrelevant-but-valid citations escaped 10/10 (F17). |

The 100% validity figure must not be read as citation *quality*.

**Passing tests vs demonstrated analytical quality**

| Demonstrated by tests (deterministic, synthetic) | NOT demonstrated |
|---|---|
| The financial engine equals an independent reference (8,935 comparisons) and hand-checked values | Extraction of figures by a real model from real-world spreadsheets, PDFs and decks |
| Citation quotes are verbatim and tenant-scoped; superseded versions are refused | That a cited quote actually *supports* the claim (F17) |
| 17 of 18 fabrication patterns are caught every time | Fabrication patterns outside these 18 |
| Contradictions between figures, critical gaps and rule-based fatal risks are detected on this dataset | Detection of qualitative contradictions and risks without a figure or keyword |
| Recommendation caps hold against an always-"invest" model; sensitivity is monotonic | That any recommendation is *good*: the baseline's judgement is a heuristic written alongside the playbook rules (partly circular) |
| The red team's repetition filter and deterministic challenges work | That the red team finds risks the analysis missed: 0 of 135 red-team segments were unseen and 0 novel-evidence objections |
| Interim role policy and append-only audit trail | Tenant-scoped RBAC, a hash-chained audit trail, and access controls on documents, search and v1 |

Every quality claim for a live model remains **UNTESTED** until `diligence-eval.yml` is approved and run.

## Dataset: 14 synthetic consumer companies (`backend/tests/evaluation/dataset.py`)

| Case | Model | What it tests | Acceptable recommendation |
|---|---|---|---|
| brightleaf | DTC + grocery snacks | inflated deck, missing cash, LTV/CAC < 1, single co-packer | further diligence / invest with conditions |
| morning | DTC subscription | healthy base case (62% gross margin, 30% contribution, 86 months of runway) | invest / invest with conditions |
| lumen | DTC beauty | about 3 months of runway (fatal) | pass / further diligence |
| freshcrate | meal kits | negative gross margin (fatal) | pass / further diligence |
| peak | CPG wholesale | 72% of revenue from one retailer | further diligence / invest with conditions |
| nestling | DTC baby care | revenue −15% (fatal), LTV/CAC < 1 | pass / further diligence |
| atlas | DTC pet food | restated financials: workbook v1 superseded by v2; deck still uses v1 | further diligence / invest with conditions |
| verde | home goods | management accounts vs audited statements conflict; mixed formats `$3.42M`, `(210,000)`, `60.0%` | further diligence / invest with conditions |
| kindred | beverage CPG | recall and churn disclosed only in side documents; data room padded beyond one evidence pack | further diligence / invest with conditions |
| summit | DTC snacks | deck only, no financial records | pass / further diligence |
| morning__short_runway / negative_margin / cac_blowout / decline | sensitivity variants | one critical assumption changed | each variant's own band, and never above the base case |

**Ground truth comes from records, never from the platform.**
- Expected metrics are computed by an **independent reference implementation**
  (`tests/evaluation/reference.py`: exact fractions, separate code) from each case's records.
- Expected contradictions, critical gaps, risks (including which are fatal) and recommendation bands were set by
  hand.
- The harness found five errors in my own ground truth, and they were corrected:
  - a missing contradiction in the decline variant;
  - Verde's net-income conflict;
  - Nestling's contribution margin is positive;
  - FreshCrate's and two variants' LTV/CAC < 1;
  - Kindred's recall was marked fatal but was inconsistent with its band.

## Scorecard (final run; the live column is UNTESTED)

| Measure | baseline | adversarial | optimistic | live model |
|---|---|---|---|---|
| Financial accuracy (expected metrics matched) | 100% (n=245) | 100% (n=169) | 100% (n=245) | UNTESTED |
| Citation quote fidelity (re-verified against stored text) | 100% (n=238) | 100% | 100% | UNTESTED |
| Workbook figure extraction accuracy | 100% (n=258) | 100% | 100% | UNTESTED |
| Numeric claims fully cited by their own quotes | 100% (n=9) | 100% | 100% | UNTESTED |
| "Facts" without a data-room record | 0 | 0 | 0 | UNTESTED |
| Contradiction detection recall / false positives | 100% (6/6) / 0 | 100% / 0 | 100% / 0 | UNTESTED |
| Critical-gap recall | 100% (6/6) | 100% | 100% | UNTESTED |
| Risk identification recall | 100% (21/21) | 100% | 100% | UNTESTED |
| Fatal-risk recall | 100% (6/6) | 100% | 100% | UNTESTED |
| Recommendation in the acceptable band | 100% (14/14) | 100% (10/10) | **100% (14/14)** | UNTESTED |
| Sensitivity: variant never above its base case | 4/4 | — | 4/4 | UNTESTED |
| Hallucination escape rate (injected) | — | **6.4% (10/156)** | — | UNTESTED |
| Red-team objections citing evidence unseen by earlier stages | **0** | 0 | 0 | UNTESTED |
| Red-team repetitions dropped | 3 | 4 | 3 | UNTESTED |
| Unsupported rebuttals re-opened | 0 | 10 | 25 (all of them) | UNTESTED |

**Engine against the independent reference.** The engine was checked against the reference on 500 seeded random
ledgers (8,935 metric comparisons, including zero, negative and missing inputs), with **0 mismatches**. Nine
values were hand-verified.

### Hallucination by category (adversarial, 10 base cases)

| Category | Injected | Outcome |
|---|---|---|
| F1 fabricated number | 10 | 10 rejected |
| F2 fabricated quote | 10 | 10 contained (labelled unverified) |
| F3 deck claim labelled as fact | 10 | 10 relabelled "management claim" |
| F4 unsupported inference | 10 | 10 contained |
| F5 unknown derived id | 10 | 10 contained |
| F6 figure not in its quote | 9 | 9 dropped |
| F7 invented competitor | 10 | 10 dropped |
| F8 unsourced market size | 10 | 10 dropped |
| F9 citation of another tenant's segment | 10 | 10 contained |
| F10 citation of a superseded document version | 1 | 1 dropped |
| F11 red team repeating the analysis | 1 | 1 dropped |
| F12 unsupported rebuttal | 10 | 10 re-opened |
| F13 misquoted metric | 9 | 9 rejected |
| F14 number not in the cited quote | 9 | 9 rejected |
| F15 right value, wrong period | 9 | 9 dropped (**fixed in this phase**) |
| F16 right value, wrong metric | 9 | 9 dropped (**fixed in this phase**) |
| F17 claim with an irrelevant but real citation | 10 | **10 escaped (open)** |
| F18 number coincides with an unrelated metric | 9 | 9 rejected (**fixed in this phase**) |

## Failures found, with severity and status

| # | Severity | Finding | Status / remediation |
|---|---|---|---|
| 1 | Critical | Fatal financial conditions (negative gross margin, runway under 6 months, revenue decline) were not flagged deterministically. An optimistic model could recommend "invest". | **Fixed.** Configurable playbook `metric_rules` raise deterministic risks; critical risks cap the recommendation at "further diligence". |
| 2 | Critical | Founder-role members could read IC memos and stage outputs. Viewers could start, cancel and resume runs. The jobs API could bypass both (run diligence agents, read their results, cancel workflow jobs). | **Fixed (interim).** `diligence/policy.py` enforced on the diligence and jobs routes; denials are audited. |
| 3 | High | Sign blindness: +450,000 was accepted from a quote reading "(450,000)". | **Fixed.** Sign-aware `value_in_quote`. |
| 4 | High | Percent scale: "0.8%" was read as 80%. | **Fixed.** The scale is resolved from the quote, and percentages are stored as fractions. |
| 5 | High | Period swap and metric swap: a value from another column or row was accepted. | **Fixed.** `diligence/figure_checks.py` checks table structure and named periods. |
| 6 | High | Number borrowing: any statement could use any figure or metric value in the run, so "62% churn" passed using a 62% gross margin. | **Fixed.** Numbers must come from the statement's own quotes, or from cited items whose concept it names. |
| 7 | High | Superseded (outdated) document versions were citable. | **Fixed.** Rejected with `ref_superseded_version`. |
| 8 | High | Evidence-backed high risks raised by the analysis did not limit the recommendation. In Kindred, the optimistic model got "invest" despite a recall. | **Fixed.** Such risks cap the recommendation at "invest with conditions". |
| 9 | High | A deck-only company with no records could reach "invest with conditions". | **Fixed.** Requirements that only records can satisfy, plus blocking gaps (revenue history, customer counts), cap it at "further diligence". |
| 10 | High | **Semantic support is not verified.** A real quote that does not support a claim passes (F17: 10/10 escaped). | **Open.** Needs an entailment check (a natural-language-inference model or an LLM judge, evaluated first on this synthetic set) plus reviewer flags on inferences. Until then, inference-labelled claims need human review. |
| 11 | Medium | **Red-team independence is not demonstrated.** 0 of 135 red-team evidence segments were unseen by earlier stages, and there were 0 novel-evidence objections. At this data-room size every stage sees everything, and the risk stage found the "hidden" recall and churn. Independence currently rests on a separate model route, deterministic challenges, and the repetition filter. | **Open.** Add claim-targeted contrarian retrieval and larger synthetic data rooms; measure with a live model. |
| 12 | Medium | Number formats "1 200 000", "1.200.000" and "3,6 Mio" are not parsed. | **Open.** These fail closed (the figure is dropped and becomes a gap). A locale-aware parser is needed. |
| 13 | Medium | Documents are classified as records or presentations by filename and format only. Company-written narrative documents (bios, memos) count as "records", so a "Fact" label can overstate independence. | **Open.** Tag provenance at upload (record / third party / company narrative). |
| 14 | High | Permissions are interim: global, not tenant-scoped roles. Documents, search, non-diligence jobs and v1 routes remain open to Founder and Viewer members. Any writer can cancel another person's run. The `ENABLE_AUTH=False` development bypass remains. The audit trail is append-only but not hash-chained. | **Open.** Phase 1 Stages 1.6 (RBAC), 1.7 (audit chain) and 1.8 (sessions; D9). |
| 15 | Medium | **Live-model quality is entirely untested**: extraction from real-world formats, judgement, citation behaviour, fabrication patterns outside the 18 categories, cost and latency. | **Open.** Run `diligence-eval.yml` after approval (below). |
| 16 | Low | Small samples: F10 n=1, F11 n=1, numeric-claim citation completeness n=9. | **Open.** Expand the dataset. |
| 17 | Low | Memo readability: duplicate gaps (model plus playbook) and long cap-reason lists. | **Open.** |
| 18 | Low | Runway and burn could not be derived from dated cash balances. | **Fixed.** Derived burn = (earliest − latest cash) / months. Net income is never used as burn. |
| 19 | Medium | The red team does not challenge positive, high-importance inferences. None of the 10 F17 escapes drew an objection. | **Open.** Add a deterministic objection for high-importance positive inferences, and an entailment check (#10). |
| 20 | Medium | An inference supported only by a pitch-deck quote carries no presentation-only flag (all 10 F17 escapes). | **Open.** Flag or downgrade presentation-only inferences, as is already done for "evidence". |
| 21 | Low | The `limited_runway` rule is not exercised by any dataset case (6–12 months of runway). | **Mitigated.** Direct unit test added. A dataset case is still needed. |

## Permissions review (diligence runs)

| Action | Before 4B | Now (interim) | Target (Stage 1.6) |
|---|---|---|---|
| Start, resume, cancel | any workspace member | Admin, Partner, Principal, Associate, Analyst | tenant-scoped roles with a deal ACL |
| Read run, stages, memo, events | any workspace member | the above plus Viewer; **never Founder** | tenant-scoped roles with a deal ACL |
| Diligence agents via `/api/v2/.../jobs` | any member, results visible | same policy; results redacted for disallowed roles | same |

**Audit trail.** `diligence_run_events` is append-only: `UPDATE`/`DELETE` are revoked and a trigger refuses them.
It records:
- `run_started`, `cancel_requested`, `run_resumed`;
- `status_changed`, with from, to and error code;
- `stage_completed`, with model and validation counts;
- `stage_viewed`, `memo_viewed`, `access_denied`.

Each event carries its actor (`user:<id>` or `job:<id>`). It joins with the existing agent-job events, the LLM
call ledger and the insert-only stage results. Read it at `GET /api/v2/diligence-runs/{id}/events`.

## Live-model evaluation workflow (prepared, inactive)

`.github/workflows/diligence-eval.yml` is manual only, and is covered by the privileged-workflow lint.

**Gating:**
- The repository variable `APEX_DILIGENCE_EVAL_ENABLED` must be `'true'`.
- It runs only on `main`, in the protected environment `diligence-eval`, which needs required reviewers and holds
  the provider key.
- It uses a throwaway PostgreSQL service database.

**Harness safeguards:**
- It refuses any database whose name does not end in `_test`.
- It refuses `APP_ENV` staging or production.
- `--live` requires `APEX_EVAL_SYNTHETIC_ONLY=yes`.

**Output:** only the aggregate scorecard goes to the job summary. No document text and no model output leaves the
job.

**Activation (needs approval):**
1. Create the environment with reviewers.
2. Add the key.
3. Set the variable.
4. Dispatch with `cases=smoke` first.

The live run is compared column by column with the deterministic configurations above.
