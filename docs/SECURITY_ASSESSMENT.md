# Security and privacy assessment (M9)

**Date:** 2026-12-08.

**Scope:**
- the backend API;
- the agent worker;
- the frontend;
- the deployment blueprints (`render.yaml`, `deploy/render.cutover.yaml`);
- the pinned dependencies.

**Method:** an independent read-only code review, then verification of every finding against the code before any
fix. No external system was touched, and nothing was deployed.

**Result:**
- **2 high-severity findings, both fixed.**
- **5 medium:**
  - 2 fixed;
  - 1 not reproducible as reported, but hardened anyway;
  - 2 remain open, with a plan (§3).
- **Low:** most fixed.

Every fix has a regression test in `backend/tests/test_security_m9.py`.

## 1. Findings and what was done

| # | Severity | Finding (verified) | Status | Fix |
|---|---|---|---|---|
| H1 | High | **Unbudgeted model spend.** Anyone could self-register. In live mode the v1 model endpoints (`/evaluate`, `/evaluate_adaptive`, `/investor_review`, `/extract-claims`) called the gateway with no budget reservation and no ledger record. With no default budget, a workspace was uncapped. | **Fixed** | `routes/_llm.py` binds the deal's workspace to every v1 call. Each call is reserved against the monthly budget before it is sent and recorded in `llm_calls`, exactly like v2 agent calls. A deal without a workspace cannot make a live call (409). Staging and production refuse to start in live mode without `BUDGET_DEFAULT_MONTHLY_COST_USD > 0`. Registration is restricted (below). |
| H1b | High | **Open self-registration** in staging/production. | **Fixed** | `REGISTRATION_MODE`: `open` (development/test only), `domain` (only `REGISTRATION_ALLOWED_DOMAINS`) or `closed`. Staging and production refuse `open`. The blueprints use `domain`, and the API will not start until the domain is set. |
| H2 | High | **The v1 decision record skipped the IC approval control.** Any analyst could record "invest" with free-text approvers. The legacy `status` accepted any string, unaudited. | **Fixed** | Only Partner or Admin may record the deal decision: the same roles that decide an IC report in the v2 review. The verdict must be INVEST, PASS or HOLD. Approvers are taken from the server (the signed-in user); the client's value is ignored. The status label is validated (1–40 characters, letters, digits, space, `-`, `_`), and every change is written to `domain_events`. The UI shows the decision form only to Partner and Admin, and explains the rule to everyone else. |
| M3 | Medium | No login throttle; unknown emails skipped bcrypt (a timing signal). | **Fixed** | `auth/throttle.py`: after `LOGIN_MAX_FAILURES` (default 5) failures for one account in 15 minutes, or 4× that from one address, logins return 429 with `Retry-After`. A success clears the account's count. Unknown emails are verified against a dummy hash, so timing is the same. |
| M4 | Medium | Auth could be off when `APP_ENV` was missing or misspelt. | **Hardened** | The container scenario does not apply, because the Dockerfile sets `APP_ENV=production`. Even so, `APP_ENV` must now be one of the four known values, and `ENABLE_AUTH=False` is refused outside development/test. |
| M1 | Medium | Tokens are kept in `localStorage`; no CSP or security headers. | **Partly fixed** | API responses now carry `nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy`, plus HSTS in staging/production. The web app sends `X-Frame-Options`, `nosniff`, `Referrer-Policy` and `Permissions-Policy`. **Open:** HttpOnly-cookie refresh tokens and a nonce-based CSP (§3). |
| M2 | Medium | Tokens cannot be revoked; refresh rotation has no reuse detection. | **Open** | §3. Mitigations already in place: 60-minute access tokens, a deactivated user cannot refresh, and the role is re-read from the database on every request. |
| M5 | Medium | Workspace membership roles are stored but never read; authorisation uses the global role. | **Open (known; planned)** | This is the documented interim model (`consumer_intel/access.py`, Phase 1 Stage 1.6). Tenant isolation itself, meaning workspace membership on every by-id fetch, was verified correct. |
| L1 | Low | `JWT_ALGORITHM` was not validated. | **Fixed** | Must be HS256, HS384 or HS512. |
| L2 | Low | No password policy. A password over 72 bytes caused a 500 (bcrypt). | **Fixed** | Registration requires 8–72 bytes (422 otherwise). |
| L3 | Low | `/docs` and `/openapi.json` were public in production. | **Fixed** | Served only in development/test. |
| L4 | Low | v1 PDF parsing has no page or time limit, only the 25 MB cap. | Open | The v1 upload path is legacy; v2 document intelligence has unit, segment and zip limits. Retire v1 upload (§3). |
| L5 | Low | Users are hard-deleted (`DELETE /users`); the admin create/update schemas are empty. | Open | Not exploitable (Admin only). Deactivate instead of deleting (§3). |
| L6 | Low | The fetcher timeout is per read, not a total deadline. | **Fixed (M10)** | `CI_REQUEST_DEADLINE_SECONDS` (60 s) bounds each request end to end; a watchdog shuts the sockets at the deadline. Tests cover slow headers and a slow body (`docs/RESEARCH_PIPELINE.md`). |
| D1 | Info | `formerly` and `frostwork` are pinned without being imported. | **Not a finding** | The installed package metadata shows both are dependencies of Scrapy (and `frostwork` also of `w3lib`). |
| D2 | Info | Pins have no hashes. | Open | Add `--require-hashes` when the lock script is next run (§3). |

