# Stage 1.0b: runtime-role cutover. Setup and operations

**Status: code merged-ready, NOT ACTIVE.** All privileged execution stays inactive until every prerequisite below is met and the cutover has been approved separately. Synthetic data only until G-DATA (Phase 1 plan §P).

## What exists in code

| Component | Purpose | Inactive because |
|---|---|---|
| Migration `e3f4a5b6c7d8` | Creates the NOLOGIN roles `apex_app`, `apex_ops`, `apex_audit_reader` and `apex_*_definer`, the runtime grants, and `ops.migration_log` | Not yet run against staging |
| `DB_ROLE_ENFORCEMENT=enforce` | API refuses to start unless connected as the restricted runtime role | Default is `off`; only the cutover blueprint sets `enforce` |
| `backend/migrate_runner.py` | Fixed actions: `verify`, `upgrade`, `set-role-passwords`, `bootstrap-owner` | Only invoked by `db-migrate.yml` |
| `backend/ops_runner.py` | Allow-listed operations (`whoami` until Stage 1.5) | Only invoked by `db-ops.yml` |
| `.github/workflows/db-migrate.yml`, `db-ops.yml` | Privileged workflows | All three gates are unmet: the repo variable `APEX_DB_WORKFLOWS_ENABLED`, a self-hosted runner `apex-db-private`, and protected environments |
| `deploy/render.cutover.yaml` | Target Render Blueprint: no `fromDatabase`, no migrations at start, `autoDeploy: false`, enforcement on | Render reads `/render.yaml` only |

The lints `scripts/check_db_workflows.py` and `scripts/check_render_config.py` run in CI on every push.

## Prerequisites (owner: product owner / repository admin)

1. **D1/D2 (database plan).** Move Render Postgres to a paid plan with PITR. `check_render_config.py --mode cutover-ready` must pass, which means no free database plan.
2. **D18 (database access path).** A private-network runner: a Render background worker running an ephemeral GitHub Actions runner with the labels `self-hosted, apex-db-private`, in a runner group restricted to this repository. The database's external access stays disabled.
3. **D17 / D19 (protected environments).** Create the GitHub environments `staging-migrate` and `staging-ops`:
   - required reviewers: at least 2 named people, with **Prevent self-review** on;
   - deployment branches: `main` only;
   - secrets scoped to the environment:

     | Environment | Secrets |
     |---|---|
     | `staging-migrate` | `MIGRATION_DATABASE_URL`, `APEX_APP_PASSWORD`, `APEX_OPS_PASSWORD`, `APEX_AUDIT_READER_PASSWORD`, `APEX_OWNER_PASSWORD` (each password ≥ 32 characters, generated locally) |
     | `staging-ops` | `OPS_DATABASE_URL` |
4. **Branch protection on `main`.** Require pull-request review and CODEOWNERS approval for `.github/workflows/**`, `backend/alembic/**`, `backend/migrate_runner.py`, `backend/ops_runner.py` and `deploy/**`. No force-push.
5. **Pinned actions.** Verify the pinned SHAs in `db-*.yml` (`actions/checkout` v4.2.2, `actions/setup-python` v5.6.0) against the upstream tags.
6. **Render spike.** Run the plan §1.0b checklist on a throwaway paid instance and record PASS/FAIL. It covers:
   - `CREATEROLE`;
   - ADMIN on the roles it creates;
   - NOLOGIN or connection lock-down of the default user;
   - FORCE RLS;
   - SECURITY DEFINER;
   - `pgcrypto`;
   - PITR restore and its RTO.

   Any FAIL blocks the cutover.
7. **Staging data inventory** signed off (§P D-3).

## Activation and cutover (only after a separate cutover approval)

1. Take a backup and PITR point, and record it.
2. In `staging-migrate`, set `MIGRATION_DATABASE_URL` to the **Render default user's** URL (bootstrap only). Set the repository variable `APEX_DB_WORKFLOWS_ENABLED=true`.
3. Dispatch `db-migrate` with `action=upgrade` and get it approved. This creates the roles and grants. The default user creates the roles, so it holds ADMIN on them, which `set-role-passwords` requires.
4. Dispatch `db-migrate` with `action=bootstrap-owner`. This creates `apex_owner` and moves ownership of the schema objects to it.
5. Dispatch `db-migrate` with `action=set-role-passwords`. Passwords are sent as SCRAM verifiers, so plaintext never reaches the server or its logs.
6. Replace the `staging-migrate` `MIGRATION_DATABASE_URL` with the `apex_owner` URL. Dispatch `action=verify`, which must report `schema owner: yes`.
7. Replace `/render.yaml` with `deploy/render.cutover.yaml` in a reviewed PR, and set the API `DATABASE_URL` secret to the `apex_app` **internal** URL. Deploy the API manually; it must log "Database role check passed".
8. Lock down the default user if the spike proved that safe. Otherwise enable the connection monitor (plan §Q).

## Rollback

The API **never** returns to owner credentials. Roll back by deploying an application commit at or after the rollback floor R0, as `apex_app`. For a missing grant, write a forward-fix migration and run it via `db-migrate`; use `MAINTENANCE_MODE` if needed. Full table: Phase 1 plan, Stage 1.0b.

## Routine operations

- **Migrations.** Merge to `main`, dispatch `db-migrate` (`upgrade`), have it approved and wait for success. Then deploy the API manually.
- **Password rotation.** Update the environment secret, then run `set-role-passwords`. It must run as a role holding ADMIN on the target roles, which is the default user.
- **Privileged-run log.** Every run is recorded in `ops.migration_log` (owner only).
