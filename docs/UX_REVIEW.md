# UX review: every visible action (2026-12-08)

**Question:** does every control a user can see either work, or say plainly that it is unavailable and why?
**Answer:** yes, after the fixes in §3 and §6. In the sweep, nothing was broken: three controls gave no feedback,
or offered an action that could only be refused. Rehearsing the demo then found one real workflow defect in the IC
review (§6). All are fixed.

## 1. Method

The review used the local instance with the fictional Indian case (Tarangi, deal 27; see `docs/ACCEPTANCE_INDIA.md`).
It was run twice, once as an **Analyst** and once as a **Partner** in the same workspace. The Partner account was made
with the M12 admin scripts (`add_workspace_member.py`, then `set_user_role.py`), which tested those too.

A browser sweep (Playwright, kept outside the repository) did the following:

1. visited the six dashboard pages and all ten deal tabs;
2. listed every visible button, link, select and file input, with its enabled state and tooltip;
3. clicked every enabled button that does not change or remove data, and recorded whether it sent a request or changed
   the page, and any error;
4. recorded every HTTP error, console error and page error.

Controls that change state, such as decisions, approvals, exclusions and deletions, were not clicked by the sweep. The
two that matter most were checked by targeted scripts instead (§4).

| | Analyst | Partner |
|---|---|---|
| Screens | 16 | 16 |
| Visible controls | 779 | 817 |
| Disabled controls | 6 | 6 |
| Buttons clicked | 126 | 128 |
| Clicks with an error | 0 | 0 |
| Server errors (5xx) or page errors | 0 | 0 |

## 2. Findings

### Clicks with no visible effect (7 per role)

| Control | Verdict |
|---|---|
| Overview **Upload document**; Data room **Upload document** | Fine: they open the file chooser, which the sweep cannot see. |
| Risks **Mitigation** | Fine: it opens a prompt for the mitigation text; the sweep dismissed it. |
| Profile **Add** (person); Risks **Add risk** | Fine: with empty required fields, the browser shows its own "Please fill out this field". |
| Market **Add** (competitor) | **Fixed (F1).** With an empty name it did nothing, silently. |
| Diligence: the run entry in the run list | Fine: it selects a run that was already selected. |

### Disabled controls (6 per role)

| Control | Explanation shown |
|---|---|
| Profile **No changes** (save) | The label is the explanation. |
| Profile **Add to team** | Enabled once a person is chosen. A note appears when everyone in the workspace is already on the team. |
| Diligence **Upload** (workbook) | Enabled once a file is chosen. |
| Diligence **Comment** (IC review) | Enabled once text is entered. |
| **Discover consumer reviews** | Enabled once the required brand is entered. **F2** fixes the mode it defaulted to. |
| **Generate IC Report (LLM analysis)** | A note was shown, but it was worded as if the button still worked, and the tooltip gave no reason. **Fixed (F3).** |

### Errors that are expected

- **Two `401` on `/api/v1/auth/me` at the start.** These come from the sign-in page, before sign-in. The app asks the
  server who is signed in, which is also how the development mode without authentication finds its user. The
  development build runs that check twice. The sweep's first screen collected them. No change.
- **`404` on `/api/v1/decisions/{id}/human_decision` on every deal tab.** This means that no deal decision has been
  recorded yet. The page treats it as "No decision recorded", and the v1 contract fixes this response, so it stays.
  It disappears once a decision exists.

### Pages without controls

**Portfolio**, **Memory**, **Tasks** and **Settings** have no action buttons. Portfolio and Memory are labelled as
placeholders. Settings shows the signed-in account and nothing to change. This is consistent with the Analyst guide.

### Two places that look alike

Two pairs of controls look alike but do different things. Both are deliberate, and each says what it is for.

- **Two upload paths.**
  - The **Overview** upload is the original quick path: PDF, TXT or MD, with claim extraction.
  - The **Data room** upload is the full one: provenance, exclusion and every supported format.
  - The Analyst guide says to use Data room.
- **Two decision places.**
  - The **Overview** decision log is a quick record of the deal decision.
  - The **IC review** panel records the formal decision against a report version, with four eyes.
  - The Overview panel says this in its own text.

## 3. Fixes

| # | Change | Where |
|---|---|---|
| F1 | The competitor name is now `required`, so an empty **Add** shows the browser's message instead of doing nothing. | `frontend/components/workspace/MarketTab.tsx` |
| F2 | When no Apify token is configured, **Live Apify collection** is shown as "unavailable (not configured; needs owner approval)" and cannot be chosen, and the form starts in Mock mode. Before, Live was the default, and submitting created a `blocked_config` run that was only then explained. The server still refuses live collection without a token; this only stops the screen from offering it. | `frontend/components/diligence/ConsumerDiscoveryPanel.tsx` |
| F3 | The LLM report button's note and tooltip now say "Unavailable: live model calls are not configured and need the owner's approval", and that the evidence-only report needs no model. | `frontend/components/diligence/ICReportPanel.tsx` |

## 4. Targeted checks (actions the sweep does not click)

| Check | Result |
|---|---|
| Analyst, Overview | "Only a partner or an administrator can record the deal decision"; no **Record decision** button (smoke spec). |
| Partner, Overview, empty rationale | "A rationale is required." |
| Partner records **HOLD** | "Decision recorded." The stored record matches, checked through the API. |
| Partner revises to **PASS** | After a reload, the page shows "Current: PASS" with the new rationale. |
| Market, empty competitor (F1) | `required` is set; the browser message is "Please fill out this field." |
| Discovery panel with no token (F2) | Mode is Mock; the Live option is disabled with the unavailable label; the button is disabled until a brand is entered, then enabled. |

Page errors in these checks: none.

## 5. Browser tests after the fixes

- **Typecheck and lint:** `tsc --noEmit` clean; `eslint` clean on the three changed files.
- **CI configuration** (API with `APP_ENV=test`, deterministic model, authentication on, role enforcement on, a
  separate scratch database):
  - `smoke`, `workspace` and `deal-screens` passed: 4 tests.
- **Local instance**, using the session from an earlier fictional acceptance run:
  - `acceptance`, `research` and `specialists` passed: 3 tests.
- **Not run:** `gst_attestation`. It needs a deal whose workbook is ingested but not attested. It covers the
  Financials tab, which these fixes do not touch.
- **Explained failure:** against the development-mode instance, the smoke spec stops at claim extraction. That
  instance has no model configured, and the page correctly says "Claim extraction skipped: No language model is
  configured". The spec is written for the CI configuration, where it passes (above).

## 6. The IC review flow, rehearsed as the demo (found after §5)

While the demo guide was being checked, an analyst clicked **Generate IC Report** and then **Submit for review**
straight away. The older version was submitted, then the new version became the one the review panel shows. The
Partner saw a draft, and the submitted version appeared on no screen. The same happens with no race at all, when an
analyst regenerates after submitting.

**Fixed on the server:**

- only the deal's latest version can be submitted (409 `SUPERSEDED`), `db7c81d`;
- no new version is generated while the latest is submitted, or approved without a decision (409
  `REVIEW_IN_PROGRESS`), `24f58d1`.

The panel shows the server's message, for example: "Report v5 is approved for IC review. A new version can be
generated after a reviewer requests changes, rejects it, or records the decision."

**Checked in the browser on the fictional case:**

1. generation while a version was approved: refused, with that message shown;
2. the Partner recorded the decision;
3. the analyst generated v6 and submitted it after it finished;
4. the Partner saw v6 as submitted and approved it.

Browser specs after the fix: CI configuration 4 passed, local instance 3 passed.
