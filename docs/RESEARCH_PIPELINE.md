# Research pipeline end to end, with mock collection (M10)

**Date:** 2026-12-08. **Mock collection only.** No external host was contacted, nothing was paid for, and no real
company was researched.

The single steps were tested in M5 (`docs/RESEARCH.md`). M10 tests them chained together on one deal, the way an
analyst would use them, and fixes what that exposed.

## 1. The path tested

`backend/tests/test_research_pipeline_e2e.py`, `test_research_flows_through_diligence_into_the_ic_report`:

1. **Data room.** The synthetic data room is uploaded (deck, workbook, documents).
2. **Offline research.** The synthetic pack registers sources with provenance, quality, content hash and data status
   `synthetic`. The run is `partial`, because the pack holds one unreadable item on purpose:
   - 9 stored, 1 duplicate, 1 failed, 11 claims;
   - no claim is ever `verified`.
3. **Web research** against a loopback "web" with a `robots.txt`:
   - the external host is **refused** (`live_collection_disabled`);
   - of four analyst-listed pages, the news page is stored as a `third_party` source with data status `live`;
   - the error page is logged as `http_error`;
   - a page that sends one byte at a time is cut at the total deadline (`deadline_exceeded`);
   - a page that `robots.txt` disallows is not fetched (`robots_disallow`);
   - the run is `partial`, with counts `{"stored": 1, "not_fetched": 3}` and the reason for each page in its log;
   - a socket guard confirms that no connection left the loopback interface.
4. **Analyst review.** One industry report is rejected, with a reason. Its document is excluded and its claims are
   rejected.
5. **Diligence run** (ten stages, rule-based stand-in model). Research documents reach the stages as evidence; the
   rejected one does not.
6. **IC report** (evidence only, 22 sections). The rejected document appears only in the document inventory, marked
   "excluded by the analyst, not used in this report". The recommendation is not "invest".

Also in the file:

- bad web queries (no URLs, a non-HTTP scheme) are refused or fail with a reason;
- an excluded workbook contributes no figures to the IC report (below).

## 2. What it found, and what changed

| # | Finding | Severity | Change | Test |
|---|---|---|---|---|
| R1 | **The IC report used figures from excluded documents.** The IC evidence pack read the financial facts table directly. It skipped the analyst-exclusion rule that the finance store, search and diligence already apply. An analyst who excluded a workbook (for example the wrong entity's accounts) still saw its figures cited in the IC report. | High (a wrong number could reach the IC) | `reports/ic/pack.py` drops facts from excluded documents. The inventory marks those documents as excluded. | `test_an_excluded_workbook_contributes_no_figures_to_the_ic_report`. Against the old code it fails, citing 16 or more figures. |
| R2 | **One page could stop a whole web research run.** A `robots.txt` refusal or an unreadable `robots.txt` for one URL refused the entire run, so the analyst's other pages were never fetched. | Medium (usability; fail-closed) | Refusals that concern one page are now logged per URL, and the other pages are still fetched. These are `robots_disallow`, `robots_unavailable`, `response_too_large`, `redirect_not_followed` and `circuit_open`. The refused page itself is still never fetched. Scope and safety refusals still stop the run: live collection disabled, a host outside the allowlist, an internal destination, a bad scheme, credentials in a URL. | step 3 above |
| R3 | **A run could read as complete when it was not.** Pages that could not be fetched were only mentioned in a log note, and the run said `succeeded`. | Medium (honesty of status) | Pages not fetched are counted (`not_fetched`). A run with any of them is `partial`. A run that stored nothing is `failed`, with the reasons. | step 3 above |
| R4 | **No total deadline per request** (open item L6 in `SECURITY_ASSESSMENT.md`). The fetcher's timeout applied to each read, so a server sending a byte just inside the timeout could hold a request open indefinitely. | Medium (needed before live collection) | `CI_REQUEST_DEADLINE_SECONDS` (default 60) bounds connect, headers and body together. At the deadline a watchdog shuts the request's sockets down. The request fails as `deadline_exceeded` and is not retried. | `test_a_slow_drip_server_cannot_hold_a_request_past_the_total_deadline` (body and header phases); `test_a_normal_response_is_unaffected_by_the_deadline` |

No investment policy, decision threshold or collection limit changed. The deadline and the per-URL handling only make
the fetcher refuse or stop sooner; nothing that was refused before is now allowed.

**Not covered by R4:** the Scrapy and Chromium engines connect on their own after `permit()`, so they have their own
timeouts, not this deadline. Neither runs in research; both are behind the consumer-collection policy, where website
crawling has no approval.

## 3. What remains mock

- **No live page has been fetched.** The web connector has only met loopback servers.
- **Claims from fetched pages.** A fetched page becomes a source and a data-room document, but extracting claims
  from it needs a model, which is gated (`docs/LIVE_MODEL_VALIDATION.md`). Until then, live research gives
  documents, not claims.
- **No provider for news, industry reports, registries or founder background.** These still answer 409.
- **Consumer collection** is a separate module with its own gate (`docs/LIVE_COLLECTION_TEST_PLAN.md`).

## 4. Approval request: real collection

Nothing below has been done. Each part needs your explicit approval, and each approval is used once.

### A. First live web research run (no fees)

| Item | Proposed |
|---|---|
| What | One `web_page` research run on a **synthetic test deal** (not a real company under diligence) |
| Pages | Up to 5 public pages on at most 2 hosts that **you** choose. Suggested: one government statistics page and one trade-association page on the Indian packaged-snacks market. |
| Behaviour | No login, cookies or proxies; `robots.txt` obeyed; per-host rate limit; redirects not followed; 5 MB cap per page; 60 s total per page |
| Cost | No API or provider fees; the pages are fetched directly |
| Configuration | `CI_LIVE_COLLECTION=enabled` and `CI_LIVE_COLLECTION_APPROVED_AT` set **on the local instance only** for the run, then set back to `disabled` |
| Data | Page text stored in the local data room, marked `live`. Nothing committed to Git. |
| Pass criteria | Each page is stored with provenance, quality and hash, or refused with a logged reason. No request goes to a host off the allowlist. The run status matches what happened. |
| Abort | Any request outside the allowlist, any login page, or any error that is not logged: stop, and set the flag back to `disabled` |

Enabling the flag does not start any paid collection. A paid consumer run also needs its own single-use approval,
which this request does not include, and a credential in the operator's shell.

### B. First live consumer collection (paid, minimum size)

This is already prepared as `docs/LIVE_COLLECTION_TEST_PLAN.md`:

- one Reddit query;
- 10 records at most;
- 0.05 USD at most, also sent to Apify as `maxTotalChargeUsd`;
- inside the 0.25 USD pilot cap and the 15 USD global ceiling.

It needs a filled-in approval kept outside the repository, and the Apify credential in your own shell. I will not set
the credential.

### What I need from you

- **For A:** approve or decline, and name the pages (or approve the suggested kind and I will propose exact URLs for
  you to confirm before anything is fetched).
- **For B:** approve or decline, with the brand and query, per the test plan.

## 5. Files

- **Code:**
  - `backend/consumer_intel/fetcher.py` (total deadline);
  - `backend/core/config.py` (`CI_REQUEST_DEADLINE_SECONDS`);
  - `backend/research/connectors.py` (per-URL refusals, `not_fetched`);
  - `backend/research/service.py` (run status);
  - `backend/reports/ic/pack.py` and `compose.py` (exclusions).
- **Tests:**
  - `backend/tests/test_research_pipeline_e2e.py` (new, 4 tests);
  - `backend/tests/test_ci_fetcher.py` (3 new deadline tests).
