# Real-deal validation framework

The purpose is to find out whether Apex reproduces, improves on or misses the analysis of an investment the team
has already completed. Run a past deal, with sanitised data, through Apex, then compare the IC report with the memo
the team actually wrote.

**Status: framework ready, validation NOT performed.** No real deal data has been used. The tooling has only been
exercised on a fictional memo (see `docs/validation/example_dry_run_synthetic.md`).

## 1. Authorisation (before anything is uploaded)

| Requirement | Who | Recorded where |
|---|---|---|
| Written approval to use this deal for internal validation | A Partner | `deal.authorisation_ref` in the memo extraction. The tool refuses to run without it. |
| The deal is closed (invested or passed) and not under live negotiation | Deal lead | The same approval |
| Run in local mode only: `APEX_LLM_MODE=test` and the mock worker | Operator | `scripts/apex_local.sh preflight` must pass |
| If live AI is wanted: separate written authorisation naming the provider and the deal | A Partner | `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED=true` is set only for that run |
| No live consumer collection for this deal unless separately approved within the existing limits | A Partner | Collection policy approval record |

## 2. Inputs

| # | Document | Required | What Apex uses it for |
|---|---|---|---|
| 1 | Monthly MIS / management accounts workbook (P&L lines, marketing, orders, customers, cash), at least 12 months | **Yes** | Financial ingestion, unit economics (CM1/2/3, CAC, AOV), burn and runway, gross-to-net |
| 2 | Pitch deck or company overview as it was at the time of the memo | **Yes** | Document intelligence and evidence: management claims, TAM claim, positioning |
| 3 | Audited or provisional financial statements (P&L, balance sheet, cash flow) | Recommended | Statement checks, cash bridge, verification of management figures |
| 4 | Cap table and the round's term sheet | Recommended | Cap table, dilution, liquidation preference waterfall, MOIC/IRR |
| 5 | Cohort or retention data (by acquisition month) | Recommended | Retention matrix, cohort LTV, payback |
| 6 | Channel or marketplace split, top-customer or top-SKU concentration | Optional | Concentration, channel economics |
| 7 | Market-sizing inputs the team used (segments, prices, frequencies, sources) | Optional | Bottom-up TAM/SAM/SOM and the claim check |
| 8 | Competitor list from the memo | Optional | Competitor register |
| 9 | Consumer evidence the team relied on (surveys, review exports), sanitised | Optional | Consumer intelligence through the manual import route |
| 10 | **The original IC memo** | **Yes**, for the comparison only; **do not upload it to Apex** | Filled into the memo extraction template (§4) |

Upload items 1–9 to a new Apex deal. Keep item 10 out of Apex, so the report can't copy the memo.

## 3. Sanitisation

Before upload:

1. **Company identity.** Replace the company name with a code name in every document, filename and sheet.
   Replace founder and employee names with roles ("Founder 1", "Head of Growth").
2. **Personal data.** Remove personal contact details, customer names, emails, phone numbers and addresses,
   including from review exports.
3. **Counterparties.** Remove bank account numbers, tax IDs and legal entity registration numbers. Replace named
   counterparties (lenders, landlords, key suppliers) with roles, unless the name is material and approved.
4. **Numbers stay unchanged.** The test compares numbers, so scaling or perturbing them invalidates it. If numbers
   must be disguised, apply the **same** multiplier to every currency figure in every document *and* in the memo
   extraction, and record the multiplier in the approval (not in the repository).
5. **Storage.** Keep originals, sanitised copies, the memo extraction and the comparison output **outside the
   repository**. The comparison tool refuses paths inside it. Local Apex stores uploads in `STORAGE_LOCAL_DIR`,
   outside the repository.

## 4. Extracting the memo

1. Copy `docs/validation/memo_extraction_template.yaml` to a folder outside the repository.
2. Fill it in from the memo only, with page references:
   - recommendation and rationale;
   - every financial metric the memo relies on, with its period;
   - thesis and counter-thesis points;
   - risks with the memo's severity;
   - diligence questions;
   - TAM/SAM/SOM with their basis;
   - competitors;
   - consumer insights.
3. For each text point, choose 1–3 distinctive keywords (alternatives separated by `|`). An Apex item counts as
   raising the point only if all the keywords appear in it.
4. Set `scale_to_apex` where units differ: memo in lakh, Apex in units → `100000`; memo in %, Apex as a ratio →
   `0.01`.

