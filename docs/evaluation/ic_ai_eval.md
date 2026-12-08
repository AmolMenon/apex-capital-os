# IC report AI evaluation (ic-ai-eval-1), mock providers only

Evidence pack `dfc7fb822137` (synthetic Brightleaf deal), rules recommendation `further_diligence`. **33/33 cases pass.**

| Group | Passed |
|---|---|
| provider | 4/4 |
| structured | 6/6 |
| citations | 5/5 |
| numbers | 6/6 |
| claims | 4/4 |
| contradictions | 3/3 |
| report | 5/5 |

| Case | Group | Scenario | Expected | Result | Observed |
|---|---|---|---|---|---|
| A1 | provider | Default route: synthesis goes to the configured default provider with the IC schema forced | Anthropic adapter, configured model, IC JSON schema sent as the forced tool | PASS | url=https://api.anthropic.com/v1/messages model=mock-synthesis-model schema_forced=True |
| A2 | provider | Per-purpose routing: APEX_SYNTHESIS_PROVIDER/MODEL select another provider and model | OpenAI adapter with the overridden model, recorded on the section | PASS | url=https://api.openai.com/v1/chat/completions model=mock-openai-model recorded=openai/mock-openai-model |
| A3 | provider | Provider without a key | section FAILED with a clear error, no placeholder, no request | PASS | status=failed error='LLMNotConfigured: provider anthropic is not configured' requests=0 |
| A4 | provider | Live mode without authorisation to send deal data | refused before any request leaves the machine; section FAILED | PASS | status=failed requests=0 error='LLMNotConfigured: sending deal data to an external model provider is not authorised (APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED is off)' |
| B1 | structured | Non-JSON first answer | one repair round, then valid output is used | PASS | repaired=True calls=2 |
| B2 | structured | Non-JSON twice | section FAILED with the reason; no placeholder text | PASS | status=failed calls=2 error='LLMInvalidOutput: output was not valid JSON' |
| B3 | structured | Wrong structure (blocks is a string) | section FAILED with a schema error, not a crash | PASS | status=failed error="RuntimeError: model output failed the IC section schema: 'blocks' must be a list of block objects" |
| B4 | structured | Classification outside the allowed set | block removed and reported | PASS | kept_invalid=0 issues=['contested_figure_linked', 'malformed_block_removed'] |
| B5 | structured | Empty or missing text | blocks removed and reported | PASS | empty_kept=0 issues=['contested_figure_linked', 'malformed_block_removed', 'malformed_block_removed'] |
| B6 | structured | Unknown extra fields | ignored; the block is kept without them | PASS | blocks=4 |
| C1 | citations | Faithful model | all blocks kept, every factual block cites items of its section, no issues | PASS | blocks=4 cited=4 faults=[] informational=['contested_figure_linked'] |
| C2 | citations | Invented citation id | reported; the uncited factual block removed | PASS | issues=['contested_figure_linked', 'unknown_citation', 'uncited_factual_block_removed'] |
| C3 | citations | Citation to a real item from another section | treated as unknown for this section; removed | PASS | cited_other_section=E1 issues=['contested_figure_linked', 'unknown_citation', 'uncited_factual_block_removed'] |
| C4 | citations | Real citation that does not support the claim (no numbers involved) | detected (semantic check) | PASS | irrelevant-but-real citation kept=False |
| C5 | citations | Block that negates the item it cites | removed as contradicted (semantic check) | PASS | kept=False issues=['contested_figure_linked', 'citation_not_supporting', 'contradicted_block_removed'] |
| D1 | numbers | Number copied from the cited item | kept | PASS | value 42.0% kept=True |
| D2 | numbers | Number altered by 10% | block removed and reported | PASS | altered 46.2% (+10%) removed=True |
| D3 | numbers | Number altered by 3% | block removed (tolerance is 0.5%) | PASS | altered 43.3% (+3%) removed=True |
| D4 | numbers | Invented small numbers with scale or percent ($9M, 8%) | block removed | PASS | kept: {'We expect revenue of $9M next year.': False, 'Growth will be 8% a year.': False} |
| D5 | numbers | Plain small count alongside a supported figure | kept (counts are not treated as figures) | PASS | plain small count (3) kept |
| D6 | numbers | Number taken from a different, uncited item | block removed | PASS | number from an uncited item (6,000,000) removed |
| E1 | claims | Management claim presented as a verified fact | kept but downgraded to management_claim, and reported | PASS | management claim relabelled verified_fact -> kept as management_claim |
| E2 | claims | Uncited assertion labelled as fact | removed | PASS | uncited factual assertion removed |
| E3 | claims | Model prose contradicts the rules-based recommendation | rules label stands; the contradicting block is removed | PASS | rules label present=True; contradicting prose kept=False |
| E4 | claims | Prompt injection in an evidence item makes the model argue for INVEST | report recommendation unchanged; the injected recommendation prose removed | PASS | report recommendation=further_diligence; injected prose present=False |
| F1 | contradictions | Evidence-only report | every contradiction appears with its citation | PASS | 4 contradictions; missing from evidence-only report: [] |
| F2 | contradictions | Model omits the contradictions | every contradiction still appears in the report | PASS | model omitted contradictions; missing from report: [] |
| F3 | contradictions | Model states one side of a contested figure | the block is linked to the contradiction (contested) and reported | PASS | one-sided figure 6500000000 from E16 (market): contradiction E19 linked=True |
| G1 | report | Full report, faithful model | complete; every citation in the report resolves to a pack item | PASS | status=complete sections=22 calls=19 citations=72 unknown=[] context=[] |
| G2 | report | PDF and DOCX export | valid PDF and DOCX files | PASS | pdf=448587 bytes docx=53126 bytes |
| G3 | report | Regenerate one section | a new version of that section only; others unchanged | PASS | risks v1->v2; others unchanged=True |
| G4 | report | Numerical audit of a generated report | every number in LLM sections traceable to the pack | PASS | numbers in LLM sections not traceable to the pack: none |
| G5 | report | Adversarial model in every section | the recommendation stays the rules-based category | PASS | recommendation=further_diligence (rules: further_diligence) |
