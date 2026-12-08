# Semantic claim-to-evidence validation (M7)

Before M7, a citation was accepted when its quote existed verbatim in a stored, integrity-checked segment and shared
at least one meaning-bearing word with the claim (the lexical relevance screen, `diligence/relevance.py`). That
let through quotes that say the opposite ("churn fell" citing "churn did not fall"), quotes about something else
(the category's growth cited for the company's), and forward-looking statements cited as fact. M7 adds a
deterministic check of whether each quote **supports** its claim. Code: `backend/diligence/support.py`. Tests:
`backend/tests/test_semantic_support.py`. Labelled set: `backend/tests/evaluation/semantic_cases.py`.

**No model is used.** The check is rule-based and reproducible. It errs towards flagging for review over silent
acceptance, except that a rule which would *remove* a good citation must be precise. The zero
false-contradiction threshold below enforces that.

## Verdicts

| Verdict | Meaning | What happens to the citation |
|---|---|---|
| supports | none of the checks below fired | kept |
| qualified | the quote is forward-looking or conditional while the claim states a fact; it commits to less than the claim ("letter of intent" for "will list"); it covers part of a population while the claim covers all of it | kept; the claim is flagged (`forward_looking_as_fact`, `weaker_commitment`, `scope_overreach`) |
| misleading | the quote is about another subject (the category, industry average, a peer, a named competitor) or another period (FY2024 cited for FY2025) | removed (`citation_misleading`) |
| contradicts | negation mismatch over shared content ("grew" / "did not grow", "recurring" / "non-recurring"); opposite direction (rose/fell, widened/narrowed); antonym (profit/loss, positive/negative, signed/unsigned, active/expired, above/below, majority/minority) | removed; the claim is flagged `contradicted_by_citation` |
| unrelated | no shared meaning-bearing content | removed (as before) |

When several quotes are cited for one claim and two of them contradict each other, the statement is flagged
`citations_conflict`.

How the rules work: the claim is compared clause by clause with the quote clause that shares the most content.
Negation is scoped: a negator governs the next four words, so "grew 98% with no paid marketing" does not
contradict "grew 98%". Irregular verbs are lemmatised (grew → grow, fell → fall). A comparison ("sizes the market
lower") has its own axis and is not set against a trend ("growing 9% a year"). Phrasal "set up" and "broken down" are
not directions. Paraphrase groups were added to the relevance screen (coming back / buy again / reorder ~ repeat;
loses money / in the red ~ loss; headcount / staff / employees), as was splitting of hyphenated compounds
("cash-flow").

## Where it applies

- **Diligence stage validation** (`diligence/validate.py`): every model statement. The company's name and the
  competitors named in earlier stages are passed in. A statement whose numbers only a removed citation supported
  is rejected outright by the existing number rule. Validation reports count `citation_contradicts`,
  `citation_misleading` and each reason.
- **IC report composition** (`reports/ic/compose.py`): each cited item's text and source quotes are checked
  against the block. Citations that do not support the block are removed (`citation_not_supporting`). A block left
  without support is removed (`contradicted_block_removed` / `unsupported_block_removed`), whatever its
  classification. A block tied to its item only by a figure in another format (42% / 0.42) is kept. Contradiction
  items are exempt, because they are cited to show a disagreement. This closes limitation **C4** of the IC AI
  evaluation, now 33/33 with C4 required and a new case C5.
- **Research claims** (`research/service.py`): a claim whose quote exists but does not support it is recorded as
  a hypothesis (unverified), with `quote_support` showing the verdict, and is not used for figure-conflict
  detection.
- **Specialists** (`specialists/build.py`): new review points `citation_problem` (high: a contradicting,
  conflicting or misleading citation) and `qualified_claim` (medium).

No investment policy, decision gate or threshold was changed.

## Evaluation (labelled synthetic set, fictional companies)

Thresholds, declared in `semantic_cases.py` before the first run:

- verdict accuracy ≥ 0.80 on DEV and ≥ 0.70 on HELDOUT and BLIND;
- **no** supporting or qualified quote judged a contradiction.

| Run | DEV | HELDOUT | BLIND | Conflicting-citation pairs | False contradictions |
|---|---|---|---|---|---|
| First run of the rules (DEV and HELDOUT written together; HELDOUT not used for tuning) | 34/36 (0.944) | 26/31 (0.839) | not yet written | 5/6 | 0 |
| BLIND first run (written after HELDOUT had been used to fix rules; run once, unchanged) | — | — | 21/24 (0.875) | — | 0 |
| Final, with company and competitor names supplied (as in production) | 38/38 | 31/31 | 24/24 | 6/6 | 0 |
| Final, without names | 38/38 | 30/31 | 23/24 | 6/6 | 0 |

**The honest estimate of performance on unseen text is the BLIND first run: 0.875.** The final rows include fixes
made after seeing every set, so they show the rules are consistent with the cases, not how they generalise.
The two cases DEV gained (comparison vs trend) came from a false contradiction that the workflow tests exposed
during integration.

Defects found by the held-out and blind sets, and fixed with general rules rather than case-specific ones:

- all-caps metrics (CAC) were taken as company names;
- "yet" split clauses ("not yet registered");
- "complete" was missing from the status words;
- repeat-purchase paraphrases were missing;
- "will" was not ranked above a letter of intent;
- hyphenated compounds were not split;
- "average" alone was treated as a change of subject.

One heuristic was **removed** rather than tuned. It treated a capitalised first word as another company, and on
the blind set it would have removed a good citation ("Headcount was 42"). Competitor attribution therefore needs
the competitor's name, which the pipeline supplies from the competition stage. The remaining misses without names
are both of this kind.

Per-case output: `docs/evaluation/semantic_eval.md` (regenerate with
`SEMANTIC_EVAL_OUT=../docs/evaluation pytest tests/test_semantic_support.py`).

## Limitations

- Word lists, not understanding:
  - arithmetic paraphrase is not checked ("doubled" vs "from 30,000 to 62,000" is only *related*);
  - there is no pronoun resolution, and sarcasm and long-range negation are not handled;
  - a contradiction expressed with words outside the lists is not detected.
- A competitor's figure is caught only if the competitor is named in the pipeline's competitor list. An unnamed
  peer ("a rival brand") is caught only through the subject words.
- Precision on real documents is unmeasured. A synthetic set of 93 pairs written by the same author as the rules is
  a weak test. A live evaluation on real data room text belongs to M8 and needs approval.
- The analyst review of review points remains the control for anything these rules miss.
