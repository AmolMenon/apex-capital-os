# Administrator guide (M12)

For the person who runs Apex Capital OS for a fund. Deployment itself is in `docs/DEPLOYMENT.md`.

## 1. Accounts and teams

| Task | How |
|---|---|
| Let colleagues sign up | Set `REGISTRATION_MODE=domain` and `REGISTRATION_ALLOWED_DOMAINS` to the firm's domain. **Use `domain`.** `closed` blocks self-registration, but there is not yet a supported way to create an account with a password (the admin create endpoint cannot set one; `SECURITY_ASSESSMENT.md` L5). |
| Put a new user in the team | `python scripts/add_workspace_member.py new.person@fund.example --workspace-of partner@fund.example` |
| Give someone a senior role | `python scripts/set_user_role.py someone@fund.example Partner` (or `Admin`, `Principal`, `Associate`, `Analyst`, `Viewer`). Never give `Founder` to fund staff: it has no access to investment records. |
| Remove access | Deactivate the user (`is_active = false`) instead of deleting them. The user is refused from their next request on: every request re-reads the account, so an unexpired token does not help. |
| A locked-out user | Five failed sign-ins within 15 minutes block that account for up to 15 minutes (`429`). Waiting is the fix; restarting the API also clears the per-process count. |

**Why the second command matters.** Every new account starts in its own private workspace. Until you add it to the
team workspace, a user sees none of the team's deals. The tool adds the user to the team. It also removes them from
their own empty workspace, so the app does not ask which workspace to use. It refuses, changing nothing, if that
workspace already holds deals. Run the scripts from `backend/`, with the service's `DATABASE_URL` in the environment.

## 2. Who may do what

| Action | Roles |
|---|---|
| Read a deal | every member of the deal's workspace; others get "not found" |
| Change a deal, upload, run analysis | Admin, Partner, Principal, Associate, Analyst (Viewer is read-only) |
| Record the deal decision (invest / pass / hold) | Partner or Admin |
| Approve or reject an IC report | Partner or Admin, and not the person who submitted it (four eyes) |
| Approve consumer collection sources or activation | Partner or Admin, and a second person |
| Change budgets or spending caps | nobody in the app: operator only, by configuration or database |

The global role applies across workspaces. Roles per workspace are planned (Stage 1.6).

## 3. Spending

| Control | Where | Default |
|---|---|---|
| Model calls per workspace per month | `BUDGET_DEFAULT_MONTHLY_COST_USD`, or a `workspace_budgets` row | required in staging/production |
| Consumer collection (Apify) | the collection policy: 15 USD total, 5 USD per company, 2 USD per collection, 0.25 USD per pilot run | unchanged since approval |
| Research connectors | 2 USD per run, 5 USD per deal | no paid connector exists yet |

- **Model spend** is recorded call by call in `llm_calls`.
- **Collection spend** is in the collection ledger (`python scripts/ci_apify_status.py`).

Every call or run is reserved against its cap **before** it is sent.

## 4. Approvals that stay with the owner

The following are never switched on from inside the app:

- live model calls;
- sending deal data to a model provider;
- live web or consumer collection;
- a paid database plan;
- object storage;
- the runtime-role cutover.

Each has its own document and its own approval:

- `LIVE_MODEL_VALIDATION.md`;
- `RESEARCH_PIPELINE.md` §4;
- `LIVE_COLLECTION_TEST_PLAN.md`;
- `runbooks/object-storage.md`;
- `runbooks/stage-1.0b-setup.md`.

## 5. Routine checks

- **Weekly:**
  - backups exist and one was test-restored recently (`DEPLOYMENT.md` §6);
  - the job queue is not growing;
  - model and collection spend are within plan.
- **Before every deploy:** `python -m scripts.preflight_deploy --app-env <env> --env-file <file>`.
- **After a security fix or dependency update:** the full test suite and the CI checks.
