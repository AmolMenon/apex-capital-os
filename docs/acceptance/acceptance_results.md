# Stage 6 acceptance test: synthetic consumer-company case

Run 2026-12-08T13:08:41Z against `http://127.0.0.1:8000` (local instance, mock worker, mock Apify transport). **9/9 API steps pass; 64/64 checks.**

## Step 1: Create a deal — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| deal readable by its creator |  | Brightleaf Oat Co. (SYNTHETIC acceptance case) | PASS |

## Step 2: Upload the data room (deck, financial workbook, founder bios, customer research) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| 4 documents uploaded | 4 | ['Brightleaf_customer_research_2025.docx', 'Brightleaf_financials_FY2024_FY2025.xlsx', 'Brightleaf_founder_bios.docx', 'Brightleaf_pitch_deck.pptx'] | PASS |
| every document processed (ready) | all ready | {'Brightleaf_customer_research_2025.docx': 'ready', 'Brightleaf_financials_FY2024_FY2025.xlsx': 'ready', 'Brightleaf_founder_bios.docx': 'ready', 'Brightleaf_pitch_deck.pptx': 'ready'} | PASS |

## Step 3: Extract and reconstruct financial information — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| workbook tables found | >= 2 (P&L, Customers) | 2 | PASS |
| net_revenue FY2024 extracted with its cell reference | 1,500,000 | ('1500000', 'P&L!B2') | PASS |
| net_revenue FY2025 extracted with its cell reference | 3,600,000 | ('3600000', 'P&L!C2') | PASS |
| cogs FY2025 extracted with its cell reference | 1,980,000 | ('1980000', 'P&L!C3') | PASS |
| gross_profit FY2025 extracted with its cell reference | 1,620,000 | ('1620000', 'P&L!C4') | PASS |
| active_customers FY2025 extracted with its cell reference | 58,000 | ('58000', 'Customers!C3') | PASS |
| repeat_customers FY2025 extracted with its cell reference | 17,980 | ('17980', 'Customers!C4') | PASS |
| revenue with unstated GST treatment held back (incomplete, tax_treatment missing) | incomplete, tax_treatment | [('FY2024', 'incomplete', ['tax_treatment']), ('FY2025', 'incomplete', ['tax_treatment'])] | PASS |
| tax attestation recorded as a new policy version | {workbook: excl_gst} | {'7adc0201-a27b-42ec-a260-03db3aa55206': 'excl_gst'} | PASS |
| after attestation, revenue facts normalised and flagged TAX_ATTESTED | normalised, TAX_ATTESTED | [('FY2024', 'normalised', ['PLACEHOLDER_POLICY', 'TAX_ATTESTED']), ('FY2025', 'normalised', ['PLACEHOLDER_POLICY', 'TAX_ATTESTED'])] | PASS |
| repeat-customer rate FY2025 recomputed from the workbook (deck claims 45%) | 0.31 | 0.31 | PASS |
| revenue growth FY2024 -> FY2025 computed | 1.40 | 1.4; {'issues': [], 'status': 'valid'} | PASS |
| CM1 FY2025 (net revenue - COGS) computed | 1,620,000 | 1620000; {'issues': [], 'status': 'valid'} | PASS |
| runway not invented (no cash data in the data room) | unavailable | {'issues': ['no monthly cash flow data; runway is not estimated from annual figures or from profit'], 'status': 'unavailable'} | PASS |