## 2. Controls verified present and correct

These were checked in code during the review and are unchanged.

- **Every endpoint requires authentication**, except login, refresh, register and health. The event stream is filtered
  by workspace.
- **Tenant isolation:** every by-id fetch, v1 and v2, checks workspace membership and answers 404 otherwise. IDs
  supplied in a request body are checked too.
- **Approvals:**
  - IC approve/reject needs Partner or Admin, and four eyes;
  - consumer-intelligence approvals need a second person;
  - no API can change a budget.
- **SSRF:** the research and collection fetcher allows only listed hosts and only public IPs (including mapped, 6to4
  and Teredo forms). It pins the vetted address, follows no redirects, caps size, and refuses external hosts until
  live collection is approved.
- **Uploads:**
  - size caps;
  - zip member, size and ratio limits;
  - storage keys built on the server, with path traversal blocked;
  - no endpoint serves original uploads;
  - IC exports are sent as attachments with names the server builds.
- **XSS:** no `dangerouslySetInnerHTML`; Markdown is rendered as React elements; PDF export escapes text. React blocks
  `javascript:` links.
- **Model output cannot act.** The only model "tool" is forced structured output, and agent tools are read-only and
  allowlisted. Evidence is marked untrusted in prompts. In M11 a planted prompt injection made the stand-in model
  propose "invest, high conviction"; the decision gates capped it to "further diligence, low", and the injected text
  did not reach the memo.
- **Errors and logs:**
  - model errors are cleaned before reaching clients;
  - v2 errors carry no stack traces;
  - the request log records only path, user and role;
  - fetcher URLs are redacted.
- **Startup checks** in staging/production require auth, workspaces, a non-wildcard CORS origin, a strong JWT
  secret, live model mode and HTTPS object storage. M9 adds a registration mode and a default budget.
- **Deal data and external models:** `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` is checked inside the gateway for every
  call (v1 and v2) before any request is sent.

## 3. Remaining work, in priority order

1. **Refresh tokens in an HttpOnly, Secure, SameSite=Strict cookie**, with server-side rotation and reuse detection,
   plus a `token_version` on the user so that a password change ends existing sessions (M1, M2).
2. **A nonce-based Content-Security-Policy** for the web app (Next.js middleware), after the cookie change.
3. **Workspace-scoped roles** (Phase 1 Stage 1.6, M5): authorise on membership, not on the global role.
4. **A shared login-throttle store** (database or cache). The current throttle is per process.
5. **Retire the v1 upload and model endpoints** in favour of v2 (L4). Until then they are budgeted and ledgered.
6. **Soft-delete users** (L5). **Hash-pinned requirements** (D2).

## 4. Deployment changes this requires (no deployment was made)

Both blueprints now set `REGISTRATION_MODE=domain` and declare two values the owner must provide in the hosting
dashboard:

- `REGISTRATION_ALLOWED_DOMAINS`: the firm's email domain(s).
- `BUDGET_DEFAULT_MONTHLY_COST_USD`: the default monthly cost cap per workspace.

Until both are set, staging refuses to start. That is deliberate: it fails closed instead of running uncapped or
open.

## 5. Tests

`backend/tests/test_security_m9.py`:

- production refuses open registration and an unbudgeted live mode;
- `APP_ENV`, `ENABLE_AUTH` and `JWT_ALGORITHM` are validated;
- registration modes and the password policy;
- the login throttle, for known and unknown accounts;
- Partner-only decision recording, with approvers set by the server;
- status validation and its audit record;
- v1 calls carry a budget and a recorder;
- a deal with no workspace is refused;
- API security headers.

Two existing tests now include the two new required production settings in their "valid production" configuration.
One existing test now checks that an analyst is refused before it checks that a partner can revise a decision. No
assertion was relaxed.

The browser smoke test (`frontend/e2e/smoke.spec.ts`) signs in as an analyst, so it can no longer record a decision.
It now checks that the analyst sees the "only a partner or an administrator" notice and no "Record decision" button.
The partner path is covered by the backend tests above. Verified locally in a browser: the analyst sees the notice,
there are 0 record buttons, and both the web app and the API send `X-Frame-Options: DENY` and `nosniff`.
