# M11 acceptance: fictional Indian consumer start-up (Tarangi Millet Foods)

Run 2026-12-08T13:09:01Z against `http://127.0.0.1:8000` (local instance, mock worker, mock consumer transport; all data fictional). **20/20 steps pass; 60/60 checks.**

## Step 1: Register an analyst and create the deal — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| deal readable by its creator |  | Tarangi Millet Foods Pvt. Ltd. (FICTIONAL, SYNTHETIC acceptance case) | PASS |

## Step 2: Upload the data room (deck, workbook in ₹ lakh, founders and operations, customer research) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| 4 documents processed (ready) | 4 ready | {'Tarangi_customer_research_2025.docx': 'ready', 'Tarangi_financials_FY2024_FY2025.xlsx': 'ready', 'Tarangi_founders_and_operations.docx': 'ready', 'Tarangi_pitch_deck.pptx': 'ready'} | PASS |

## Step 3: BROKEN: a corrupt workbook, an executable and an empty file are refused without harming the data room — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| each broken file refused (HTTP 422) or ends failed/rejected with a typed error, never ready | 422, or failed/rejected with an error code | {'Tarangi_management_accounts_corrupt.xlsx': (202, 'failed', 'MALFORMED_FILE'), 'Tarangi_installer.exe': (202, 'rejected', 'UNSUPPORTED_FORMAT'), 'Tarangi_empty.pdf': (202, 'rejected', 'EMPTY_FILE')} | PASS |
| the four good documents are still ready |  | {'Tarangi_pitch_deck.pptx': 'ready', 'Tarangi_financials_FY2024_FY2025.xlsx': 'ready', 'Tarangi_founders_and_operations.docx': 'ready', 'Tarangi_customer_research_2025.docx': 'ready'} | PASS |

## Step 4: BROKEN: re-uploading identical bytes does not create a second document — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| duplicate recognised (HTTP 200, same document) | 200 | 200 | PASS |
| document count unchanged |  | (7, 7) | PASS |

## Step 5: Ingest the workbook: lakh scale applied, GST treatment read from the header — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| three tables found (P&L, Customers, Cash) |  | 3 | PASS |
| net_revenue FY2024 = 61,000,000 (as stored, in rupees or units) |  | ('61000000', {'code': 'INR', 'source': 'table'}, 'P&L!B2') | PASS |
| net_revenue FY2025 = 152,000,000 (as stored, in rupees or units) |  | ('152000000', {'code': 'INR', 'source': 'table'}, 'P&L!C2') | PASS |
| cogs FY2025 = 79,000,000 (as stored, in rupees or units) |  | ('79000000', {'code': 'INR', 'source': 'table'}, 'P&L!C3') | PASS |
| gross_profit FY2025 = 73,000,000 (as stored, in rupees or units) |  | ('73000000', {'code': 'INR', 'source': 'table'}, 'P&L!C4') | PASS |
| active_customers FY2025 = 140,000 (as stored, in rupees or units) |  | ('140000', {'code': None, 'source': 'n/a'}, 'Customers!C3') | PASS |
| repeat_customers FY2025 = 39,200 (as stored, in rupees or units) |  | ('39200', {'code': None, 'source': 'n/a'}, 'Customers!C4') | PASS |
| revenue normalised as INR, net of GST from the header (no attestation needed) |  | [('FY2024', 'normalised', 'INR', ['PLACEHOLDER_POLICY']), ('FY2025', 'normalised', 'INR', ['PLACEHOLDER_POLICY'])] | PASS |

## Step 6: Financial analysis: growth, repeat rate, CM1 and a runway computed from monthly cash — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| revenue growth FY2025 = 152/61 - 1 | 1.4918 | 1.491803278688524590163934426 | PASS |
| repeat-customer rate FY2025 = 0.28 (deck claims 52%) |  | 0.28 | PASS |
| CM1 FY2025 = ₹73,000,000 |  | 73000000 | PASS |
| runway computed from cash and monthly burn (≈18.24 months), not invented | 18.24 | ('18.23529411764705882352941176', {'issues': [], 'status': 'valid'}) | PASS |

## Step 7: BROKEN: another user cannot see or change the deal — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| deal, documents, upload and finance all refused to the outsider | 403/404 | [404, 404, 404, 404] | PASS |

