"""Startup check: the API must connect as the restricted runtime role (plan §A, invariant 1).

With ``DB_ROLE_ENFORCEMENT=enforce`` the API refuses to start unless the database
role it connects as:

* is not superuser and lacks CREATEROLE, CREATEDB, REPLICATION and BYPASSRLS;
* owns no relation, schema or function;
* cannot CREATE in any schema;
* is a member of no other role (so it cannot inherit or SET ROLE to the owner);
* is connected to PostgreSQL (enforcement is meaningless on SQLite).

Read-only catalog queries only. Enforcement is ``off`` by default and is switched
on by the Stage 1.0b cutover blueprint (deploy/render.cutover.yaml), so code that
is merged before the cutover cannot stop the current deployment.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

PRIVILEGED_ATTRS = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")


class UnsafeDatabaseRole(RuntimeError):
    """The API is connected with privileges beyond the runtime role's."""


def role_problems(engine: Engine) -> list[str]:
    if engine.dialect.name != "postgresql":
        return [f"database backend {engine.dialect.name!r} cannot be verified; enforcement requires PostgreSQL"]
    problems: list[str] = []
    with engine.connect() as conn:
        role = conn.execute(text("SELECT current_user")).scalar()
        attrs = conn.execute(text(
            f"SELECT {', '.join(PRIVILEGED_ATTRS)} FROM pg_roles WHERE rolname = current_user")).one()
        problems += [f"role {role} has {a}" for a, v in zip(PRIVILEGED_ATTRS, attrs) if v]

        owned = conn.execute(text(
            "SELECT 'relation ' || n.nspname || '.' || c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
            "AND n.nspname NOT LIKE 'pg\\_%' AND n.nspname <> 'information_schema' "
            "UNION ALL SELECT 'schema ' || nspname FROM pg_namespace "
            "WHERE nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
            "UNION ALL SELECT 'function ' || proname FROM pg_proc "
            "WHERE proowner = (SELECT oid FROM pg_roles WHERE rolname = current_user) LIMIT 5"
        )).scalars().all()
        problems += [f"role {role} owns {o}" for o in owned]

        creatable = conn.execute(text(
            "SELECT nspname FROM pg_namespace WHERE has_schema_privilege(current_user, oid, 'CREATE') "
            "AND nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema'")).scalars().all()
        problems += [f"role {role} can CREATE in schema {s}" for s in creatable]

        member_of = conn.execute(text(
            "SELECT r.rolname FROM pg_roles r WHERE r.rolname <> current_user "
            "AND pg_has_role(current_user, r.oid, 'MEMBER')")).scalars().all()
        problems += [f"role {role} is a member of {m}" for m in member_of]
    return problems


def enforce_restricted_role(engine: Engine) -> None:
    problems = role_problems(engine)
    if problems:
        raise UnsafeDatabaseRole(
            "Refusing to start: the API must connect as the restricted runtime role. " + "; ".join(problems))
