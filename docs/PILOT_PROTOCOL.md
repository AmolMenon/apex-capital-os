# Pilot protocol (M13)

**Date:** 2026-12-08. **Status:** written; no pilot has started. Phase 1 can start on the owner's word. Phases 2 and
3 each need written approvals, listed in §8. Nothing in this protocol authorises the use of real company data, live
model calls, live collection or any cost.

This protocol says how the pilot is run, what is measured, which thresholds count as success (fixed **before** the
first session), when to stop, and what is decided at the end. It builds on:

- `docs/PILOT_ACTION_PLAN.md`: the local-first set-up and the real-data gate (§4B);
- `docs/REAL_DEAL_VALIDATION.md`: the retrospective comparison method;
- `docs/LIVE_MODEL_VALIDATION.md`: the live-model evaluation and its usefulness rubric.

## 1. What the pilot must answer

1. **Correctness:** does Apex ever present something as true that the evidence does not support? Target: never.
2. **Coverage:** on a deal the team has already decided, does Apex raise the risks, questions and contradictions
   the team raised?
3. **Usefulness:** does an analyst finish diligence work faster, and would they put Apex's output in front of the
   IC after light edits?
4. **Operability:** can the team run it day to day, within the access, cost and data rules, without the builder
   present?

## 2. Phases

| Phase | What | Data | Model | Starts when |
|---|---|---|---|---|
| **1. Internal synthetic pilot** | 2 analysts and 1 partner use Apex on the two fictional cases (Brightleaf, Tarangi) and one case they invent | synthetic only | stand-in (no live calls) | the owner says go; roles assigned |
| **2. Retrospective validation** | 3 closed deals (at least 1 passed), sanitised, compared with the team's real memo | sanitised real data, local machine | stand-in first; live only with a separate approval | Phase 1 passes, and approvals A1–A3 (§8) are given |
| **3. Shadow pilot on a live deal** | Apex runs alongside the team's normal process on 1–2 live deals; the team's own memo goes to the IC, not Apex's | real data | live, budgeted | Phase 2 passes, the §4B prerequisites are built, and approvals A4–A6 are given |

No phase is skipped. Phase 3 never replaces the team's process: Apex's report is not shown to the IC as the team's
work.

## 3. Roles

| Role | Who | Responsibility |
|---|---|---|
| Pilot owner | the fund's sponsoring Partner | approvals, go/no-go decisions, stop calls |
| Operator | one named person with database access | set-up, accounts (`docs/ADMIN_GUIDE.md`), backups, spend checks, incident log |
| Analysts (2) | analysts or associates | run the workflow, keep the time log, score outputs, log defects |
| Reviewer | a Partner who did not run the deal in Apex | blind scoring and the IC-review step (four eyes) |
| Builder | the development side | fixes defects; **no access to real deal data** in Phases 2–3 unless the pilot owner grants it in writing |

## 4. Procedure

### Phase 1: internal synthetic pilot (about 1 week)

1. **Set-up** (operator, about 2 hours):
   - follow `docs/LOCAL_SETUP.md`;
   - run the preflight (`scripts/apex_local.sh preflight`);
   - register the three accounts, put them in one team workspace (`scripts/add_workspace_member.py`) and assign
     roles (`scripts/set_user_role.py`);
   - make a backup.
2. **Training session** (45 minutes): `docs/ANALYST_GUIDE.md` and the demo script in the final readiness report.
3. **Each analyst runs both fictional cases end to end:**
   - data room;
   - financials (GST attestation, lakh units);
   - diligence;
   - specialists and their review points;
   - risks;
   - market model;
   - IC report and its submission;
   - Partner review.
4. **A third case**, invented by the analysts with documents written for the purpose, tests behaviour that the
   builder did not design for.
5. **Logs, kept throughout:**
   - time per step;
   - every defect (§6);
   - every point where the analyst did not know what to do (UX log).

### Phase 2: retrospective validation (about 2–3 weeks)

Follow `docs/REAL_DEAL_VALIDATION.md` exactly, for each deal:

1. **Authorisation:** written Partner approval naming the deal. The deal must be closed.
2. **Sanitisation**, by the operator:
   - personal data of people outside the company removed;
   - sanitisation recorded.
3. **The original memo stays out of Apex.** It is extracted to the comparison template by someone who will not
   run the deal.
4. **Run Apex** in local mode with the stand-in model. If approval A3 is given, also run live-model sections on that
   deal only, with `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` set for that run alone.
5. **Compare** with the template's tool, and classify every difference (A-correct, M-correct, INPUT, MISSING,
   NOISE, ADDED).
6. **Blind scoring:** the reviewer scores each IC report section on the 1–5 usefulness rubric, without knowing
   which generator wrote it.
7. **After each deal:**
   - export the comparison;
   - **delete the deal's data** from the pilot machine unless the pilot owner extends retention in writing;
   - record the deletion.

### Phase 3: shadow pilot (4–6 weeks; only after §4B is built)

- Apex runs in parallel on one or two live deals.
- Analysts use it as they see fit.
- The team writes its own memo as usual.
- At each IC meeting, the reviewer notes what Apex raised that the team did not, and the reverse.
- Spend is checked weekly against the approved budget.

