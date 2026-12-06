# Reddit Data API: free official access for Apex (requirements to confirm)

Status: **NOT VERIFIED.** On 2026-12-05 none of Reddit's official policy pages could be
reached from the build environment (support.reddithelp.com failed DNS; reddit.com,
redditinc.com and www.redditinc.com refused automated fetching). Nothing below about
Reddit's current terms is confirmed. Nothing has been applied for, paid for or activated.

## What Apex needs from Reddit

Apex is a commercial venture-capital firm. It would use Reddit to monitor public posts and
comments mentioning its portfolio companies and their competitors (brand monitoring), and
eventually to run comment-level analysis on them. That is **commercial use of Reddit data**,
not personal or academic use.

## Questions an operator must answer from Reddit's current pages before activation

| # | Question | Where to check (open in a browser) |
|---|---|---|
| R1 | Is commercial use permitted without a paid agreement? If a contract or fee is required, the source stays a **gap**: the user's instruction is free access only. | Reddit Data API Wiki (support.reddithelp.com, article "Reddit Data API Wiki"); Data API Terms (redditinc.com/policies/data-api-terms) |
| R2 | Does a new OAuth app need manual pre-approval or registration under Reddit's Responsible Builder Policy? Which form, and how long does it take? | Responsible Builder Policy (support.reddithelp.com); the developer support request form |
| R3 | Is there a research or academic programme? Does a VC firm qualify? (Expected: no. Research access is normally restricted to academic institutions.) | Data API Wiki; Reddit for Researchers pages |
| R4 | What are the free-tier rate limits (requests per minute per OAuth client), and what User-Agent format is required? | Data API Wiki |
| R5 | What are the restrictions on machine learning or model training, on sentiment analysis, and on combining Reddit data with other data? | Data API Terms; Developer Terms |
| R6 | What are the retention and deletion obligations? In particular, must content deleted by its author on Reddit also be deleted from Apex, and within what time? | Data API Terms |
| R7 | What attribution and display rules apply to reports that quote Reddit content? | Developer Terms |

## What Apex already does in anticipation (synthetic-only today)

- **Prerequisite gate.** The `reddit_data_api` catalog entry requires `reddit_commercial_or_research_approval`, `oauth_app` and `legal_basis_review`. An approver must confirm all three, and record the approval reference in the legal basis, before the subscription can leave `pending_approval`. A second person must give that approval.
- **Official API only.** The connector uses only the official OAuth client-credentials flow, `oauth.reddit.com` and `www.reddit.com/api/v1/access_token`. It sends an honest User-Agent, uses no cookies or proxies, and does no scraping.
- **Collapsed replies are reported, not fetched.** Collapsed reply threads ("more") are recorded as the gap `collapsed_replies_not_fetched`. Listing truncation and pagination loops are also reported as gaps.
- **Pseudonymised authors.** Author handles are stored only as a per-workspace HMAC.
- **Deletion propagation is NOT implemented.** If Reddit requires deletions to propagate (R6), `ci_items.deleted_at_source` exists, but there is no re-check job yet. That job is an activation prerequisite.

## Decision rule

If R1 shows that commercial access requires payment or a contract, Reddit stays an explicit coverage gap. Apex then relies on:

- **F5Bot** alert emails (discovery only);
- **Google Alerts** links to Reddit threads (discovery only);
- manual reading.

Reddit content is never scraped from HTML and never fetched through third-party mirrors.
