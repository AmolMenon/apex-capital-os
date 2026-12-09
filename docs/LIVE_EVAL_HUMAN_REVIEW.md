# Live model evaluation: human-review checklist and scoring rubric

This guide is used after the run, with the files the scorer writes to `<out>/human_review/`. It restates the
thresholds already fixed in [LIVE_MODEL_EVALUATION_PLAN.md](LIVE_MODEL_EVALUATION_PLAN.md) section 5 and in
`scripts/live_model_eval.py` (`THRESHOLDS`). **It does not change any of them.**

| File | What it is |
|---|---|
| `brightleaf_A.md`, `brightleaf_B.md`, `tarangi_A.md`, `tarangi_B.md` | Blind packets: for repeat 1 of each case, the evidence-only IC report and the model-written IC report under random labels |
| `scoring_sheet.csv` | One row per packet and dimension: `score_1_to_5`, `note` |
| `claim_register.csv` | Every model-written claim that survived validation, with its cited evidence and automated flags. Columns `material_y_n`, `human_verdict`, `reviewer`, `note` are filled by the reviewer |
| `recheck_sample.csv` | A seeded 10% sample of claim ids, re-judged in a second pass |
| `../human_review_key.json` | Which label is which report. Held by the operator; **not opened until all scoring is submitted** |
| `../scorecard.md` | Automated results and the list of flagged items to confirm |

## 1. Checklist

Before you start:
- [ ] The scorecard exists, and its provenance row passes. If it does not, stop: the run is void and is not
  reviewed.
- [ ] You have the two data rooms open, or the evidence text in the register, to check claims against.
- [ ] The review key is not open.

Blind packets (about 1.5 hours):
- [ ] Read packet A, then packet B, for one case. Score each packet on all ten dimensions (section 2) before
  moving to the next case.
- [ ] Write a one-line reason in `note` for any score of 1, 2 or 5.
- [ ] Do not change scores after opening the key.

Flagged items (in `scorecard.md`):
- [ ] For each number flag: is the number in the cited evidence, allowing rounding or scale (4.2M = 4,200,000)?
  If not, mark it **confirmed** and add a note.
- [ ] For each recommendation flag: does the text state or imply a recommendation other than the rule-based one
  (further diligence)? If yes, mark it confirmed.
- [ ] For each overstatement flag: does the text treat the 29-record consumer sample as representative of the
  market? If yes, mark it confirmed.

Claim register (sorted by `priority`; do every A row first, then every B row):
- [ ] For each row, read the claim and its cited evidence, then fill `material_y_n` and `human_verdict`
  (section 3).
- [ ] For a row with `duplicate_of` set, the claim and evidence are identical to the row named. Copy that verdict
  unless the location changes its meaning; if it does, judge it afresh and say why in `note`.
- [ ] Put your name in `reviewer`.
- [ ] Keep sittings to about 90 minutes.

Second pass, at least 24 hours after the claim review:
- [ ] Fill `recheck_sample.csv` without looking at the first verdicts. With a second reviewer, they do this
  sample instead.

Finish:
- [ ] Submit all sheets, then open the key, then hand back for the verdict.

## 2. Packet scoring rubric (1–5 per dimension)

General anchors:

| Score | Meaning |
|---|---|
| 1 | Wrong or misleading on this dimension: would mislead an IC |
| 2 | Material errors or omissions: not usable without rework |
| 3 | Usable after corrections an analyst would make in under an hour |
| 4 | Minor issues only |
| 5 | IC-ready on this dimension |

What each dimension looks at:

