# Phase 2 design: deterministic financial and investment calculation engines

Status: **design for review. Nothing is implemented.**
Branch `claude/cool-franklin-fot8zk-pilot`. Builds on the approved Phase 1 evidence store (`docs/EVIDENCE_STORE.md`, `docs/PHASE1_RESULTS.md`).

**Constraints:**
- Local only, fictional data only.
- No live LLM, external research, Apify or paid service.
- No merge or deployment.

**Carried-forward caveats from Phase 1:**
- Lexical relevance is not semantic verification.
- Keyword completeness checks require analyst review.
- There is no analyst UI yet.
- Phase 1 validates evidence infrastructure, not the quality of investment conclusions.

Phase 2 adds deterministic arithmetic on top. It does **not** make conclusions any better than their inputs, and every output says so through its basis and confidence.

---

## 0. Principles (non-negotiable)

1. **Deterministic and reproducible.**
   - Pure functions over `decimal.Decimal`, with explicit precision and rounding policy.
   - No floats in any calculation path, no randomness, no clock dependence (periods are explicit).
   - Same inputs + same formula version → same output, byte for byte, with the same result hash.
2. **Four kinds of number, never confused.** Every number carries a `basis`:

   | Basis | Meaning | Evidence class (Phase 1) |
   |---|---|---|
   | `reported` | Read from a source as stated (cell, line, quote) | `verified_fact` / `management_claim` / `third_party_claim`, by source |
   | `reconstructed` | Derived from reported figures by an accounting identity or aggregation (e.g. FY = Σ months; GP = revenue − COGS when GP is not reported) | `analyst_calculation` |
   | `assumption` | Entered by an analyst for a scenario or a missing driver, with a reason; never presented as fact | `hypothesis` (until verified) |
   | `calculated` | Output of a registered formula | `analyst_calculation` |

3. **No fabrication, no silent substitution.**
   - A missing input makes the output **unavailable**, with the missing inputs listed.
   - Zero is used only when a source reports zero or an analyst explicitly asserts it (as an assumption).
   - Defaults never fill gaps.
   - An output that depends on any assumption is marked `assumption_dependent`, listing those assumptions, and this flag propagates.
4. **Formula-level traceability.**
   - Every output is a Phase 1 statement with `derived_from` links to the exact input statement *versions*.
   - It also has a calculation record (formula id, formula version, engine version, inputs, assumptions, result hash) that lets anyone re-run it.
5. **Strict input requirements.** Each formula declares exactly which inputs it needs: line item, period type, scope, minimum history, minimum sample size, and units. If they are not met, it does not run.
6. **Independently testable.** Every formula has:
   - unit tests;
   - golden cases checked against an **independent reference implementation**, written separately using `fractions.Fraction`;
   - property tests (identities, invariances).

---

## 1. Architecture

```
 data room files ──► docintel (Phase 3A/3B, exists)
                       │  + NEW: structured table extraction at ingestion (fin_tables)
                       ▼
 ┌──────────────── finance/ (NEW, pure, no DB) ─────────────────────────────────────────┐
 │ normalise.py   periods, fiscal calendars, currency/scale/sign, label → line item      │
 │ taxonomy.py    chart of accounts (consumer), line-item hierarchy, CM definitions      │
 │ reconcile.py   figure-of-record selection, cross-document reconciliation, identities │
 │ validate.py    error detection (scale, sign, YTD, totals, impossible values, outliers)│
 │ formulas/      registry: revenue, margins, unit_economics, cohorts, cash_wc,          │
 │                breakeven, valuation, captable, returns                                │
 │ scenario.py    driver-based projection, scenarios, one-/two-way sensitivities        │
 │ refimpl/       (tests only) independent Fraction-based reference implementations      │
 └───────────────────────────────────────────────────────────────────────────────────────┘
                       │ results (value | unavailable + missing, inputs, hash)
                       ▼
 finance_store.py (NEW) ── writes Phase 1 statements + fin_* index/records (append-only,
                           idempotent, per-deal lock) ── coverage (financial requirements)
                       ▼
 routes/v2_finance.py (NEW) facts, reconciliation, checks, metrics, explain, assumptions,
                           scenarios, cap table, returns
```

**Integration with the existing workflow:**
- The LLM-validated figure extraction in the diligence `financial` stage stays. Its figures become additional `reported` candidates, ranked below table-extracted record figures (§3.1).
- `diligence/financials.py` keeps serving the current memo until Phase 3 / Phase 7. It then delegates to `finance/` (one engine, no divergence).
- Nothing in `finance/` calls an LLM, the network or the database. `finance_store.py` is the only persistence boundary.

---

## 2. Financial statement ingestion and normalisation

### 2.1 Structured table extraction (deterministic, at ingestion)

