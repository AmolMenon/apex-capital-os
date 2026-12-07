# DSG Consumer Partners: internal pilot sprint

Branch: `claude/cool-franklin-fot8zk-pilot`.
- It is built from `claude/cool-franklin-fot8zk-consumer-intel`, which already contains Stage 1.0b, Phases 2–4B, consumer intelligence and Apify.
- It is not merged and not deployed.
- All data is synthetic.
- No Actor has been started, no credit consumed, and no external collection made.

**Not production-ready.** The critical items are listed in §6.

## 1. Repository state at sprint start

| Branch | Head | Ahead of `main` | Content |
|---|---|---|---|
| `main` | e19d756 | 0 | Phase 0 |
| `claude/cool-franklin-fot8zk` | 497773f | 15 | Phase 1 Stages 1.0a/1.0b (role split, migration harness, CI) |
| `claude/cool-franklin-fot8zk-phase-2` | db8749d | 26 | Phases 2–4B (durable jobs, document intelligence, diligence workflow, evaluation) |
| `claude/cool-franklin-fot8zk-consumer-intel` | c248831 | 31 | Consumer-intelligence ingestion, Apify foundation and audit |
| `claude/cool-franklin-fot8zk-pilot` | this sprint | — | Built on the consumer-intel branch |

`staging-hardening` and `vigilant-franklin-dgczar` are already contained in `main`.

## 2. End-to-end workflow (synthetic, working)

| Step | Where |
|---|---|
| 1. Create the company/deal | v1 deals and decisions (existing UI); a consumer-intelligence company with aliases, products, competitors, keywords, misspellings, campaigns and hashtags (`/api/v2/consumer-intel/companies`, `/terms`) |
| 2. Upload the pitch deck and documents, with **provenance** (record, third party, company narrative, presentation) | Deal page → *Diligence workspace* → Data room; `POST /api/v2/decisions/{id}/documents` |
| 3. Extract evidence with exact source references | Document intelligence: hash-verified segments, versioning, search |
| 4–8. Company, product, market, competition, business model, deterministic financials, contradictions and gaps, independent red team, capped recommendation | Ten-stage diligence workflow (Phase 4), *Run ten-stage diligence* button |
| 9. Evidence-linked IC memo | Rendered in the workspace; `GET /api/v2/diligence-runs/{id}/memo` |
| Consumer evidence | An approved Apify Actor feeds the common ingestion pipeline. Then: rule-based consumer intelligence (`/analyse`, `/insights`), link to the deal (`/link-deal`), publish the evidence pack into the data room (`/evidence-pack`), and freeze the snapshot at run start, which produces cited `ci_*` risks and memo §9a |

**Demo:**

```bash
TEST_DATABASE_URL=postgresql://…/apex_pilot_demo_test python -m tests.support.pilot_demo --out DIR
```

Generated output is in `docs/examples/pilot/`:
- `brightleaf_pilot_ic_memo.md`
- `brightleaf_pilot_summary.json`

The demo runs through these steps:
1. The synthetic Brightleaf Oat Co. enters Apex.
2. An approved (two-person), pay-per-result Apify Actor's dataset is read from a **loopback mock** of the Apify API. (Until 2026-12-07 the demo started a mock run; starting runs through this connector is now disabled, see `CONSUMER_COLLECTION_POLICY.md`.) Its dataset has 39 YouTube-style records: 1 is out of scope (Instagram, dropped by the output filter), 1 is an exact repeat (counted once) and 1 is a non-company mention (vetoed by an exclude term). 36 items are stored, with provenance `apify:apexsynthetic~youtube-comments@1.0.0`.
3. 36 items are analysed.
4. An evidence pack is published.
5. The snapshot yields three cited consumer risks: packaging complaints, health complaints and switching.
6. The ten-stage run succeeds.
7. The memo includes §9a and the `ci_*` signals as medium-severity hypotheses with information requests. Since Phase 0 (`docs/PHASE0_RESULTS.md`) the recommendation is limited to *Further diligence required* at low conviction: the cash balance is missing (a blocking, decision-critical gap) and seven distinct high-severity issues remain open. Consumer signals do not limit it on their own.

