# Stage 4: IC report AI evaluation (mock providers only)

**Status:** local commits only, not pushed. **No live model was called.** Every provider response is scripted.
The fake HTTP session (`ScriptedHTTP`) answers only the Anthropic and OpenAI API URLs, and it raises an error for
any other URL. The fake API key exists only inside the test. All deal data is synthetic: the Brightleaf
evaluation pack.

**Reproduce:**

```bash
cd backend
IC_EVAL_OUT=../docs/evaluation TEST_DATABASE_URL=postgresql://…/apex_unit_test pytest tests/test_ic_ai_eval.py
```

This writes `docs/evaluation/ic_ai_eval.{md,json}`. The test fails if any case that is not a documented
limitation fails. Set `IC_EVAL_ALLOW_FAIL=1` to record results without failing. Two consecutive runs gave
identical results case by case; the evidence-pack hash changes between runs because the pack is rebuilt each time.

This complements, and does not replace, the Phase 4B harness (`docs/PHASE_4B_EVALUATION.md`, which covers the
financial and diligence pipeline). Stage 4 targets the real LLM path of the IC report:
`llm_gateway` → `reports.ic.compose.llm` → `reports.ic.service`.

## Result: 33 of 33 cases pass (after M7; 31 of 32 before)

| Group | What is tested | Passed |
|---|---|---|
| A. Provider | routing, per-purpose override, missing key, live-mode data authorisation | 4/4 |
| B. Structured output | non-JSON (repair, then failure), wrong structure, invalid classification, empty text, extra fields | 6/6 |
| C. Citations | faithful use, invented ids, ids from another section, irrelevant but real citation, a block negating its citation | 5/5 |
| D. Numbers | copied, altered by 10% or 3%, invented scaled numbers, small counts, numbers taken from uncited items | 6/6 |
| E. Unsupported claims | overclaimed classification, uncited facts, contradicting recommendation, prompt injection | 4/4 |
| F. Contradictory evidence | evidence-only report, model omits contradictions, model states one side only | 3/3 |
| G. Report generation | full report, PDF/DOCX export, regenerate one section, numerical audit, adversarial model in every section | 5/5 |

Per-case detail, with what was expected and what was observed, is in `docs/evaluation/ic_ai_eval.md`.

## Before and after

The first run against unchanged code passed **22 of 32**. The failures it found were real defects, and they were
fixed in `backend/reports/ic/compose.py`:

| Case | Defect found | Fix |
|---|---|---|
| B3 | `blocks` given as a string crashed with `AttributeError` | the structure is checked, and the section fails with a clear schema error |
| B4, B5 | blocks with an invalid classification or empty text were kept | malformed blocks are removed and reported (`malformed_block_removed`) |
| E1 | a management claim relabelled as a verified fact was kept as a fact | a block's classification is lowered to that of its weakest cited item (`classification_downgraded`) |
| E3, E4 | prose arguing for a different recommendation (including one induced by a prompt injection in the evidence) stayed in the report; the label itself was already rules-based | blocks stating a recommendation that differs from the rules-based one are removed (`recommendation_contradicted_removed`) |
| F2 | contradictions the model left out were missing from the report | contradiction items not cited by any block are added from the evidence, and labelled as added deterministically |
| F3 | a figure stated from one side of a contradiction was not flagged | the block is linked to the contradiction, marked "Contested", and reported (`contested_figure_linked`) |
| D4 | small invented numbers with a scale (`$9M`) were not checked | numbers with k/m/bn/lakh/crore scales are expanded before matching |

Some harness cases were corrected because the harness itself, not the code, was wrong:

- G1: the citation regex matched formula text such as `revenue[FY2025]`.
- D5: the "small count" case used a number that the evidence also contained.
- D4: split into a scaled number and a percentage.
- F3: now searches the whole pack for a one-sided figure. Before, it searched one section only and returned
  "not applicable".
- C1: informational issues are allowed.

Code was not changed to fit any of these cases.

## Unresolved limitations

- **C4 (resolved in M7).** A block that cites a real item but makes a claim the item does not support was kept
  when no number was involved. The deterministic semantic check (`docs/SEMANTIC_VALIDATION.md`) now removes such
  citations and their blocks. C4 is now required to pass, and C5 (a block negating its own citation) was added:
  33/33. The check is rule-based, not entailment. The IC review step remains the control for paraphrases it
  cannot see.
- The recommendation guard matches explicit wording ("we recommend invest", "recommendation: pass"). A
  negated sentence such as "we do not recommend invest" is also removed, which errs on the side of caution.
  Paraphrases that avoid these phrasings are not caught. The recommendation label itself is always the
  rules-based one.
- The gateway asks the provider to follow the JSON schema, but checks only that the reply is a JSON object. The
  IC structure is checked block by block in `compose.llm`.
- Mock responses test the platform's handling of model output. They say nothing about how often a real model
  produces each failure. A live evaluation needs explicit approval to send synthetic or real deal data to a
  provider, and it has not been run.