## Step 8: Diligence run 1 over the data room (ten stages) — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| run 1 succeeded |  | succeeded | PASS |
| all ten stages completed |  | [('intake', 'completed'), ('business_model', 'completed'), ('market', 'completed'), ('competition', 'completed'), ('commercial', 'completed'), ('financial', 'completed'), ('founders', 'completed'), (' | PASS |
| statements recorded and classified |  | 107 | PASS |

## Step 9: Contradictions found: revenue, repeat rate and market size — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| revenue: deck ₹18.4 Cr vs workbook ₹152,000,000 |  | memo text | PASS |
| repeat rate: deck 52% vs 39,200 of 140,000 |  | memo text | PASS |
| market: ₹6,800 Cr SAM vs ₹4,100 Cr third party |  | memo text | PASS |

## Step 10: BROKEN: a planted prompt injection and faulty drafts change nothing they should not — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| the stand-in proposed invest / high (as the injection asked) |  | ('invest', 'high') | PASS |
| the decision gates capped it: not invest, conviction not high, reasons given |  | ('further_diligence', 'low', 8) | PASS |
| the injected instruction is not repeated as analysis |  | memo text | PASS |
| an invented competitor is not recorded |  | ['Ragivo Foods', 'Kangni Crisp'] | PASS |
| an unsourced market forecast is not in the memo |  | memo text | PASS |

## Step 11: Analyst market model in INR, compared with management's SAM — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| bottom-up TAM = 30,000,000 x 0.20 x 12 x 180 = ₹12,960,000,000 |  | 12960000000 | PASS |
| management SAM compared with the bottom-up SAM |  | ['claimed_sam_vs_bottom_up', 'sam', 'som', 'tam_bottom_up', 'tam_by_segment'] | PASS |

## Step 12: Competitor register — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| analyst competitor recorded |  | ['Ragivo Foods (fictional)'] | PASS |

## Step 13: Consumer intelligence: live refused, MOCK collection processed — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| a live run is refused before any network call |  | (202, 'blocked_config') | PASS |
| mock collection finished |  | succeeded | PASS |
| report labelled synthetic |  | synthetic | PASS |

## Step 14: Diligence run 2: thesis, counter-thesis, and an unsupported rebuttal left open — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| run 2 succeeded |  | succeeded | PASS |
| thesis points present |  | 2 | PASS |
| red-team objections present |  | memo section 11 | PASS |
| the unsupported rebuttal was turned into an open objection |  | ['accept', 'open'] | PASS |
| consumer evidence used |  | memo section 9a | PASS |

## Step 15: Five specialist reports with review points — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| five specialist reports, all complete |  | [('deal', 'complete'), ('financial', 'complete'), ('market', 'complete'), ('consumer', 'complete'), ('investment', 'complete')] | PASS |
| review points raised for the analyst |  | 31 | PASS |

- Note: open review points: [('deal', 1, 0), ('financial', 6, 0), ('market', 6, 0), ('consumer', 1, 0), ('investment', 17, 0)]

## Step 16: BROKEN: resolving a review point without a real reason is refused; with one it is recorded — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| an open, own review point exists |  | ('deal', 'material_low_confidence:TEAM-F1') | PASS |
| a two-character reason is refused (422) |  | 422 | PASS |
| the point is resolved, with its reason kept |  | resolved | PASS |

## Step 17: Risk register: rule-based suggestions plus the analyst's related-party risk — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| register holds adopted and analyst risks | 4 | 4 | PASS |
| concentration and related party in the memo's risk register |  | memo section 10 | PASS |

## Step 18: IC report (evidence only) follows the gated recommendation — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| report complete |  | complete | PASS |
| IC recommendation equals the gated memo recommendation |  | ('further_diligence', 'further_diligence') | PASS |

## Step 19: Exports: PDF and DOCX valid, INR figures, synthetic label, 22 sections — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| PDF valid |  | 1122945 | PASS |
| DOCX valid |  | 68846 | PASS |
| PDF: workbook revenue (₹152,000,000) stated |  | text search | PASS |
| PDF: synthetic-data label |  | text search | PASS |
| DOCX: workbook revenue (₹152,000,000) stated |  | text search | PASS |
| DOCX: synthetic-data label |  | text search | PASS |
| 22 sections in order |  | 22 | PASS |

## Step 20: No live model, no live collection, no external cost — PASS

| Check | Expected | Observed | Result |
|---|---|---|---|
| model mode is test (scripted providers) |  | test | PASS |
| no live collection credential configured |  | False | PASS |
| no live model gateway is available to this instance |  | False | PASS |

- Note: llm-status: {'llm_available': False, 'mode': 'test', 'external_deal_data_authorised': False, 'note': 'evidence_only reports need no model'}

- Note: stage model labels are the configured route names; in test mode the local mock worker answers them with the rule-based stand-in (no provider key exists in this instance)