**The LLM in the demo is the rule-based test stand-in.** The demo proves the mechanics, not model judgement.

## 3. Consumer intelligence: what exists and what does not

**Exists (rule-based v2, `consumer_intel/analysis.py`; clause-level complaint polarity since Phase 0):**
- sentiment, using English and Hinglish cue phrases with negation handling;
- complaint aspects: taste, price, quality, delivery, packaging, health, service, availability;
- purchase intent, repurchase, switching or dissatisfaction (with the named alternative);
- competitor comparisons and which side they favour;
- campaign and hashtag reactions, per-product feedback and a monthly trend;
- every finding with exact comments, source links and independent-author counts;
- caveats, a minimum-sample flag and coverage gaps, which are carried into the memo.

Consumer comments never become financial figures and are never labelled company facts; the memo labels them *Consumer evidence*.

**Not built:**
- model-based sentiment (sarcasm, irony, paraphrase);
- calibration against human-labelled comments;
- statistical significance of trends;
- reach-weighted views;
- scheduled mailbox polling;
- live-verified connectors.

The analysis is a lead generator for diligence, not a measurement.

## 4. Apify integration

Built and adversarially tested: 113 Apify tests, all synthetic. It covers:
- approved Actors only, with two-person approval re-checked at run time and a database CHECK;
- pay-per-result and pay-per-event allowed; **rentals refused** by the application and by the database;
- Actor pricing verified against Apify before reserving budget;
- **USD 15 lifetime cap** across all workspaces:
  - reserved before the start request, under a database lock, using max(cap, reported usage);
  - fails closed on unverifiable spend, billing discrepancies and runs billed above their cap;
- only permitted sources: coverage-gap hosts are refused in Actor entries, inputs and outputs;
- no proxy, login, fingerprint or stealth settings;
- the token is read from the worker's environment only and never logged, stored or returned.

**Unverified:** the Apify API contract, the account balance and every real Actor. apify.com and docs.apify.com were unreachable from this session.

## 5. Quality scorecard

Synthetic evaluation, reproducible with `python -m tests.evaluation.harness --out DIR` (`docs/evaluation/scorecard.{md,json}`).

| Measure | Phase 4B | Pilot sprint |
|---|---|---|
| Financial accuracy (baseline / adversarial / optimistic) | 100% (n=245/169/245) | 100%, unchanged |
| Contradiction, critical-gap, risk and fatal-risk recall | 100% | 100%, unchanged |
| Recommendation in the acceptable band | 14/14, 10/10, 14/14 | unchanged |
| Hallucination escape rate (156 injections, 18 patterns) | **6.4%** (F17 irrelevant citation 10/10 escaped) | **0%** (F17 caught 10/10) |
| False positives of the relevance screen on baseline/optimistic | — | 0 (configurations unchanged) |
| Red-team evidence unseen by earlier stages | 0 | 0 (**still open**) |
| Live-model quality | UNTESTED | **UNTESTED** |

Phase 4B open findings addressed:

| Finding | Status |
|---|---|
| #10 semantic support | **Mitigated.** A lexical relevance screen is in place. It is *not* entailment: a quote that shares words with a claim but contradicts it still passes (documented and tested). |
| #12 number formats | **Fixed.** Indian grouping, lakh/crore, Rs/INR, space and dot thousands, and "3,6 Mio" now parse. Accepted ambiguity: "3 100 orders" reads as 3,100. |
| #13 provenance | **Fixed.** Tagged at upload. |
| #14 permissions on documents, search and jobs | **Partial.** Enforced with the interim global roles; tenant-scoped RBAC (Stage 1.6) is still open. |
| #19 red team challenges positive inferences | **Fixed.** |
| #20 presentation-only inference flag | **Fixed.** |
| #11 red-team independence, #15 live quality, #16 sample sizes, #17 memo readability | **Open.** |