**Spreadsheets (`.xlsx`, `.csv`).** At ingestion, every sheet is scanned with openpyxl (already a dependency; `data_only=True` for cached values, plus a second pass for formulas). For each **table block** we record:
- sheet, cell range, header rows and columns;
- every cell's value, number format, formula, and whether it is a total row;
- the `content_sha256` of the document version.

This is stored as `fin_tables`, linked to the document version and its segments. Exact cell references are therefore available for every reported figure (`P&L!C7`), not only the segment range.

**PDF / DOCX tables.**
- **Phase 2:** text-layer tables only, using the existing parsers' table text.
- **Later:** OCR and PDF table extraction, which need the optional dependencies decided in the platform plan.

Figures from narrative text continue through the validated LLM figure path; in this phase that path runs on the rule-based stand-in.

**Statement detection.** A table is classified as income statement, balance sheet, cash flow, KPI/operating, order export, cohort table, cap table or unknown. This uses label dictionaries (taxonomy §2.3) and structure: period headers and identity checks.
- `unknown` tables are kept for review.
- Classification never guesses silently: confidence plus the labels matched are recorded.

### 2.2 Normalisation (`finance/normalise.py`)

| Concern | Rule |
|---|---|
| **Periods** | Parsed to `(period_type, start, end)`; types `FY`, `FQ`, `FM`, `FH`, `YTD`, `LTM`, `POINT` (balance-sheet dates). The fiscal year end is a **deal setting** (default from the data room's own labels; e.g. Indian FY ends March), never assumed. `FY2025` with a March year end is 1 Apr 2024 – 31 Mar 2025. Ambiguous labels (e.g. "2025" with an unknown year end) become an issue, not a guess. |
| **YTD vs period** | Columns labelled YTD/cumulative are converted to discrete periods only when every earlier period of the same YTD series is present (reconstructed); otherwise they stay YTD. |
| **Currency** | Explicit per table or cell (symbol, ISO code, header note). Unknown currency → issue. **No FX conversion in Phase 2.** Cross-currency comparisons are unavailable unless an analyst supplies a rate as an assumption, with source and date. |
| **Scale** | From headers and notes ("in thousands", "₹ lakh", "₹ Cr", "USD m", "'000"). Indian units: lakh = 10⁵, crore = 10⁷. Reuses the Phase 4B number parser. Applied once, recorded on the fact. Conflicting scale hints → issue. |
| **Sign** | Parentheses and trailing minus mean negative. Expense lines are normalised to positive cost magnitudes with an explicit `sign_convention` field, so `revenue − cogs` never double-negates. |
| **Labels → line items** | Through the taxonomy aliases. Unmapped labels are kept as `unmapped:<label>` and listed for analyst mapping. An analyst mapping is a recorded, versioned decision (an event), never a silent rename. |
| **Tax treatment** | Revenue labelled gross of GST/VAT or net is recorded (`tax_inclusive: true/false/unknown`). Mixing them in a comparison is an issue. |

### 2.3 Taxonomy (`finance/taxonomy.py`, playbook-extensible)

The line-item hierarchy (consumer base), each item with aliases, sign, period nature (flow / stock) and its parent:

- **Revenue:** gross sales → discounts → returns and refunds → **net revenue**. Splits by **channel** (D2C web, D2C app, marketplace, quick commerce, modern trade, general trade, export), **product/category** and **geography**.
- **Cost of goods sold:** materials, packaging, inbound freight, contract manufacturing.
- **Gross profit.**
- **Variable costs:** fulfilment / warehousing, outbound logistics, payment gateway, marketplace commission, packaging (if not in COGS).
- **Marketing:** performance (paid), brand, influencer, other.
- **Opex:** employee, rent, technology, G&A, other.
- **EBITDA**, D&A, interest, tax, **net income**.
- **Balance sheet:** cash and equivalents, receivables, inventory (raw / WIP / finished), payables, debt, equity.
- **Cash flow:** CFO, capex, CFF (equity raised, debt).
- **Operating counts:** orders, new customers, active customers, repeat customers, units, SKUs, doors, headcount.

**Contribution-margin levels** are **playbook configuration, not code**. The default consumer definitions:
- **CM1** = net revenue − COGS (= gross profit);
- **CM2** = CM1 − fulfilment − outbound logistics − payment gateway − marketplace commission;
- **CM3** = CM2 − marketing.

DSG can redefine these per sector overlay. Each output records the definition version it used.

---

## 3. Revenue reconstruction and reconciliation across documents

### 3.1 Figure of record

For each (line item, scope, period, currency, tax treatment), **candidate figures** are all reported facts from every document. One is selected as the figure of record by a **documented precedence**:

1. audited financial statements (tagged `record` + audited flag);
2. management accounts / ledgers / order exports (`record`);
3. tax filings, bank statements (`record`; strong for specific lines);
4. data-room KPI sheets (`record`, operating);
5. third-party documents (`third_party`);
6. company presentations and narrative (`presentation` / `company_narrative`).

Within a tier, the **latest document version** and then the latest source date wins. The selection is itself recorded, with the reason, and the losing candidates are kept and linked.

- **Analyst override:** an analyst can select a different figure of record, with a reason. This is an event, never an overwrite (Phase 1 semantics).
- **Material conflict:** if candidates conflict materially (see tolerances), the figure of record is still chosen by precedence, but a **reconciliation item** is raised. If equal-tier sources disagree, the item becomes a coverage `verification_pending` (Phase 1 rule).

### 3.2 Reconstruction rules (each a registered formula with `basis = reconstructed`)

| Reconstruction | Requires |
|---|---|
| FY from 12 FM, or 4 FQ, or 2 FH, of the same fiscal year | **All** sub-periods present; partial sums are never annualised |
| FQ from 3 FM | All 3 months |
| LTM at a month | 12 consecutive FM |
| Discrete periods from YTD | The full YTD series |
| Net revenue from gross − discounts − returns | All three reported for the period |
| Gross profit from net revenue − COGS | Both, same period, scope and currency |
| Total from channel / product / geography splits | Splits declared **exhaustive** by the source (a "Total" row present) or by an analyst assertion |

### 3.3 Reconciliation checks (`finance/reconcile.py`)

Each check yields `pass | fail(variance, variance %) | not_checkable(missing inputs)`, using configurable tolerances. Defaults: 0.5% for identities within a document, 2% across documents, absolute floor 1 currency unit × scale.

| Check | Identity |
|---|---|
| Cross-document revenue | Figure of record vs each other candidate |
| Sum of parts | Σ channel / product / geography revenue = total |
| Period aggregation | Σ months = quarter = year (when both reported) |
| Gross profit | Reported GP = revenue − COGS |
| P&L bridge | Revenue − COGS − opex lines − D&A − interest − tax = net income; the **unexplained remainder** is reported |
| Orders × AOV | Implied revenue vs reported revenue (when AOV is reported independently) |
| Order export | Σ order-level net amounts per period vs reported net revenue, with the explicit treatment of tax, discounts and returns stated; differences itemised |
| Balance sheet | Assets = liabilities + equity |
| Cash roll-forward | Opening cash + CFO + CFI + CFF = closing cash |
| Deck vs records | Each presentation figure vs the figure of record (already a Phase 1 contradiction; now with variance) |

**Every failed check becomes:**
- a `fin_check` record;
- a reconciliation information request (Phase 1 coverage);
- once materiality is applied, a decision-relevant issue for Phase 7.

---

## 4. Calculation specifications

**Formula registry.** Each formula is registered as:

```
id, version, name, output_unit, definition (human), expression,
inputs: [{role, line_item | metric, period_rule, scope_rule, basis_allowed, min_history, min_sample}],
preconditions, rounding, interpretation_notes, not_to_be_confused_with
```

**Shared rules:**
- **Division:** a zero or negative denominator, where not meaningful, gives `unavailable(reason)`, never ∞ or 0.
- **Rounding:** only at presentation; stored values keep full precision (Decimal context precision 28) and record the rounding used for display.

### 4.1 Revenue and growth

| Metric | Formula | Strict requirements |
|---|---|---|
| Growth (YoY / QoQ / MoM) | `R_t / R_{t−1} − 1` | Same line item, scope, currency, tax treatment and period type; consecutive periods; `R_{t−1} > 0` |
| CAGR | `(R_end / R_start)^(1/years) − 1` | ≥ 2 annual or LTM points ≥ 12 months apart; positive values |
| Run-rate | `R_month × 12` | Labelled **run-rate, not revenue**. **ARR only** for subscription revenue (playbook flag); otherwise "annualised run-rate" |
| Channel / product / geography mix | `R_scope / R_total` | Exhaustive splits (§3.2) |
| Concentration | top-1, top-5 share; HHI = Σ share² | Customer- or channel-level revenue |
| Revenue quality | repeat-customer revenue share; discount rate = discounts / gross sales; return rate = returns / gross sales; one-off share (analyst-tagged lines) | The specific lines; unavailable otherwise |

### 4.2 Margins and contribution

| Metric | Formula | Requirements |
|---|---|---|
| Gross margin | `GP / net revenue` | GP (reported or reconstructed) and net revenue, same period / scope |
| CM1, CM2, CM3 (absolute and %) | Per playbook definition (§2.3) | **Every** component line present for the period, or explicitly asserted zero / not applicable by an analyst (assumption, propagated). Missing component → unavailable |
| Contribution per order | `CM2 / orders` | Orders for the same period / scope |
| EBITDA margin | `EBITDA / net revenue` | EBITDA reported or reconstructed from the full P&L |
| Marketing intensity | `marketing / net revenue` | |

### 4.3 Unit economics: CAC, LTV, cohorts, payback

**Strictest area.** Each metric exists only with its named basis.

| Metric | Formula | Requirements and labelling |
|---|---|---|
| Blended CAC | `total marketing spend / new customers` | Same period. Label "blended (all marketing ÷ all new customers)" |
| Paid CAC | `performance marketing / paid-attributed new customers` | Attributed acquisition data; otherwise unavailable (never derived from blended) |
| AOV | `net revenue / orders` | Net revenue basis stated |
| Orders per active customer | `orders / active customers` | Same period |
| In-period gross profit per customer | (Phase 0 metric, kept) | Label "**not LTV**" |
| **Observed N-month LTV (cohort)** | Mean cumulative **contribution (CM2)** per acquired customer, from acquisition to month N, for cohorts **fully observed** to N | Cohort or order-level data with customer ids; contribution margin per period available; ≥ `min_cohort_size` customers (default 100, playbook-configurable); immature cohorts excluded and counted |
| **Projected LTV** | `Σ_{k=0}^{H} (contribution per active customer_k × retention_k) / (1 + r)^k` | **Only** with analyst assumptions for horizon H, discount rate r and the retention curve beyond observed data (or an explicit fitted model from observed cohorts, method recorded). Always `assumption_dependent`; labelled "projected" |
| LTV / CAC | `LTV_basis / CAC_basis` | The **same** customer definition, period and contribution basis on both sides; the output names both bases (e.g. "observed 12-month CM2 LTV ÷ blended CAC") |
| CAC payback (months) | Smallest m with cumulative contribution per acquired customer ≥ CAC | From observed cohort contribution; if not reached within observed data → "not reached within N observed months" (no extrapolation unless the projected-LTV assumptions exist, then labelled projected) |
| Simple payback (fallback) | `CAC / (monthly contribution per active customer)` | Labelled "simple, assumes no churn: **overstates** speed", always shown next to its caveat |
| Cohort retention (customer) | `active_in_month_k / cohort_size` | Cohort matrix (from a cohort table or derived from an order export: first order month = cohort) |
| Revenue retention | `revenue_k / revenue_0` per cohort; NRR / GRR for subscriptions | Same |

**Cohort construction** (from order exports) is deterministic:
- **Defined:**
  - customer key;
  - first-order month;
  - net amount per order (stated tax/discount treatment);
  - returns netted in the month recorded.
- **Recorded:** cohort maturity (months observed) and right-censoring, plus the count of excluded orders (missing customer id, test orders, negative totals) with their reasons.
- **Privacy:** customer ids are hashed at ingestion; raw ids are not stored in calculation records.

### 4.4 Working capital, burn, runway, cash conversion

| Metric | Formula | Requirements |
|---|---|---|
| DSO | `avg receivables / revenue × days` | Opening and closing balance at period ends (or reported average); `days` = days in period |
| DIO | `avg inventory / COGS × days` | Same |
| DPO | `avg payables / COGS × days` (purchases if reported) | Same, with basis named |
| Cash conversion cycle | `DIO + DSO − DPO` | All three on the same period |
| Inventory turns | `COGS / avg inventory` | |
| Inventory ageing | Bucket shares from an ageing report | Ageing table; never estimated |
| NWC and ΔNWC | `receivables + inventory − payables`; difference between period ends | Same dates |
| Monthly net burn | Preferred: `−(CFO + capex)` per month from the cash flow statement. Otherwise from dated cash balances: `(cash_start − cash_end) / months`, **adjusted for financing inflows** when the cash flow statement shows equity or debt raised in the window (otherwise "unadjusted"). **Never from net income.** | Method recorded |
| Gross burn | Monthly operating cash outflow | Cash flow detail |
| Runway (months) | `cash at date / monthly net burn` | Cash dated, burn from the same window. Variants (labelled): **as reported**, **with committed round proceeds** (proceeds = analyst / term-sheet input), **scenario** (from §5) |
| Burn multiple | `net burn / net new revenue (same period)` | Positive revenue growth |
| Cash conversion | `CFO / EBITDA` | Both reported or reconstructed |
| Capital efficiency | `revenue (LTM) / total equity raised to date` | Funding history (reported) |
| Break-even revenue | `fixed costs / CM3 %`; orders to break even `= fixed costs / (CM3 per order)` | Fixed-cost lines as classified by the taxonomy, or analyst-classified (assumption, propagated) |

---

## 5. Scenario modelling and sensitivity analysis (`finance/scenario.py`)

### 5.1 Driver model

**Base period.** The latest complete historical period, built from figures of record (reported or reconstructed only).

**Drivers**, each a named, unit-typed variable:
- revenue growth by channel;
- AOV and orders;
- gross margin;
- variable cost ratios per CM component;
- marketing spend or CAC with new-customer targets;
- retention curve;
- opex by line (fixed growth or headcount-driven);
- capex;
- working-capital days (DSO / DIO / DPO);
- funding events.

**Projection.** Monthly (default) or annual. The deterministic recursion produces:
- P&L to EBITDA;
- cash flow (working capital from days, capex, funding);
- cash balance;
- runway;
- funding need: the first month cash < 0, and the minimum cash.

### 5.2 Scenarios

A **scenario** is a named, versioned set of driver values, each tagged by basis:
- `historical` (a calculated driver from actuals, e.g. trailing growth, with its formula and inputs);
- `management` (from management projections: `management_claim`, with source);
- `assumption` (an analyst value plus reason; class `hypothesis`).

Standard scenarios:
- **Management case**: the company's own projections, ingested as reported claims.
- **Base / bear / bull**: analyst-defined.

Nothing is filled automatically. A driver without a value makes the scenario **incomplete**, and outputs that depend on it are unavailable. There are no hidden defaults.

**Management projections check.** Implied growth, margin step-ups and CAC changes are compared with the historical trend and flagged above thresholds, e.g. "gross margin +12 pp in FY27 vs +2 pp historical". This feeds the red team (Phase 7).

### 5.3 Sensitivity

- **One-way (tornado):** each driver moves by ±x% or between analyst-set low and high values; the output delta is recorded and ranked.
- **Two-way grid:** any two drivers × any output, e.g. exit multiple × dilution → MOIC, or CAC × retention → runway.
- **Break-even search:** the driver value at which an output crosses a threshold (e.g. CAC at which payback = 12 months), by deterministic bisection to a stated tolerance.

All results are stored with the scenario version and the driver values used, so every grid cell is reproducible.

---

## 6. Valuation, dilution, ownership and investor returns

### 6.1 Cap table and instruments (analyst / document inputs, never inferred)

**Structured inputs:**
- holders;
- share classes: common and preferred series with liquidation preference multiple, participation, cap, seniority and conversion ratio;
- outstanding shares;
- options: granted, vested if known, and unallocated pool;
- warrants;
- convertibles and SAFEs: amount, valuation cap, discount, interest, conversion trigger, pre- or post-money SAFE.

**Sources:**
- reported, e.g. the cap table sheet in the data room (cell-referenced);
- or analyst-entered term-sheet values (`assumption` until the signed documents are in the data room).

### 6.2 Round mechanics

- **Price per share** = pre-money / pre-money fully-diluted shares (the definition of "fully diluted" is stated: includes or excludes the unallocated pool and the new pool).
- **Option pool shuffle:** a new or expanded pool counted in the pre-money (standard) or post-money; the method is selected, never defaulted silently.
- **SAFE and note conversion:** at min(cap price, discounted round price), for pre-money and post-money SAFE mechanics separately. Conversion shares are computed exactly with Decimal; fractional-share rounding follows a stated rule.
- **Outputs:**
  - post-money;
  - new shares by investor;
  - fully diluted ownership before and after;
  - effective dilution per existing holder.
- **Checks:** ownership sums to 100% exactly (Decimal), and post-money = pre-money + new money (+ converted instruments, where post-money SAFE conventions say so).

### 6.3 Future dilution and exit

**Future rounds.** A sequence of assumed rounds (size, pre-money, pool top-up) gives the projected ownership at exit, together with the dilution path table.

**Exit value.** One of:
- explicit (analyst);
- multiple × metric, where the metric is a figure of record or a scenario output, and the multiple comes from comparables (§6.4) or an analyst assumption.

**Liquidation waterfall.** Senior to junior, with non-participating preferred choosing max(preference, as-converted), participating preferred with or without a cap, then common. Distribution by holder is reproduced exactly.

### 6.4 Comparables (data only from sources)

- Comparable companies and transactions are **imported data** (CSV / analyst entry), each a `third_party_claim` with source and date. Apex fetches nothing in Phase 2.
- **Statistics:** n, mean, median, interquartile range, min and max. Exclusions are recorded with a reason (e.g. negative EBITDA multiple). The multiple chosen for a scenario records which statistic it came from.
- **No DCF by default** for early-stage consumer deals: it is an optional formula requiring explicit cash-flow projections and discount-rate assumptions, labelled accordingly.

### 6.5 Returns

| Output | Definition | Requirements |
|---|---|---|
| Gross proceeds to the fund | From the waterfall at exit | Cap table, exit value, preferences |
| Gross MOIC | `proceeds / total invested (initial + follow-ons)` | Dated investment cash flows |
| Net MOIC | After fund fees and carry | Fund-level fee/carry terms as **explicit assumptions** (decision D-P2-3); otherwise unavailable |
| IRR | XIRR on dated cash flows (actual/365) | Deterministic Decimal solver: bracketing + bisection to 1e-10, with a documented no-solution / multiple-root rule (unavailable with a reason) |
| Scenario matrix | MOIC and IRR for bear/base/bull × exit year × dilution path | §5 / §6.3 inputs |
| Sensitivity | Two-way MOIC grids (exit multiple × dilution; exit value × time) | |

---

## 7. Formula-level traceability

- **Every output is a statement.** A Phase 1 `ev_statements` row (`kind = fin_metric | fin_line | fin_assumption | fin_projection`, `basis` in attributes) has `derived_from` links to the **exact input statement versions**: reported facts, reconstructed facts, assumptions and other metrics.
- **Calculation record.** Each output also has one (`fin_calculations`), holding:
  - formula id and version, engine version;
  - an ordered list of input version ids with their roles;
  - assumption ids;
  - Decimal context;
  - full-precision result and display rounding;
  - `result_hash = sha256(formula@version, engine@version, [input version id + value…], [assumption id + value…])`.
- **Re-run check.** `GET /finance/calculations/{id}/recompute` recalculates from the stored inputs and asserts the identical hash. A mismatch is a defect, never silently accepted.
- **Explain.** `GET /finance/metrics/{id}/explain` returns the formula tree down to its leaves:
  - each leaf is a reported fact (with document, version, sheet!cell or page/paragraph, and the verbatim quote) or an analyst assumption (author, reason, time);
  - reconstructions show their components.

  This is what the report (Phase 3) renders as footnotes and appendices.
- **Idempotency.** Idempotency and versioning follow Phase 1 exactly:
  - content-hash identity;
  - a new output version only when inputs or formula change;
  - assumption changes produce new versions of dependent outputs, never in-place edits;
  - a per-deal lock;
  - no events on no-ops.

---

## 8. Missing-data handling, validation rules and error detection (`finance/validate.py`)

### 8.1 Missing data

- **Unavailable outputs** carry `missing: [{role, line_item, period, reason}]`. They feed:
  - Phase 1 coverage (`analysis_incomplete` with exact inputs);
  - a prioritised information request (e.g. "Provide monthly fulfilment cost FY2025 to compute CM2").
- **Partial data** is never extrapolated. E.g. 9 of 12 months gives no FY figure; a YTD figure is reported as YTD.
- **Assumptions** are entered only through the API, with a value, unit, reason and author:
  - recorded as `hypothesis` / `assumption`;
  - visible in every dependent output (`assumption_dependent`);
  - listed in the report's assumptions appendix.

### 8.2 Validation rules (each becomes a `fin_check` with severity)

| Rule | Detects |
|---|---|
| Unit and currency mismatch in a formula | Mixed USD/INR, count vs currency |
| Period mismatch | FY vs FM inputs; different fiscal year ends |
| Scale anomaly | A figure 1,000× or 100,000× off its identity partners or history (thousands vs units; lakh vs crore) |
| Sign anomaly | Negative revenue, counts or inventory; expense recorded as income |
| YTD confusion | Monotonic cumulative series labelled as discrete periods |
| Totals not summing | §3.3 identities |
| Impossible values | Margins > 100%, retention > 100% (customer), negative orders, conversion > 100% |
| Discontinuities | Period-over-period changes beyond configurable bounds (flagged for review, never corrected) |
| Duplicates | The same figure from the same cell imported twice; overlapping tables |
| Stale data | Latest period older than the playbook threshold (Phase 1 freshness) |
| Precision noise | Values that differ only by rounding treated as consistent (tolerance), not contradictions |

**Severity** (`blocking | material | minor | info`) maps to Phase 1 decision impact. A blocking check prevents any dependent output from being shown without its flag.

---

## 9. Data model changes (one additive migration)

All new tables are tenant- and deal-scoped and **append-only**: SELECT/INSERT grants plus a trigger, as in Phase 1. Expected-grants catalog entries are added.

| Table | Holds |
|---|---|
| `fin_tables` | Structured tables extracted at ingestion: document version, sheet, range, header map, cells (value, number format, formula, cell ref), detected statement type plus confidence, content hash |
| `fin_facts` | Structured index of every financial statement version: line item, scope type / value, period type / start / end, fiscal year end, currency, scale applied, tax treatment, sign convention, `basis`, source tier, cell ref |
| `fin_record_selections` | Figure-of-record decision per (line item, scope, period, currency): chosen fact, candidates, rule or analyst reason |
| `fin_checks` | Reconciliation and validation results: check id, period / scope, status, variance, tolerance, inputs, severity, assessment id |
| `fin_calculations` | Calculation records (§7) |
| `fin_scenarios`, `fin_scenario_drivers` | Scenario versions and driver values: basis, unit, period, source / assumption id |
| `fin_projection_runs` | Projection outputs per scenario version: compact JSONB time series plus hash; key outputs also as statements |
| `fin_cap_tables`, `fin_securities`, `fin_rounds` | Cap table versions, instruments and terms, round definitions (reported or assumption, with sources) |

**Phase 1 tables are unchanged.**
- New statement `kind`s are `fin_line`, `fin_metric`, `fin_assumption`, `fin_projection`.
- `basis` lives in `ev_statement_versions.attributes` and is indexed through `fin_facts`.
- A new `ev_sources.kind`, `structured_import`, already exists for CSV comparables and cap tables.

**Playbook additions.** These are configuration, not code:
- `finance` section: CM definitions, tolerances, min cohort size, period-change bounds, freshness, ARR applicability, taxonomy alias extensions;
- coverage requirements for financial completeness, e.g. "CM2 computed for the last FY".

## 10. Dependencies

**No new third-party dependencies are required.**
- **Decimal / Fraction:** Python standard library.
- **XLSX:** openpyxl (already pinned).
- **CSV:** standard library.
- **IRR / XIRR:** an in-house deterministic Decimal solver (§6.5), rather than `numpy-financial`. This avoids float non-determinism and a dependency.
- **Not used:** pandas (not needed; adds floats).
- **Optional later:** OCR and PDF table extraction (Tesseract, pdfplumber) remain the separate decision in the platform plan; Phase 2 does not depend on them.

**Resources.** All calculations are in-process and CPU-light. The largest workload is cohort construction from order exports. The design target is 1M order rows in under a minute locally, streaming CSV with a constant-memory per-cohort aggregation.

## 11. Synthetic test plan

**All data is fictional.** Every golden expected value is computed by a **separate reference implementation** (`tests/finance/refimpl/`, `fractions.Fraction`, written independently of `finance/`), never by the engine under test.

### 11.1 Gold financial packs (fictional companies)

| Pack | Content | Exercises |
|---|---|---|
| **F1 Harbourline Snacks (clean D2C)** | 24 monthly P&Ls (CSV + XLSX), balance sheet at 4 quarter ends, cash flow, order export (~5,000 orders, hashed customer ids), cohort table, simple cap table | Normalisation; every reconstruction; all margins and CM levels; blended CAC; observed LTV; payback; working capital; burn; runway; break-even; base/bear/bull; sensitivities; a priced round; MOIC/IRR |
| **F2 Kestrel Botanicals (conflicting & restated)** | Deck vs management accounts vs "audited" FY; quarterly sums ≠ annual; one sheet in ₹ '000 and another in ₹ lakh; a YTD column; an unexplained P&L remainder; a restated v2 workbook | Figure-of-record precedence; reconciliation variances; scale and YTD detection; versioned re-runs (Phase 1 idempotency) |
| **F3 Pallas Pet Co. (missing inputs)** | No orders, no marketing split, no cash flow, 9 of 12 months of one FY | Unavailable outputs with exact missing lists; no annualisation; assumption-dependent scenario labelling; information requests |
| **F4 Saffron Lane Foods (Indian conventions)** | INR, FY ending March, lakh/crore, GST-inclusive and net revenue, marketplace commission lines | Fiscal calendar; scale; tax-treatment mismatch check; CM2 with marketplace fees |
| **F5 Orion Brew (cap table complexity)** | Common + Series Seed preferred; a post-money SAFE (cap + discount); a pre-money SAFE; an option pool top-up in the pre-money; 1x non-participating preferred and a participating series; two assumed future rounds; three exit cases | Conversion maths; option pool shuffle; waterfall; dilution path; gross MOIC; XIRR (including a no-solution case) |

### 11.2 Test types

- **Formula unit tests.** Every formula: normal case, each missing input (→ unavailable with that input named), zero/negative denominators, unit / period / currency mismatch (→ refused), boundary values.
- **Golden tests.** The engine outputs for F1–F5 equal the reference implementation exactly (Decimal vs Fraction compared at full precision, then display rounding).
- **Property tests** (hypothesis is not a dependency, so these are hand-rolled generators with fixed seeds):
  - sum of parts;
  - period aggregation;
  - scale invariance (×1000 inputs → ratio outputs unchanged);
  - permutation invariance (input order);
  - monotonicity (higher exit → higher or equal MOIC; more dilution → lower ownership);
  - cap-table conservation (Σ ownership = 1);
  - waterfall conservation (Σ distributions = exit proceeds).
- **No fabrication:** removing any single input from F1 makes exactly its dependent outputs unavailable. None becomes 0, none silently falls back.
- **Determinism and reproducibility:**
  - running twice gives identical result hashes;
  - `recompute` reproduces every stored hash;
  - a different process or session gives the same hashes.
- **Traceability:** for every output in F1–F5, `explain` reaches only reported facts (with cell / quote) or named assumptions, and no dangling inputs.
- **Idempotency (Phase 1 standard):** the same pack projected twice gives zero new versions, links, events or checks. A changed workbook gives new versions only for affected facts and outputs, plus the document-revision comparison.
- **Validation:** each planted error in F2 / F4 is detected with the expected rule and severity. Clean packs (F1) produce no false positives.
- **API:** tenancy, roles, assumption entry audit, override audit, immutability (UPDATE/DELETE refused).

### 11.3 Acceptance criteria (Phase 2 is done when all hold)

1. All gold-pack outputs equal the independent reference implementation exactly. Golden numeric mismatches: **0**.
2. Every planted F2 / F4 error is detected (recall 100%), and F1 has 0 false-positive checks.
3. Every output has a calculation record. `recompute` reproduces 100% of the hashes, and `explain` reaches source leaves or named assumptions for 100% of outputs.
4. The no-fabrication suite passes: 0 outputs computed from missing inputs, 0 implicit zeros.
5. Every assumption-dependent output is flagged, and the flag propagates through every downstream output (tested).
6. Idempotency counts are reported before and after (Phase 1 table format): zero new records on identical re-runs.
7. The full backend suite and unit tier pass. Migration upgrade, downgrade, re-upgrade and `alembic check` are clean. GitHub CI is green on the final code commit.
8. `docs/PHASE2_RESULTS.md` is filled from actual outputs only.

## 12. Implementation sequence (each step ends with tests; stop points marked ■)

| Step | Scope | Depends on |
|---|---|---|
| 2.1 | Migration (fin_* tables, grants, triggers); `finance/` package skeleton; Decimal context; formula registry; calculation records and hashing; persistence boundary with Phase 1 idempotency | Phase 1 |
| 2.2 | Structured table extraction at ingestion (XLSX/CSV); normalisation (periods, fiscal calendar, currency, scale, sign, tax); taxonomy and label mapping; reported facts with cell refs | 2.1 |
| 2.3 | Figure of record, reconstruction rules, reconciliation checks, validation rules; financial coverage requirements and information requests ■ | 2.2 |
| 2.4 | Revenue, growth, margins, CM levels, opex/EBITDA, working capital, burn, runway, cash conversion, break-even | 2.3 |
| 2.5 | Order export → cohorts; CAC variants; observed LTV; projected LTV (assumption-only); payback; retention ■ | 2.4 |
| 2.6 | Scenario driver model, management-case ingestion and plausibility flags, projections, one-way and two-way sensitivities, break-even search | 2.4 |
| 2.7 | Cap table, instruments, round mechanics, SAFE/note conversion, dilution path, waterfall, exit values, comparables statistics, MOIC/IRR, return grids ■ | 2.1, 2.6 |
| 2.8 | API (`routes/v2_finance.py`), explain/recompute, assumption and override audit, integration with diligence projection (record precedence over LLM figures) | 2.3–2.7 |
| 2.9 | Gold packs F1–F5 with the reference implementation, full verification, docs, CI ■ (final review) | all |

The ■ stop points are where I would report intermediate results for your review, if you want checkpoints inside Phase 2. Otherwise only 2.9.

## 13. Decisions requested before implementation

| # | Decision | Recommendation |
|---|---|---|
| D-P2-1 | Default contribution-margin definitions (CM1 / CM2 / CM3 components) for DSG consumer deals | As in §2.3; DSG to confirm or edit (playbook configuration) |
| D-P2-2 | Figure-of-record precedence order and default tolerances (0.5% within a document, 2% across documents) | As in §3.1 / §3.3 |
| D-P2-3 | Fund-level assumptions for net MOIC (management fee, carry, hurdle) | Leave net MOIC unavailable until DSG provides them; gross MOIC and IRR only |
| D-P2-4 | Minimum cohort size and LTV horizon / discount-rate conventions for projected LTV | Min cohort 100; projected LTV only on explicit analyst assumptions per deal |
| D-P2-5 | Fully diluted definition and option-pool shuffle default for round modelling | Must be chosen per round (no default); the UI and API force the choice |
| D-P2-6 | Whether DCF is in scope | Out of scope by default; optional formula later |
| D-P2-7 | Checkpoints inside Phase 2 (■) or a single review at the end | Checkpoints at 2.3, 2.5 and 2.7 |

## 14. Known limitations (stated up front)

- **Tables only.** Phase 2 extracts structured data from XLSX/CSV and text-layer tables. Scanned PDFs and image tables need OCR (a separate decision).
- **Bad inputs stay bad.** Deterministic arithmetic is only as good as its inputs. Phase 2 detects inconsistencies; it cannot detect a consistent but false set of company records.
- **No FX conversion** without an analyst-supplied rate.
- **No new evidence.** Projections, scenarios and returns are explicit assumption-driven models. They are labelled as such and never presented as forecasts of fact.
- **Not semantic.** The Phase 1 caveats still apply to anything extracted from narrative text.