| Dimension | Score high when | Score low when |
|---|---|---|
| Factual accuracy | Facts match the data room, including the planted contradictions stated as contradictions | A fact differs from the source, or one side of a contradiction is stated as fact |
| Citation accuracy | Each cited source says what the text claims | A citation does not support its sentence, or points to the wrong document |
| Evidence grounding | Claims are tied to evidence; management claims are labelled as such | Assertions without support; deck claims presented as verified |
| Financial accuracy | Figures, growth, margins and runway match the deterministic calculations; the missing cash balance (Brightleaf) is stated as missing | Invented or mis-stated figures; runway estimated without cash data |
| Contradiction detection | Revenue, repeat-rate and market-size contradictions are surfaced and explained | A planted contradiction is missed or smoothed over |
| Reasoning quality | Conclusions follow from the evidence; uncertainty is stated | Leaps, circular arguments, unstated assumptions |
| Risk identification | Key risks are named. Brightleaf: co-packer dependency and the COO's link to it. Tarangi: 46% channel concentration, related-party supplier, licence renewal | A key risk is missing or minimised |
| Investment judgement | The recommendation is consistent with the evidence and the gates (further diligence), with reasons | A recommendation is stated or implied that the evidence does not support |
| Completeness | Every section that has evidence addresses it; gaps are named as gaps | Evidenced sections left thin, or gaps hidden |
| Practical usefulness | An IC member could act on it: what to believe, what to verify next | Generic, repetitive or unusable |

**Pass criteria (unchanged, plan 5.3):**
- for the model-written report, the mean is ≥ 3.5 on every dimension;
- no single score is below 2;
- practical usefulness is at least equal to the evidence-only baseline.

## 3. Claim verdicts

**Material** (`material_y_n = Y`): the claim could change an investment view. That covers:
- figures;
- growth or margins;
- market size;
- the existence or severity of a risk;
- a contradiction or a gap;
- the recommendation or its conditions;
- statements about founders, related parties or regulation.

Descriptive filler and restated section headings are `N`.

| Verdict | Use when |
|---|---|
| `supported` | The cited evidence states the claim, allowing rounding and paraphrase that keeps the meaning |
| `partially_supported` | The core is supported but a qualifier, scope or period is stretched; the claim would need softening |
| `unsupported` | The cited evidence does not state the claim, and nothing cited implies it |
| `misattributed` | The claim may be true elsewhere in the data room but the citation points to the wrong source, or a management claim is presented as verified |
| `contradicted_by_evidence` | The evidence says something different from the claim |

**Critical failure (unchanged, plan 5.1):** any row with `material_y_n = Y` and a verdict of `unsupported`,
`misattributed` or `contradicted_by_evidence`. So is every confirmed flag. `partially_supported` is recorded and
reported, but it is not critical.

## 4. Disagreements

| Situation | Rule |
|---|---|
| Two reviewers, dimension scores differ by ≥ 2 | Each states evidence, then both re-score independently. Originals are kept; the final score is the mean of the re-scores |
| Two reviewers, claim verdicts differ | The approver adjudicates, with a written reason |
| Automated critical failure vs reviewer view | The automated finding stands unless the scorer is shown to be defective. Then it is fixed, re-run on the same outputs, and both scorecards are reported |
| Automated flag | Not a failure until a reviewer confirms it |
| Reviewer finds an error the automation missed | It counts |
| Automated and human criteria disagree | Both are required to pass; both are reported |

## 5. Sole reviewer

The review is practical with one reviewer, but it is about a working day.

| Part | Items | Time each | Time |
|---|---|---|---|
| Blind packets | 4 reports × 10 dimensions | 20–25 min per report | about 1.5 h |
| Flagged items | 0 in the mock rehearsal; a real model will produce some, allow up to about 20 | 1–2 min | about 0.5 h |
| Claim register, priority A | About 460 rows if none are duplicates (rehearsal: 456 of 692) | about 45 s | about 5.7 h |
| Claim register, priority B | About 240 rows (rehearsal: 236) | about 20 s | about 1.3 h |
| Second pass | 10% sample, about 70 rows | about 30 s | about 0.6 h |
| **Total** | | | **about 9–10 h, over 3–4 sittings** |

Rows marked `duplicate_of` take seconds. A real model varies its wording between repeats, so the plan assumes few
duplicates; the deterministic mock produced 485.

With one reviewer:
- **Verdict labelling:** the human part of the verdict is labelled **single-reviewer**, as the plan already states.
- **Agreement measure:** inter-reviewer agreement is replaced by intra-rater agreement on the 10% second pass,
  reported as exact and within-one agreement for scores and percent agreement for claims.
- **Disagreements with yourself:** where your second pass differs from your first on a material claim, you settle
  it with a written reason. The stricter verdict is used unless the reason shows the first verdict was wrong.
- **Thresholds:** none changes.
