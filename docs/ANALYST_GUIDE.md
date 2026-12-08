# Analyst guide (M12)

How to take a deal from first look to an IC report in Apex Capital OS. Screen-by-screen detail for three of the tabs
is in `docs/ANALYST_SCREENS.md`.

## The rule that runs through everything

Every statement carries its class:

- **verified fact**;
- **management claim**;
- **third-party claim**;
- **analyst calculation**, **interpretation** or **assumption**;
- **hypothesis**;
- **unavailable**.

The system never upgrades a class on its own. A figure from the pitch deck stays a management claim until you
verify it against a record. Research never becomes a company fact. A model draft cannot raise the recommendation
above what the decision gates allow.

## The deal workspace, tab by tab

| Tab | What you do there |
|---|---|
| **Overview** | The original (v1) screen: quick pitch-document upload (PDF, TXT, MD) with claim extraction, open work items, and the decision log. Only a Partner or Admin records the deal decision there. For the full data room use **Data room**. |
| **Profile & team** | Company facts, round terms, and who works on the deal. The business model selects the contribution-margin definition. |
| **Data room** | Upload the deck, accounts, MIS and contracts. Set each document's provenance (company record, management narrative, presentation, third party). Unreadable files are refused with a reason. Exclude a document that should not be used, for example the wrong entity's accounts; it then drops out of search, finance, diligence and the IC report. |
| **Financials** | Ingest a workbook. Check units (lakh and crore are recognised), periods, and the GST basis. If revenue's tax treatment is not stated, attest it, with a reason; until then, revenue figures are held back. Map unmapped rows rather than guessing. |
| **Model inputs** | Cohort and unit-economics models from the financial facts, with each assumption sourced or marked as yours. |
| **Market** | A bottom-up market model (units × share × frequency × price), each input sourced, compared with management's TAM and SAM. A competitor register. |
| **Research** | Collect third-party sources: offline packs today, and analyst-listed web pages once live collection is approved. Review each source: accept, reject (it is excluded everywhere) or reopen, always with a reason. A run that could not fetch everything says `partial` and lists why. |
| **Risks** | Rule-based risk suggestions plus your own risks, each with likelihood, impact, owner and mitigation. |
| **Evidence** | Every statement with its class, sources, quotes and links (corroborates or contradicts). Use it to check what a claim rests on. |
| **Diligence & IC report** | Run the ten-stage diligence, read the five specialist reports and resolve their review points with a real reason, then generate the 22-section IC report. Submit it for IC review (a Partner or Admin approves, not the submitter). Export as PDF or DOCX. |

## A typical first week

1. Create the deal, then fill in the profile and the round terms.
2. Upload the data room and set provenance on each document.
3. Ingest the financials. Resolve the GST basis, units and unmapped rows.
4. Run diligence. Read the contradictions first, then the information gaps.
5. Turn the gaps into requests to the company. Upload the answers and run diligence again.
6. Build the market model from sourced inputs, and add research sources.
7. Work through the specialists' review points and the risk register.
8. Generate the IC report. Edit sections where needed (edits are versioned; citations are checked), then submit
   for review.

## What the recommendation means

**Further diligence** is the honest default while decision-critical information is missing or a high-severity issue
is open. The report lists the reasons in plain language. Clearing those reasons, not editing the text, is what
moves the recommendation.

## What is not live yet

- **Model-written analysis** needs live model calls, which are awaiting approval. Without them, the evidence-only
  report is complete and accurate but not narrative.
- **Web research and consumer collection** need separate approval.
- **Portfolio and Memory pages** are placeholders, and are labelled as such.
