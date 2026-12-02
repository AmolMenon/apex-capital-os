"""Runtime database roles, grants and the privileged-run migration log (Stage 1.0b)

Creates the Phase 1 database roles (plan §A) and the runtime grants (§J row 1.0b):

* ``apex_app``          runtime API/workers: DML on application tables only.
* ``apex_ops``          allow-listed operations (functions arrive in Stage 1.5).
* ``apex_audit_reader`` audit head export (functions arrive in Stage 1.7).
* ``apex_*_definer``    NOLOGIN owners for future SECURITY DEFINER families.

Every role is created ``NOLOGIN`` with no special attributes. Passwords and LOGIN
are set out of band by ``migrate_runner set-role-passwords`` in an approved
workflow; this migration never handles credentials. An existing role with any
privileged attribute (superuser, createrole, createdb, replication, bypassrls)
aborts the migration instead of being adopted.

Also creates ``ops.migration_log`` (no runtime-role access), written by
``migrate_runner`` for every privileged run.

PostgreSQL only; a no-op on SQLite (local unit tooling).

Classification: additive
Data at risk: none (new roles, grants, an empty schema/table).
Forward-fix: correct grants in a new migration via the approved db-migrate
workflow. Roles are cluster-wide and are deliberately not dropped on downgrade
(they may hold privileges in other databases); downgrade revokes this
database's grants and drops the ops schema.

Revision ID: e3f4a5b6c7d8
Revises: d2b1e3f4a5c6
Create Date: 2026-12-02 00:00:02.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e3f4a5b6c7d8'
down_revision: Union[str, Sequence[str], None] = 'd2b1e3f4a5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

RUNTIME_ROLE = "apex_app"
LOGIN_ROLES = ("apex_app", "apex_ops", "apex_audit_reader")
DEFINER_ROLES = ("apex_auth_definer", "apex_iam_definer", "apex_acl_definer",
                 "apex_audit_definer", "apex_ops_definer")
PRIVILEGED_ATTRS = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")
DML = "SELECT, INSERT, UPDATE, DELETE"
READ_ONLY_TABLES = ("alembic_version",)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _ensure_role(conn, role: str) -> None:
    row = conn.execute(sa.text(
        f"SELECT {', '.join(PRIVILEGED_ATTRS)} FROM pg_roles WHERE rolname = :r"), {"r": role}).first()
    if row is None:
        conn.execute(sa.text(
            f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'))
        return
    unsafe = [a for a, v in zip(PRIVILEGED_ATTRS, row) if v]
    if unsafe:
        raise RuntimeError(f"Role {role} already exists with privileged attributes {unsafe}; refusing to adopt it")


def upgrade() -> None:
    if not _is_postgres():
        return
    conn = op.get_bind()
    for role in LOGIN_ROLES + DEFINER_ROLES:
        _ensure_role(conn, role)

    db = conn.execute(sa.text("SELECT current_database()")).scalar()
    stmts = [
        # Only explicitly granted roles may use the public schema; nobody but the
        # owner may create in it.
        "REVOKE ALL ON SCHEMA public FROM PUBLIC",
        *[f'GRANT CONNECT ON DATABASE "{db}" TO {r}' for r in LOGIN_ROLES],
        f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE}",
        f"GRANT {DML} ON ALL TABLES IN SCHEMA public TO {RUNTIME_ROLE}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE}",
        *[f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {t} FROM {RUNTIME_ROLE}" for t in READ_ONLY_TABLES],
        # Tables/sequences created by later migrations (run by this same owner
        # role) get the runtime DML grant by default; stages that need tighter
        # grants revoke explicitly and the expected-grants test enforces it.
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {DML} ON TABLES TO {RUNTIME_ROLE}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {RUNTIME_ROLE}",
        # Privileged-run log: owner only.
        "CREATE SCHEMA IF NOT EXISTS ops",
        "REVOKE ALL ON SCHEMA ops FROM PUBLIC",
        """CREATE TABLE IF NOT EXISTS ops.migration_log (
               id bigserial PRIMARY KEY,
               action text NOT NULL,
               status text NOT NULL,
               revision_before text,
               revision_after text,
               git_sha text,
               actor text,
               approvers text,
               run_id text,
               error_class text,
               started_at timestamptz NOT NULL DEFAULT now(),
               finished_at timestamptz
           )""",
    ]
    for s in stmts:
        conn.execute(sa.text(s))


def downgrade() -> None:
    if not _is_postgres():
        return
    conn = op.get_bind()
    db = conn.execute(sa.text("SELECT current_database()")).scalar()
    stmts = [
        "DROP SCHEMA IF EXISTS ops CASCADE",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE USAGE, SELECT ON SEQUENCES FROM {RUNTIME_ROLE}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE {DML} ON TABLES FROM {RUNTIME_ROLE}",
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {RUNTIME_ROLE}",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {RUNTIME_ROLE}",
        f"REVOKE ALL ON SCHEMA public FROM {RUNTIME_ROLE}",
        *[f'REVOKE CONNECT ON DATABASE "{db}" FROM {r}' for r in LOGIN_ROLES],
        # PostgreSQL 15+ default for the public schema.
        "GRANT USAGE ON SCHEMA public TO PUBLIC",
    ]
    for s in stmts:
        conn.execute(sa.text(s))
