# Phase 0: product-audit fixes. Results

Branch `claude/cool-franklin-fot8zk-pilot`. Local only; fictional data only. No live LLM, internet, Apify or paid
service was used. Nothing was merged or deployed. Plan: `docs/REPORT_PLATFORM_PLAN.md` §6.

## What changed

| # | Audit finding | Fix | Where |
|---|---|---|---|
| 1 | Recommendation cap was non-cumulative: 18 open issues still gave "Invest, subject to conditions" | New decision gates (`diligence/decision.py`). Issues are counted once per root cause: a conflict, the risk wrapping it and the objection restating it are one issue. Gates: blocking information missing → further diligence; any open critical issue → further diligence; more distinct high issues than the playbook's `max_high_issues_for_conditions` (default 3) → further diligence; any high issue or critical gap → conditions. Gates only lower, never raise. Conviction follows the issues (low when limited to further diligence, at most medium while a high issue is open). Reasons are plain language, and conflicts on core figures become mandatory conditions | `diligence/decision.py`, `engine.py` (memo), `memo.py` §1, playbook `decision_policy` |
| 2 | Missing cash disabled the critical runway rule silently | A critical playbook check that cannot run (missing inputs) becomes a blocking `GAP-check-<rule>` gap. Cash, revenue history and named founders are `blocks_investment` | `engine._check_gaps`, `consumer.json` 1.2.0 |
| 3 | "Not found" and "not retrieved" were indistinguishable (false critical founders gap) | (a) Small-document expansion: a retrieval hit in a document of ≤ 6 segments brings the whole document into the evidence pack. (b) Before a requirement gap is declared, an exhaustive term scan of every current company document (consumer packs excluded) records `not_found` (with the number of documents searched) or `found_unextracted` (with locations; the request becomes an analyst review) | `docintel.retrieval.scan_terms` / `document_segment_ids`, tools `scan_documents` / `document_segments` (read-only, tenant-scoped), `engine._pack` / `_requirement_gaps` |
| 4 | Consumer evidence about another business could create risks | Scope reconciliation: the snapshot now freezes the configured terms. Before consumer risks enter a run, the configured products must appear in the data room, and the configured competitors must overlap with, or appear in, the data room. Otherwise all consumer risks are withheld and `GAP-consumer-scope` is raised; §9a shows a scope warning | `diligence_bridge.snapshot_for_decision`, `engine._consumer_scope_problems`, `memo.consumer_section` |
| 5 | Three anonymous comments created a high "regulatory" risk that capped the recommendation | Consumer signals are hypotheses: at most medium severity, issue tag `hypothesis`, text "Hypothesis to verify (public consumer comments, not a measurement)", each paired with the company records that would test it (`GAP-consumer-*` request and open question). They never gate the recommendation on their own | `diligence_bridge.REQUESTS`, `engine._consumer_risks`, `decision.py` |
| 6 | "Tastes great but the packaging leaks" counted as a taste complaint | Analyser v2 (`ci-rules-2`): complaint aspects are found per clause (split on but/however/although/…). Topic words (taste, packaging, price…) count only in a negative clause; inherently negative words (bland, leaking, rash, overpriced) count unless negated. Items analysed by an older version are re-analysed, not hidden | `consumer_intel/analysis.py` |
| 7 | An in-period proxy was labelled LTV | Metrics renamed `period_gp_per_customer` and `period_gp_per_customer_to_cac`; the rule is renamed `period_gp_below_cac` ("In-period gross profit per customer below acquisition cost"). The validator rejects a sentence that cites these metrics while calling them LTV/lifetime | `financials.py`, `validate.CONCEPTS`, `consumer.json` |

**Synthetic fixture correction.** The pilot's synthetic consumer comments discuss Brightleaf's oat drinks and their rivals (Avenly, PureGrain), which the synthetic data room never mentioned. With reconciliation in place this would correctly withhold every consumer risk. A "Product range" slide (fictional) was added to the synthetic deck so that the demo's data room and consumer evidence describe the same company. The mismatch case is tested separately.

## Effect on the synthetic Brightleaf demo

`docs/examples/pilot/brightleaf_pilot_ic_memo.md` (regenerated):

| | Before Phase 0 | After |
|---|---|---|
| Recommendation | Invest, subject to conditions (medium) | **Further diligence required (low)** |
| Why | 18 issue IDs, with the same issues counted up to three times | 2 blocking gaps in plain language (cash balance; the runway check could not run) + 7 distinct high-severity issues (> 3) |
| Founders | False critical gap "Named founders with backgrounds" | Founders extracted from the bios (Maya Chen cited) |
| Consumer health risk | High "regulatory" risk that capped the recommendation | Medium hypothesis, plus a request for the complaint/adverse-reaction log and allergen documentation |
| Conditions | 3 drafted | 3 drafted + revenue and customer-count reconciliations + cash inputs (deterministic) |
| LTV | "ltv_to_cac 0.93x" | "period_gp_per_customer_to_cac 0.93x" (not lifetime value) |

## Tests

| Check | Result |
|---|---|
| Full backend suite (PostgreSQL, as `apex_app`), clean run | **992 passed, 0 failed** (11 min 33 s) |
| Unit tier without PostgreSQL (`-m unit`) | **620 passed** |
| New Phase 0 tests (`tests/test_phase0_fixes.py`) | 22 passed: one-root-one-issue, accumulation (3 → conditions, 4 → further diligence), configurable limit, plain-language blocking reasons, never-raise, consumer signals never gate, core-conflict conditions, not-found vs not-extracted, blocking requirements, deal-breaker check gap, consumer scope mismatch withheld, consumer hypotheses at medium with requests, 8 polarity cases, LTV mislabel rejected |
| Analyser re-version test (`test_ci_api.py`) | passed: items from an older analyser version are re-analysed once; insights use v2 |
| Updated tests | workflow (now *further diligence*, plain reasons, low conviction, reconcile conditions), pilot e2e (consumer hypotheses never gate), cap-rule unit tests (reason text) |
| Synthetic evaluation harness (`docs/evaluation/scorecard.md`, regenerated) | financial accuracy 100% (245/169/245 metrics), contradiction / critical-gap / risk / fatal-risk recall 100%, **recommendation within the acceptable band 100%** in baseline, adversarial and optimistic configurations, hallucination escape 0% |
| CI lint guards (production boundaries, runtime DDL, migration classification, workflow and Render lints) | pass |
| Migrations | none added (all schema changes are inside JSON stage outputs and snapshots) |

A first full run alongside the evaluation harness and demo regeneration on the same PostgreSQL server gave 986 passed and 6 setup errors in `test_agent_runtime.py`. These were caused by shared-role schema rebuilds running concurrently. The file passes in isolation, and the clean rerun above passed in full.

## Known limitations (carried into Phases 1–4)

- The memo still lists a gap, its wrapper risk and its red-team objection in separate sections. Counting is fixed; presentation is fixed by the report compiler (Phase 3).
- Probe terms are lexical. `found_unextracted` can be a false positive; it is routed to analyst review, never treated as evidence.
- Scope reconciliation checks products and competitors only, not geography or category. Comments mentioning other cities are not detected.
- The accumulation threshold (3) is a policy setting, not an empirical result; it is configurable per playbook and should be reviewed by DSG.
- All drafted analysis in the demo comes from the rule-based stand-in; live-model behaviour is untested.