## 6. Security and deployment readiness (minimum for a private internal pilot)

| Requirement | State | Gap for the pilot |
|---|---|---|
| Authentication | JWT bearer tokens; `ENABLE_AUTH=True` in both blueprints | **Tokens in localStorage, no server-side revocation, no MFA** (Stage 1.8). Acceptable only for a closed pilot on synthetic data. |
| Investment-team access control | Interim global roles (Founder: no access; Viewer: read-only) on diligence, documents, search, jobs and consumer intelligence; non-members get 404 | Workspace-scoped roles and deal ACL (Stage 1.6). v1 routes are not all covered. |
| PostgreSQL and tenant isolation | Application-level workspace scoping with composite FKs on new tables. Runtime role `apex_app` without DDL (1.0b prepared). | **RLS not enabled** (Stage 1.5). **The current `render.yaml` still runs the API as the database owner on a free Postgres instance**; the 1.0b cutover is not done. |
| Document storage | Originals stored only with `STORAGE_BACKEND=s3` (HTTPS-only) or `local` (development) | Choose and provision a private bucket (approval). |
| Workers and durable jobs | Durable queue with leases, retries and cancellation; the worker service exists in the cutover blueprint | Consumer-intelligence collection needs a scheduled `scripts/ci_run_due.py` on a dedicated collection worker that holds `APIFY_TOKEN` (approval). |
| Live LLM provider | Gateway, ledger, budgets, protected live-evaluation workflow | Live keys plus a live evaluation run (approval); live quality is untested. |
| Backups | None on the free plan | Paid Postgres with PITR (D1/D2) before any real data. |
| Error monitoring | Structured logs only; no error tracker | Add one (for example Sentry) if approved; not added in this sprint (paid or external). |
| Audit logs | Append-only diligence run events, consumer-intelligence events, health checks, Apify ledger, insert-only stage results and consumer snapshots | Not hash-chained (Stage 1.7). |
| Usable interface | Deal page → Diligence workspace: upload with provenance, run diligence, follow stages, read the memo, view consumer intelligence with source links | Minimal styling; the memo is shown as plain text. |

**Verdict:** suitable for a closed, synthetic-data internal demonstration once deployed to a staging environment. **Not ready for real deal documents or confidential DSG data.** Real data needs these first:
- RLS (Stage 1.5);
- the 1.0b cutover;
- server-side sessions;
- paid Postgres with backups;
- private storage;
- a live-model evaluation;
- G-DATA approval.

## 7. Outstanding blockers

1. The 1.0b cutover is not executed: the API still runs as the database owner, on a free Postgres instance without backups.
2. No RLS (Stage 1.5); tenant-scoped RBAC is not done (Stage 1.6).
3. Live-model quality is unmeasured, and the relevance screen is lexical, not semantic.
4. Apify is unverified against the real API, the account balance and real Actors. No Actor has been reviewed or approved.
5. Reddit commercial access is unverified; the Social Searcher API is unverified.
6. Sessions: tokens in localStorage, no revocation, no MFA.
7. No error monitoring and no document storage backend configured.

## 8. Actions requiring your approval

1. Merge order for review: `…-fot8zk` → `…-phase-2` → `…-consumer-intel` → `…-pilot` (or a squash of the last).
2. The 1.0b cutover: paid Postgres plan and PITR window (D1, D2), operators (D17), network path (D18).
3. A storage backend for originals (private S3-compatible bucket).
4. Live LLM keys and one run of the protected live-evaluation workflow on synthetic data.
5. Apify activation:
   - run the presence check;
   - set `APIFY_TOKEN`, `APIFY_TOTAL_BUDGET_USD=15` and `APIFY_BUDGET_APPROVED_AT` on a dedicated collection worker;
   - review and approve the first Actors (YouTube comments, allowlisted sites, RSS);
   - set live-collection approval (`CI_LIVE_COLLECTION`).
6. An error-monitoring service, if wanted.
7. G-DATA: permission to use real deal documents, only after items 2–4 and Stages 1.5, 1.6 and 1.8.
