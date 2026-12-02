# Running the tests (Phase 1, Stage 1.0a)

The schema is managed only by Alembic. The application never creates tables, and in tests (and from Stage 1.0b in deployed environments) it connects as `apex_app`, a role with DML privileges only.

## Test tiers

| Tier | Selected by | Needs | Contents |
|---|---|---|---|
| postgres | every test not marked `unit` (default) | PostgreSQL 16 | API, authorisation, migrations, grants, golden v1 contracts |
| unit | `@pytest.mark.unit` | nothing | pure logic and model tests (in-memory SQLite `db` fixture) |

## Local setup

```bash
docker compose up -d db
```

```bash
cd backend
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/apex_test
python -m pytest -q
```

How the session runs:
- **Schema.** Each session rebuilds `apex_test` from migrations as the owner.
- **Runtime role.** It (re)creates `apex_app` with its grants. The application and the tests then connect as that role.
- **Data reset.** Data is reset before every module.
- **Migration tests.** These use a separate scratch database, `apex_test_migrations`.
- **Safety guard.** The suite refuses any database whose name does not contain `test`.

Without `TEST_DATABASE_URL`, only the unit tier runs and the rest is skipped with a reason. CI sets `APEX_REQUIRE_POSTGRES_TESTS=1`, which makes that an error instead.

```bash
python -m pytest -q -m unit
```

## Guards (also run in CI)

```bash
python scripts/check_production_boundaries.py
```

```bash
python scripts/check_runtime_ddl.py
```

```bash
python scripts/check_migration_classification.py
```

## Migrations

```bash
cd backend && DATABASE_URL=postgresql://postgres:postgres@localhost:5432/apex_dev alembic upgrade head
```

```bash
cd backend && DATABASE_URL=postgresql://postgres:postgres@localhost:5432/apex_dev alembic check
```

New migrations must declare `classification = "additive" | "transformative" | "destructive"` and document a `Forward-fix:` (plus `Backup:` for transformative or destructive migrations). See `scripts/check_migration_classification.py`.

## Golden v1 contracts

`backend/tests/contract/golden/*.json` were recorded against unmodified `main` @ `e19d756`. A deliberate v1 change requires re-recording them with `APEX_WRITE_GOLDEN=1 python -m pytest tests/contract`, in a reviewed commit that explains the change.
