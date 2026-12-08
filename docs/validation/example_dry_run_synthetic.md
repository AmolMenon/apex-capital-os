# Mechanics dry run of the comparison tool (synthetic)

**Fictional.** The company (Kesar Glow Naturals) and the "memo" are invented, to exercise `scripts/memo_compare.py` end to end on the synthetic beauty pack. This is not a validation result and says nothing about real-deal accuracy.

The memo extraction used is in `example_dry_run_memo_synthetic.yaml`. Findings from this dry run that matter for real validation:

- Thesis coverage is 0%: sector packs have no diligence run, and only the diligence workflow writes thesis pillars. A real validation must run the workflow (step 8 of section 5).
- CAC differs by 7%: the fictional memo used 300, while Apex computes 278 from the MIS (marketing / new customers). This is exactly the kind of difference a reviewer classifies (INPUT or M-correct).
- EBITDA is not computed by Apex from this MIS. That is a coverage gap to check on real data.

---


Comparison `memo-compare-1` · evidence pack `a4e43f25972d` · tolerance 2% · memo dated 2025-10-15 · authorisation synthetic dry run - no real deal · sanitised: True

Matches on text dimensions mean Apex raised the same point (keyword match), not that it reasoned the same way. Fill the *Analyst judgement* column before drawing conclusions.

## Summary

| Dimension | Result |
|---|---|
| Recommendation | memo `invest_with_conditions` vs Apex `further_diligence`: differs |
| Financial metrics agreeing | 50% (2/4; 1 differ, 1 not available) |
| Thesis points raised | 0% |
| Counter-thesis points raised | 100% |
| Memo risks raised | 50% (Apex-only risks: 5) |
| Memo diligence questions raised | 100% |
| Competitors in Apex register | 1/2 |
| Consumer insights raised | 100% |
| Unsupported claims in Apex | 2 |
| Items Apex could not establish | 5 |

## Financial metrics

| Metric | Period | Memo | Apex | Rel. diff | Status | Apex item | Analyst judgement |
|---|---|---|---|---|---|---|---|
| runway | as at 2025-09-30 | 15.2 | 15.2244 | 0.0016 | agrees | K92 | |
| burn | as at 2025-09-30 | 62.4 | 6240000 | 0.0000 | agrees | K91 | |
| cac | 2025-09 | 300 | 278 | -0.0733 | differs | K88 | |
| ebitda | FY2025 | -400 | — | — | not_computed_by_apex | — | |

## Thesis

| Memo point | Status | Apex items | Analyst judgement |
|---|---|---|---|
| Ayurvedic skincare brand with marketplace reach | missed_by_apex | — | |

## Counter-thesis

| Memo point | Status | Apex items | Analyst judgement |
|---|---|---|---|
| Market size overstated | raised_by_apex | X1, T1 | |

Raised by Apex but not in the memo (2): judge each as a valid additional finding or noise.

- [T2] CAC is measured but lifetime value is not: there is no cohort evidence that customers repay their acquisition cost.
- [T3] 2 financial figure(s) rest on management claims and none is verified against audited accounts or bank records.

## Risks

| Memo point | Status | Apex items | Analyst judgement |
|---|---|---|---|
| Market size claim not supported | raised_by_apex | X1, T1 | |
| Founder concentration | missed_by_apex | — | |

Raised by Apex but not in the memo (5): judge each as a valid additional finding or noise.

- [C3] Complaint theme 'value_pricing': 3 negative of 3 records mentioning it (3 authors; platforms {'reddit': 1, 'amazon': 1, 'instagram': 1}).
- [C4] Complaint theme 'consistency': 3 negative of 3 records mentioning it (3 authors; platforms {'reddit': 1, 'amazon': 1, 'instagram': 1}).
- [C5] Complaint theme 'returns_refunds': 1 negative of 1 records mentioning it (1 authors; platforms {'amazon': 1}).
- [T2] CAC is measured but lifetime value is not: there is no cohort evidence that customers repay their acquisition cost.
- [T3] 2 financial figure(s) rest on management claims and none is verified against audited accounts or bank records.

## Diligence questions

| Memo point | Status | Apex items | Analyst judgement |
|---|---|---|---|
| Cohort repeat evidence for LTV | raised_by_apex | P3 | |

Raised by Apex but not in the memo (10): judge each as a valid additional finding or noise.

- [U1] Do customers say they buy again? 9 of 48 analysed items (4 independent evidence units, 6 authors; sources {'reddit': 2, 'amazon': 6, 'instagram': 1}); support: anecdotal
- [U2] What do customers complain about? 14 of 48 analysed items (10 independent evidence units, 10 authors; sources {'reddit': 3, 'amazon': 8, 'instagram': 3}); support: adequate for a lead
- [U3] Is price raised as a barrier? 4 of 48 analysed items (3 independent evidence units, 3 authors; sources {'reddit': 1, 'amazon': 2, 'instagram': 1}); support: anecdotal
- [U4] Do customers say they are switching away? 4 of 48 analysed items (2 independent evidence units, 3 authors; sources {'reddit': 1, 'amazon': 2, 'instagram': 1}); support: anecdotal
- [U5] How do customers compare the brand with competitors? 21 of 48 analysed items (12 independent evidence units, 11 authors; sources {'reddit': 2, 'amazon': 17, 'instagram': 2}); support: adequate for a lead
- [U6] How much of the conversation is first-hand use? 4 of 48 analysed items (3 independent evidence units, 3 authors; sources {'reddit': 1, 'amazon': 2, 'instagram': 1}); support: anecdotal
- [P1] How does management answer the challenge that the market size claimed in the materials is not supported by the bottom-up estimate?
- [P2] What evidence resolves the risk 'Claimed market size is not supported by the bottom-up estimate' and what is the mitigation?
- [P4] How does management answer the challenge that 2 financial figure(s) rest on management claims and none is verified against audited accounts or bank records?
- [P5] Explain cm2 (2025-04 to 2025-09, 6 period(s)): not reported and therefore not deducted: marketplace_commission, marketplace_fees

