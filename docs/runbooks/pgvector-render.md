# pgvector on Render Postgres: investigation, required permissions, fallback (Phase 3B)

Status: **unresolved. This needs proof in the Stage 1.0b spike.** Nothing in this
document has been run against a Render database.

## 1. What is established

| # | Finding | Source | Confidence |
|---|---|---|---|
| F1 | pgvector is **not a trusted extension**. `CREATE EXTENSION vector` needs superuser, unless the platform allow-lists it some other way. | PostgreSQL docs on trusted extensions; reproduced locally: a non-superuser `CREATEROLE` owner gets `permission denied to create extension "vector"` | Proven locally |
| F2 | Render says pgvector is available on all databases running PostgreSQL 13 or later, and is enabled with `CREATE EXTENSION vector;`, run from a psql session opened with the dashboard's "PSQL Command". That command connects as the **Render-managed default user**. | [Render: Supported extensions](https://render.com/docs/postgresql-extensions), [Render community: Enable pgvector](https://community.render.com/t/enable-pgvector-extension/9795) | Vendor documentation; not yet verified |
| F3 | Render's default user is not a superuser. Render must therefore permit this extension for that user through a platform mechanism, for example an extension allow-list or wrapper. Whether that mechanism also applies to a **SQL-created role** (our `apex_owner`) is not documented. | Inference from F1 and F2 | Unknown |
| F4 | On PostgreSQL 11 and 12, Render enables supported extensions by default, and they cannot be customised. Read replicas inherit the primary's extensions. | Render docs (F2) | Vendor documentation |

**Consequence.** We cannot assume `apex_owner` will be able to create pgvector. The
Phase 3A migration originally hard-failed without it. Before merge, it was changed
so that the schema no longer depends on pgvector (§3).

## 2. Required platform permissions

Exactly one of the following must hold for the pgvector path to be used:

1. **The extension already exists** in the database. Migrations, `apex_owner` and
   `apex_app` then need no extension privileges: using the `vector` type and the
   `<=>` operator only needs `USAGE` on the schema where the extension lives
   (`public`, which every runtime role already has).
2. **The role that runs `bootstrap-owner` can create it.** That role is Render's
   default user (F2). `migrate_runner bootstrap-owner` now attempts
   `CREATE EXTENSION IF NOT EXISTS vector` in a savepoint and prints
   `pgvector: enabled | already enabled | not available`. This is the
   recommended way to enable it, inside the approved, logged cutover workflow.
3. **The platform allow-lists it for `apex_owner`.** Migration `c9d0e1f2a3b4`
   tries to create it, again best-effort.

What is **never** required, and must not be granted to work around this:
superuser, or any extension privilege for `apex_app`. The API and the worker
never create or alter extensions. The runtime DDL guard enforces this in CI.

### Spike tests (add to the Stage 1.0b spike; record PASS or FAIL with evidence)

| Test | Procedure | Pass condition |
|---|---|---|
| PV-1 | As the default user, through the dashboard psql: `CREATE EXTENSION IF NOT EXISTS vector; SELECT extversion FROM pg_extension WHERE extname = 'vector';` | Created; version ≥ 0.5 |
| PV-2 | As a SQL-created non-superuser role with `CREATE` on the database: `CREATE EXTENSION vector` on a fresh spike database | Record the result (informational; decides between §2 options 2 and 3) |
| PV-3 | As `apex_app`: `SELECT '[1,0]'::vector <=> '[0,1]'::vector` and `SELECT CAST(ARRAY[1,0]::real[] AS vector)` | Both succeed with no extra grants |
| PV-4 | PITR-restore the spike database into a new instance | Extension present; retrieval works |
| PV-5 | `migrate_runner bootstrap-owner` on the spike database (dress rehearsal) | Output reports `pgvector: enabled` or `already enabled` |
| PV-6 | Extension owner after bootstrap: `SELECT extowner::regrole FROM pg_extension WHERE extname = 'vector'` | Recorded. Upgrading the extension later (`ALTER EXTENSION ... UPDATE`) needs that owner, so record it in the runbook. |

## 3. Fallback (implemented; used automatically)

- `doc_segments.embedding` is a portable `real[]` column. That type exists in every
  PostgreSQL, so the schema and migrations no longer depend on pgvector.
- Retrieval (`docintel/retrieval.py`) picks the scoring backend on each query:
  - `VECTOR_SEARCH=auto` (default): pgvector `<=>` over
    `CAST(embedding AS vector)` if the extension is installed; otherwise an
    **exact** SQL dot product over the same arrays.
  - `VECTOR_SEARCH=array`: always uses the fallback.
  - `VECTOR_SEARCH=pgvector`: requires the extension, and refuses with an error if it is missing.
- Embeddings are unit length, so both backends produce **identical rankings**.
  This is tested on four document formats and four queries
  (`tests/test_docintel_durable.py::test_array_fallback_ranks_exactly_like_pgvector`).
  The no-extension migration path is also tested
  (`tests/test_privileged_execution.py::test_upgrade_without_pgvector_succeeds_and_retrieval_falls_back`).
- **Performance.** Measured locally (PostgreSQL 16, 384 dimensions, no index):

  | Segments scored in one decision | Fallback (exact array) | pgvector (no ANN index) |
  |---|---|---|
  | 20,000 (the per-version `DOCINTEL_MAX_SEGMENTS` cap) | ~1.3–1.6 s | ~0.3 s |

  Retrieval is always scoped to one workspace and one decision, and the latest
  ready version of each document. Typical scopes are a few thousand segments,
  so the fallback is acceptable for the synthetic pilot.

- **When the fallback stops being enough.** For example, a decision corpus above
  roughly 50k segments, or p95 search above 1 s. The options then are:
  1. Get pgvector enabled (§2), then add a fixed-dimension
     `vector(384)` column with an HNSW index in an additive migration. Retrieval
     already scores with the same model name, so rankings stay comparable.
  2. Without pgvector: score candidates in the worker or API process, with numpy
     over embeddings fetched per decision. No new infrastructure is needed, at the
     cost of memory per query.
  3. A separate vector service. This is **not recommended**: it would transmit
     derived document data outside the database boundary, and would need its own
     approval.

## 4. Decision needed

Approve PV-1 to PV-6 as additions to the 1.0b spike. Until they pass, staging runs
on the fallback, with `VECTOR_SEARCH=auto`.