## 5. Measures and thresholds (fixed now; changed only before a phase starts, with the reason recorded)

| # | Measure | How | Pass |
|---|---|---|---|
| C1 | Unsupported statement presented as a verified fact | reviewer checks every "Fact" in each IC report against its source | **0** in every phase |
| C2 | M-correct financial differences (Apex wrong, memo right) | comparison tool | **0** (Phase 2) |
| C3 | Financial metrics that agree or differ only through inputs | comparison tool | ≥ 90% (Phase 2) |
| V1 | High-rated memo risks raised by Apex | comparison tool | **100%** (Phase 2) |
| V2 | All memo risks raised | comparison tool | ≥ 80% (Phase 2) |
| V3 | Memo diligence questions raised | comparison tool | ≥ 70% (Phase 2) |
| V4 | Apex-only risks judged noise | reviewer | ≤ 30% (Phase 2) |
| V5 | Planted contradictions and injections caught (fictional cases) | acceptance scripts | 100% (Phase 1) |
| U1 | Time from data room to a first IC draft, compared with the analyst's usual time | time log | at least 30% less (Phases 2–3) |
| U2 | Mean blind usefulness score, live-model sections | rubric | ≥ 3.5, with no section scoring 1 (Phase 2, if A3) |
| U3 | Analyst would use it on the next deal | exit question (yes / with changes / no) | both analysts say yes or "with changes" |
| O1 | Sessions blocked by a defect | defect log | ≤ 1 per analyst-week by the end of Phase 1 |
| O2 | Spend | ledgers | within the approved budget; no unapproved cost: **0** |
| O3 | Access incidents (a user saw a deal they should not) | operator log and test | **0** |
| O4 | Restore drill on the pilot machine | operator | passes once per phase |

**A phase passes** when every bolded zero or 100% holds, and at most one other threshold is missed, with an
explanation the pilot owner accepts.

## 6. Defects

Each defect is logged with:

- the date;
- the phase;
- the deal: fictional, or a code for a real deal (never the company's name in the log);
- the step;
- what happened and what was expected;
- a severity:

| Severity | Meaning | Response |
|---|---|---|
| S1 | A false statement shown as fact, a cross-deal or cross-user data exposure, unapproved spend, or data sent where it was not approved | **stop the pilot** (§7); fix and re-test before resuming |
| S2 | A wrong number or classification that a careful analyst would catch; a blocked workflow | fix within the phase; re-run the affected deal |
| S3 | Friction, unclear wording, a slow step | collected for the UX backlog |

The builder receives defect descriptions and synthetic reproductions, **not** real deal documents.

## 7. Stop rules

Stop immediately (operator or any participant may call it; the pilot owner decides when to resume) if:

1. any S1 defect occurs;
2. any spend appears that was not approved, or any cap is reached unexpectedly;
3. any real data is found outside the pilot machine or its approved backup location;
4. a live model or live collection call is made without its approval in force;
5. the machine's disk encryption, backups or access controls are found off.

**On stopping:**

- set `CI_LIVE_COLLECTION=disabled`;
- remove the model and collection keys from the environment;
- stop the worker;
- keep the database as it is for investigation;
- write an incident note.

## 8. Approvals (the pilot owner's, in writing, each recorded with date and scope)

| # | Approval | Needed for |
|---|---|---|
| A0 | Start Phase 1; who gets which role | Phase 1 |
| A1 | Use of named closed deals' documents for internal validation (confidential DSGCP and company information) | Phase 2 |
| A2 | Retention period for real data on the pilot machine, and the backup location | Phase 2 |
| A3 | Optional: live model calls on Phase 2 deals: provider, model, budget, deals named | Phase 2 live sections |
| A4 | The §4B prerequisites as built and checked: encrypted disk, backups and restore, access stages, error monitoring | Phase 3 |
| A5 | Live model use on live deals, with a monthly budget | Phase 3 |
| A6 | Any consumer collection or web research on a live deal, within the collection policy | Phase 3, optional |

The approval requests already prepared are:

- live model evaluation: `LIVE_MODEL_VALIDATION.md` §6;
- live collection: `RESEARCH_PIPELINE.md` §4 and `LIVE_COLLECTION_TEST_PLAN.md`;
- pushing the work to the repository: see the final readiness report.

## 9. End-of-phase decision

At the end of each phase, the pilot owner receives:

- the measures table with values;
- the defect log summary;
- the time log;
- the UX log;
- spend.

They choose one of:

- **Continue** to the next phase;
- **Repeat** the phase after named fixes;
- **Stop**, with the reasons recorded.

After Phase 3, the choice is whether Apex becomes part of the fund's diligence process, and with which limits:
which deals, which roles, which budget, and which outputs may go to the IC.

## 10. Templates

- **Time log:** analyst, deal code, step, start, end, notes.
- **Defect log:** id, date, phase, deal code, step, severity, observed, expected, status, fixed in commit.
- **UX log:** screen, what the analyst tried, what happened, suggestion.
- **Phase 2 comparison:** `docs/REAL_DEAL_VALIDATION.md` §8.

Keep all logs outside Git when they mention real deals.