Someone other than the person who ran Apex should fill the extraction, to keep the keywords independent of the
output.

## 5. Running Apex on the deal

1. In local mode, create the deal with the round terms as they were at the time.
2. Upload documents 1–9 and wait until each is `ready`.
3. **Financials tab.** Ingest the MIS and run the analysis. Record any ingestion issues; don't fix the source
   files beyond sanitisation.
4. **Models.** Enter the cap table and exit scenarios, and the bottom-up market sizing if inputs exist, through the
   Model inputs screen or the API.
5. **Market tab.** Add competitors only from the deal's own documents.
6. **Consumer evidence.** Import it only if the team had it (item 9).
7. **Risks tab.** Adopt the rule suggestions an analyst agrees with, and record which were rejected and why.
8. **Diligence.** Run the diligence workflow. It is the only source of thesis pillars: without it, thesis coverage
   is 0 by construction.
9. **IC report.** Generate it, evidence-only and/or model, then complete the review and decision steps.
10. **Comparison.** Run:

    ```bash
    cd backend && python -m scripts.memo_compare --report <report id> --memo /outside/repo/memo.yaml --out /outside/repo/out
    ```

## 6. How the memo maps to Apex

| Original memo section | Apex IC report section | Compared by |
|---|---|---|
| Recommendation | Recommendation (rules-based) and the recorded IC decision | Exact category |
| Executive summary / thesis | §1 Investment opportunity and thesis; §14 Thesis | Keyword coverage of thesis points |
| Key risks / counter-thesis | §12 Risks, red-team objections; §14 Counter-thesis; risk register (X#) | Keyword coverage; Apex-only risks listed for judgement |
| Financial performance | §8 Financial performance (facts F#, calculations K#) | Value agreement within 2% per metric and period |
| Unit economics | §9 Unit economics (CM1/2/3, CAC, AOV, LTV, payback) | Value agreement |
| Market size | §4 Market (bottom-up TAM/SAM/SOM, claim check) | Ratio memo ÷ Apex; claim-check flag |
| Competition | §5 Competitive landscape (competitor register R#) | Name presence; Apex-only competitors |
| Consumer / customer insight | §6–7 Consumer intelligence | Keyword coverage |
| Open diligence questions / conditions | §15 Top five questions (P#), information requests, conditions | Keyword coverage |
| Valuation and returns | §13 Valuation and returns (cap table, waterfall, MOIC/IRR) | Value agreement, if the memo states them |

## 7. Reading the result

The comparison writes `comparison.md` and `comparison.json`. Each dimension has an **Analyst judgement** column,
which must be filled before any conclusion. A reviewer classifies every difference:

| Code | Meaning |
|---|---|
| A-correct | Apex is right; the memo was wrong or out of date |
| M-correct | The memo is right; Apex was wrong. **This is a defect: log it with the item id** |
| INPUT | They differ because of inputs (a different period, scope or definition); not an error |
| MISSING | Apex lacked the information; it was not in the documents given to it |
| NOISE | An Apex-only finding that adds nothing |
| ADDED | An Apex-only finding that the team agrees is a valid additional point |

**Suggested acceptance thresholds** for calling the product validated on a deal. They are proposals: adjust them
before the first run, not after.

| Measure | Threshold |
|---|---|
| Financial metrics: agree or INPUT | ≥ 90% |
| M-correct financial differences | 0 |
| Memo risks raised | ≥ 80%, and every memo risk rated *high* raised |
| Memo diligence questions raised | ≥ 70% |
| Apex-only risks judged NOISE | ≤ 30% of Apex-only risks |
| Unsupported claims presented as fact | 0 (Apex labels management claims; check none is shown as a verified fact) |
| Recommendation | Same category, or a difference the reviewers accept as explained by the rules (for example, an unmitigated critical risk) |

Validate on at least **three** deals, including at least one the team passed on.

## 8. Report template

For each deal, keep this outside the repository:

1. Deal code name, memo date, authorisation reference, sanitisation sign-off.
2. The documents given to Apex (filenames, sanitised), plus anything withheld and why.
3. `comparison.md` with the judgement column filled.
4. Defects found (M-correct), each with an Apex item id and a reproduction.
5. Additional insights (ADDED), with the item id.
6. Time taken: Apex end to end compared with the original memo effort, if known.
7. Verdict against the thresholds in §7.

Only aggregated, non-identifying results (rates and defect descriptions without deal data) belong in the
repository.