## Consumer insights

| Memo point | Status | Apex items | Analyst judgement |
|---|---|---|---|
| Customers praise visible results | raised_by_apex | C6, C7, C8, C10, C22 | |

Raised by Apex but not in the memo (16): judge each as a valid additional finding or noise.

- [C2] Rule-based sentiment of the public sample: {'positive': 19, 'negative': 10, 'neutral': 19} (net sentiment 0.188); platform ratings: 30 ratings, average 3.67.
- [C3] Complaint theme 'value_pricing': 3 negative of 3 records mentioning it (3 authors; platforms {'reddit': 1, 'amazon': 1, 'instagram': 1}).
- [C4] Complaint theme 'consistency': 3 negative of 3 records mentioning it (3 authors; platforms {'reddit': 1, 'amazon': 1, 'instagram': 1}).
- [C5] Complaint theme 'returns_refunds': 1 negative of 1 records mentioning it (1 authors; platforms {'amazon': 1}).
- [C9] Repeat-purchase mentions: 9; switching/stopping mentions: 4.
- [C11] Reviews collected from Lumora Beauty (synthetic)'s listing: 15 (sentiment {'positive': 6, 'negative': 3, 'neutral': 6}, average rating 3.67).
- [C18] Public repeat-purchase signals: 9 records mention repurchase; 4 mention switching or stopping. These are leads only: confirm with cohort retention data.
- [C19] These findings come from SYNTHETIC demo data and carry no investment weight.
- [C20] 'value_pricing' is a recurring complaint theme (3 negative records, 3 independent authors, platforms: reddit, amazon, instagram). Verify against company complaint logs and return/refund data in diligence.
- [C21] 'consistency' is a recurring complaint theme (3 negative records, 3 independent authors, platforms: reddit, amazon, instagram). Verify against company complaint logs and return/refund data in diligence.
- [U1] Do customers say they buy again? 9 of 48 analysed items (4 independent evidence units, 6 authors; sources {'reddit': 2, 'amazon': 6, 'instagram': 1}); support: anecdotal
- [U2] What do customers complain about? 14 of 48 analysed items (10 independent evidence units, 10 authors; sources {'reddit': 3, 'amazon': 8, 'instagram': 3}); support: adequate for a lead
- [U3] Is price raised as a barrier? 4 of 48 analysed items (3 independent evidence units, 3 authors; sources {'reddit': 1, 'amazon': 2, 'instagram': 1}); support: anecdotal
- [U4] Do customers say they are switching away? 4 of 48 analysed items (2 independent evidence units, 3 authors; sources {'reddit': 1, 'amazon': 2, 'instagram': 1}); support: anecdotal
- [U5] How do customers compare the brand with competitors? 21 of 48 analysed items (12 independent evidence units, 11 authors; sources {'reddit': 2, 'amazon': 17, 'instagram': 2}); support: adequate for a lead
- [U6] How much of the conversation is first-hand use? 4 of 48 analysed items (3 independent evidence units, 3 authors; sources {'reddit': 1, 'amazon': 2, 'instagram': 1}); support: anecdotal

## Market sizing

| Measure | Memo | Memo basis | Apex bottom-up | Memo / Apex | Status |
|---|---|---|---|---|---|
| TAM | 300000000000 | fictional top-down | 66400000000 | 4.52 | differs |

Apex claim check [K105]: claimed_tam_vs_bottom_up 2026 computed = claimed 300000000000 vs bottom-up 66400000000 (ratio 4.5181); formula: claimed TAM / bottom-up TAM [warning: the claimed TAM is 4.5x the bottom-up estimate: treat it as unsupported until its method and inputs are provided]

## Competitors

- Lumora Beauty: in_apex_register
- Kama Ayurveda: missing_from_apex
- (Apex only) [R2] Generic Mass Skincare (synthetic) (indirect): Ayurvedic skincare; mass price tier; channels: Modern trade

## Unsupported claims in the Apex report

- [D2] round size (Series A, equity): 60000000 INR as recorded in the deal record
- [D3] pre money valuation (Series A, equity): 240000000 INR as recorded in the deal record

## Information Apex could not establish

- [C23] SYNTHETIC DATA: 48 of 48 records were produced by the mock Apify transport for a fictional brand. They are NOT real consumer evidence and must not be used for decisions.
- [C24] Publicly collected reviews and comments are NOT a representative sample of the customer base: they over-represent customers with strong opinions and the platforms that could be collected.
- [C25] Sentiment and themes are rule-based classifications (Rule-based lexicon v2 (English + common Hinglish cue phrases, negation-aware, clause-level complaint polarity). No sarcasm or irony detection, no paraphrase understanding, not calibrated 
- [C27] Sources that were not collected are listed by outcome: blocked by the collection policy or a spend limit (a deliberate decision, not a technical failure), not found, inaccessible, not supported, collection failed (technical) and not run. Th
- [C28] Ratings are shown as reported by each platform; no rating is inferred where a platform does not provide one.