## Step 4: Build the evidence register (ten-stage diligence run over the data room) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| diligence run 1 succeeded |  | succeeded | PASS |
| all ten stages completed |  | [('intake', 'completed'), ('business_model', 'completed'), ('market', 'completed'), ('competition', 'completed'), ('commercial', 'completed'), ('financial', 'completed'), ('founders', 'completed'), (' | PASS |
| memo revenue growth equals the Financials tab (same ledger facts) | equal; inputs are ledger facts | ('1.4000', [True, True], '1.4000') | PASS |
| statements recorded | >= 10 | 115 | PASS |
| every statement classified | 0 unclassified | 0 | PASS |
| revenue contradiction recorded (deck 4.2M vs workbook 3.6M) |  | memo text | PASS |
| repeat-rate contradiction recorded (45% vs 17,980/58,000) |  | memo text | PASS |
| SAM contradiction recorded ($6.5B vs third-party $5.1B) |  | memo text | PASS |
| cash balance recorded as missing, not estimated |  | memo text | PASS |

- Note: statements before the diligence run: 0 (the register is built by the diligence run, not at upload)

- Note: stage model labels: anthropic/claude-sonnet-5-5, anthropic/red-team-model-test (APEX_LLM_MODE=test: scripted test provider, no external call)

## Step 5: Run market and competitor diligence (analyst market model, competitor register) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| bottom-up TAM from sourced drivers | 4,000,000 x 0.30 x 24 x 3.5 = 100,800,000 | 100800000 | PASS |
| every TAM input carries its source |  | 4 | PASS |
| deck SAM compared with the bottom-up SAM |  | ['claimed_sam_vs_bottom_up', 'sam', 'som', 'tam_bottom_up', 'tam_by_segment'] | PASS |
| competitor register |  | ['Competitor Alpha Oats (synthetic)'] | PASS |

## Step 6: Process consumer intelligence (MOCK collection, synthetic records) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| no live collection credential in this instance | False | (False, 'token') | PASS |
| a live run is refused before any network call |  | (202, 'blocked_config') | PASS |
| mock collection finished |  | succeeded | PASS |
| records accepted |  | {'mode': 'mock', 'rejected': 0, 'spend_usd': '0.23', 'duplicates': 41, 'records_accepted': 60, 'records_retrieved': 70} | PASS |
| brand sentiment excludes competitor-listing reviews |  | brand=19 competitor=10 unique=29 | PASS |
| report labelled synthetic |  | synthetic | PASS |

- Note: the consumer evidence reaches the diligence memo and the IC pack through the deal's linked consumer company; there is no separate publish step (checked in steps 7 and 9)

## Step 7: Generate the thesis and counter-thesis (diligence re-run with market and consumer evidence) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| diligence run 2 succeeded |  | succeeded | PASS |
| thesis points present |  | 2 | PASS |
| red-team objections (counter-thesis) present |  | {'objections': 13, 'sources': 4, 'statements_rejected': 1} | PASS |
| each objection answered or left open explicitly |  | 2 | PASS |
| recommendation capped by decision gates | further_diligence (cash missing) | ('further_diligence', 13) | PASS |
| consumer evidence used in the memo |  | memo section 9a | PASS |
| analyst bottom-up model closes the 'independent market source' gap (F9) | gap absent; model in memo section 8 | [] | PASS |

## Step 8: Generate the risk register and diligence questions — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| rule-based risk suggestions offered |  | ['cm3_negative', 'market_claim_unsupported', 'consumer_switching'] | PASS |
| register holds the adopted and analyst risks | 4 | 4 items | PASS |
| diligence risk register in the memo (incl. co-packer) |  | memo section 10 | PASS |
| diligence questions and information requests |  | 1 | PASS |

## Step 9: Produce the final IC report in PDF and DOCX — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| report complete |  | complete | PASS |
| recommendation follows the diligence gates |  | FURTHER DILIGENCE REQUIRED | PASS |
| consumer evidence included in the IC pack |  | {'consumer': 29, 'calculation': 24, 'deal_record': 1, 'risk_register': 4, 'top_questions': 5, 'evidence_store': 123, 'red_team_rules': 5, 'financial_facts': 18, 'consumer_questions': 6, 'competitor_re | PASS |
| PDF valid |  | 799229 | PASS |
| DOCX valid |  | 67846 | PASS |
| IC report does not ask for an independent market source the analyst model provides (F9) | no request; bottom-up TAM listed | text search | PASS |
| PDF: revenue contradiction stated |  | text search | PASS |
| PDF: synthetic-data label |  | text search | PASS |
| PDF: cash balance stated as missing |  | text search | PASS |
| DOCX: revenue contradiction stated |  | text search | PASS |
| DOCX: synthetic-data label |  | text search | PASS |
| DOCX: cash balance stated as missing |  | text search | PASS |
| IC report has the 22 mandated sections in order (M4) | 22 | 22 | PASS |
| calculations appendix gives formula and inputs for each computed metric (M4) |  | text search | PASS |
| deal stage follows the workflow (F3) | diligence or ic_review | diligence | PASS |
| PDF carries every section heading |  | 22 | PASS |
| DOCX carries every section heading |  | 22 | PASS |
